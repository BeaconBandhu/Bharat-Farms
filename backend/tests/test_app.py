import asyncio
import json
from datetime import date, timedelta

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from openai import OpenAI
from sqlalchemy import event
from sqlmodel import Session

from app.config import Settings
from app.db import engine, init_db
from app.main import app
from app.routers import recommend
from app.routers.weather import field_advice
from app.services import forecast, openai_client, prices, region_priors, satellite

TODAY = date.today()


@event.listens_for(engine, "connect")
def _enforce_foreign_keys(conn, _record):
    conn.execute("PRAGMA foreign_keys=ON")  # as Postgres always does


FIELD = {"type": "Polygon", "coordinates": [[[75.85, 30.9], [75.853, 30.9], [75.853, 30.903], [75.85, 30.903], [75.85, 30.9]]]}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _row(crop, market, day, price, state="Punjab"):
    return dict(commodity=crop, variety="", state=state, district="", market=market,
                min_price=price, max_price=price, modal_price=price, arrival_date=day)


# --- prices ---------------------------------------------------------------
def test_crop_names_map_both_ways():
    assert prices.canonical("bengal gram") == prices.canonical("Bengal Gram(Gram)(Whole)") == "Gram"
    assert prices.canonical("Soyabean") == "Soybean"


def test_price_change_compares_only_shared_markets():
    init_db()
    with Session(engine) as s:
        prev = TODAY - timedelta(days=1)
        rows = [_row("Testcrop", m, prev, 100) for m in "ABC"] + [_row("Testcrop", "Z", prev, 900)]
        rows += [_row("Testcrop", m, TODAY, 110) for m in "ABC"] + [_row("Testcrop", "Y", TODAY, 10)]
        assert prices.upsert_snapshots(s, rows) == 8
        assert prices.upsert_snapshots(s, rows) == 0
        assert prices.get_quote(s, "Testcrop", "Punjab")["change_pct"] == 10.0


def test_price_fetch_identifies_app_and_uses_official_names(monkeypatch):
    seen = []

    def handler(request):
        seen.append(request)
        q = request.url.params
        day = q.get("filters[Arrival_Date]", TODAY.strftime("%d/%m/%Y"))
        return httpx.Response(200, json={"records": [{
            "Commodity": q["filters[Commodity]"], "State": q["filters[State]"], "Market": "M",
            "Arrival_Date": day, "Modal_Price": "5,000", "Min_Price": 1, "Max_Price": 2}]})

    real = httpx.AsyncClient
    monkeypatch.setattr(prices.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    with Session(engine) as s:
        assert asyncio.run(prices.refresh(s, "Tur", "chhattisgarh")) == 1
        asyncio.run(prices.ensure_history(s, "Tur", "chhattisgarh"))
        assert len(prices.get_history(s, "Tur", "Chhattisgarh", days=90)) == 4
        assert prices.get_quote(s, "arhar", "Chhattisgarh")["modal_price"] == 5000
    assert "python-httpx" not in seen[0].headers["user-agent"]
    assert seen[0].url.params["filters[Commodity]"] == "Arhar(Tur/Red Gram)(Whole)"
    assert seen[0].url.params["filters[State]"] == "Chattisgarh"


def test_state_lookups_do_not_pass_as_all_india():
    old = TODAY - timedelta(days=3)
    states = ["Punjab", "Bihar", "Gujarat", "Kerala", "Assam", "Odisha"]
    with Session(engine) as s:
        prices.upsert_snapshots(s, [_row("Widecrop", "Solo", TODAY, 900)])
        assert prices.is_stale(s, "Widecrop", None) and not prices.is_stale(s, "Widecrop", "Punjab")
        prices.upsert_snapshots(s, [_row("Widecrop", f"M{x}", old, 100, x) for x in states])
        assert not prices.is_stale(s, "Widecrop", None)
        quote = prices.get_quote(s, "Widecrop", None)
        assert (quote["arrival_date"], quote["modal_price"]) == (old, 100)


def test_nearest_mandis_beat_far_ones():
    def at(market, district, price, state="Punjab", day=TODAY):
        return {**_row("Nearcrop", market, day, price, state), "district": district}

    ludhiana = (30.90, 75.85)
    with Session(engine) as s:
        prices.upsert_snapshots(s, [
            at("L1", "Ludhiana", 1000), at("L2", "Ludhiana", 1100),
            at("L2", "Ludhiana", 5, day=TODAY - timedelta(days=1)),  # superseded
            at("Old", "Ludhiana", 9, day=TODAY - timedelta(days=30)),
            at("Far", "Chennai", 9000, "Tamil Nadu")])
        near = prices.get_nearby(s, "Nearcrop", ludhiana)
        assert near["modal_price"] == 1050 and [m["market"] for m in near["mandis"]] == ["L1", "L2"]
        assert prices.get_nearby(s, "Nearcrop", (0, 0)) is None


def test_renamed_states_reach_the_right_records():
    rec = {"Commodity": "Onion", "State": "NCT of Delhi", "District": "Delhi", "Market": "Azadpur",
           "Arrival_Date": "27/12/2026", "Modal_Price": 1500}
    assert prices.normalize_record(rec)["state"] == "Delhi"
    assert prices.normalize_record({**rec, "State": "Keralam"})["state"] == "Kerala"


def test_slow_history_does_not_hold_up_the_page(monkeypatch):
    async def fetch(_c, crop, _state, _limit, on=None):
        if on:
            await asyncio.sleep(30)
        return [_row(crop, "M", TODAY, 100)]

    monkeypatch.setattr(prices, "_fetch", fetch)
    monkeypatch.setattr(prices, "_HISTORY_BUDGET", 0.1)
    with Session(engine) as s:
        asyncio.run(asyncio.wait_for(prices.ensure_history(s, "Slowcrop", "Punjab"), 5))
        assert prices.get_quote(s, "Slowcrop", "Punjab")["modal_price"] == 100


def test_first_request_fetches_then_waits(monkeypatch):
    calls = []

    async def refresh(_s, crop, state):
        calls.append((crop, state))
        return 0

    monkeypatch.setattr(prices, "refresh", refresh)
    with Session(engine) as s:
        for _ in range(2):
            asyncio.run(prices.ensure_fresh(s, "chana", "punjab"))
    assert calls == [("Gram", "Punjab")]


def test_forecast_is_bounded_and_honest():
    pts = [{"arrival_date": TODAY - timedelta(days=7 * i), "modal_price": 1000 + 300 * i} for i in range(8)]
    f = forecast.forecast_price(pts)
    assert f["direction"] == "down" and f["projected_mid"] >= 700 and f["projected_low"] >= 0
    old = [{**p, "arrival_date": p["arrival_date"] - timedelta(days=60)} for p in pts]
    assert forecast.forecast_price(old)["direction"] == "unknown"
    assert forecast.forecast_price(pts[:3])["method"] == "insufficient-data"


# --- satellite ------------------------------------------------------------
def test_ndvi_removes_offset_and_ignores_neighbours(monkeypatch):
    # Healthy crop on the west half (the plot), bare ground on the east half.
    red, nir = np.full((4, 4), 1500), np.full((4, 4), 4500)
    red[:, 2:], nir[:, 2:] = 3000, 3200
    import io
    buf = io.BytesIO()
    np.save(buf, np.stack([red, nir, np.full((4, 4), 255)]).astype("uint16"))
    monkeypatch.setattr(satellite.httpx, "get", lambda *a, **k: httpx.Response(
        200, content=buf.getvalue(), request=httpx.Request("GET", "http://x")))
    west = {"type": "Polygon", "coordinates": [[[0, 0], [0.5, 0], [0.5, 1], [0, 1], [0, 0]]]}
    item = {"id": "x", "properties": {"s2:processing_baseline": "05.11"}}
    assert satellite._mean_ndvi(item, [0, 0, 1, 1], west) == pytest.approx(0.75)  # 3000/4000


def test_single_cloudy_reading_is_dropped():
    values = [0.8, 0.25, 0.17, 0.17, 0.56, 0.04, 0.72]
    kept = satellite._drop_cloud_dips([{"ndvi": v} for v in values])
    assert [p["ndvi"] for p in kept] == [0.8, 0.25, 0.17, 0.17, 0.56, 0.72]


def test_backup_readings_keep_the_clearest_day_each_month():
    from app.services.analysis_runner import _monthly_best
    days = [("2026-01-02", 0.01), ("2026-01-20", 0.4), ("2026-02-03", 0.5), ("2026-02-09", -0.02)]
    assert [p["ndvi"] for p in _monthly_best([{"date": d, "ndvi": v} for d, v in days])] == [0.4, 0.5]


def test_news_retries_when_google_is_busy(monkeypatch):
    from app.services import news_feed
    codes = [429, 200]
    rss = b"<rss><channel><item><title>A &amp;nbsp; B</title><link>http://x</link></item></channel></rss>"
    real, real_sleep = httpx.AsyncClient, asyncio.sleep
    transport = httpx.MockTransport(lambda _r: httpx.Response(codes.pop(0), content=rss))
    monkeypatch.setattr(news_feed.httpx, "AsyncClient", lambda **kw: real(transport=transport, **kw))
    monkeypatch.setattr(news_feed.asyncio, "sleep", lambda _s: real_sleep(0))
    assert asyncio.run(news_feed.fetch_feed("Wheat", None))[0]["title"] == "A B"


# --- config / advice / recommend -------------------------------------------
def test_hosted_postgres_urls_get_a_driver():
    for prefix in ("postgres", "postgresql"):
        url = Settings(database_url=f"{prefix}://u:p@h/db?sslmode=require").sqlalchemy_url
        assert url == "postgresql+psycopg://u:p@h/db?sslmode=require"


def test_state_found_inside_a_place_name():
    assert "Ragi" in region_priors.likely_crops("Mandya, Karnataka")


def test_recommend_without_key_respects_season(client):
    r = client.post("/api/recommend", json={"state": "Punjab", "season": "Rabi", "soil_type": "Alluvial", "rainfall_mm": 600}).json()
    names = [c["crop"] for c in r["crops"]]
    assert names[0] in {"Wheat", "Mustard", "Potato"} and "Rice" not in names


def test_advice_for_rain_and_heat():
    now = {"wind_kmh": 5, "humidity": 90}
    days = [{"rain_mm": 20, "temp_max": 42, "temp_min": 25}] * 3
    text = " ".join(field_advice(now, days))
    maybe = [{"rain_mm": 0.5, "rain_chance": 53, "temp_max": 30, "temp_min": 18}] * 3
    assert "suit spraying" not in " ".join(field_advice(now, maybe))
    assert "Heavy rain" in text and "fungal" in text and "suit spraying" not in text


# --- API ------------------------------------------------------------------
def test_plot_lifecycle_and_ownership(client, monkeypatch):
    async def nothing(_id):
        return None

    async def place(_lat, _lon):
        return {"state": "Punjab", "district": "Ludhiana"}

    monkeypatch.setattr("app.routers.plots.run_analysis", nothing)
    monkeypatch.setattr("app.routers.plots.reverse_geocode", place)
    me, other = {"X-Device-Id": "me"}, {"X-Device-Id": "other"}
    made = client.post("/api/plots", json={"name": "North", "geojson": FIELD}, headers=me)
    assert made.status_code == 201
    pid = made.json()["id"]
    assert client.get(f"/api/plots/{pid}", headers=other).status_code == 404
    assert client.get(f"/api/plots/{pid}/analysis", headers=me).json()["status"] == "pending"
    assert client.delete(f"/api/plots/{pid}", headers=me).status_code == 204
    assert client.get("/api/plots", headers=me).json() == []


def test_two_first_requests_from_one_new_visitor():
    from app.deps import get_device
    from app.models import Device

    class Late(Session):
        """Looks the visitor up just before another request registers them."""
        looked = False

        def get(self, *args, **kwargs):
            if not self.looked:
                self.looked = True
                with Session(engine) as other:
                    get_device("newcomer", other)
                return None
            return super().get(*args, **kwargs)

    with Late(engine) as s:
        assert get_device("newcomer", s).id == "newcomer"


def test_ai_routes_explain_missing_key(client):
    assert client.post("/api/voice/assistant", json={"message": "hi"}).status_code == 503


# --- OpenAI wire format, against a fake server ------------------------------
@pytest.fixture
def fake_openai(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request)
        body = request.content
        if request.url.path.endswith("/audio/transcriptions"):
            if b"languages" in body and b"\r\nor\r\n" in body:
                return httpx.Response(400, json={"error": {"message": "unsupported language"}})
            return httpx.Response(200, json={"text": " namaste "})
        payload = json.loads(body)
        if "quota" in json.dumps(payload["messages"]):
            return httpx.Response(429, json={"error": {"message": "secret detail"}})
        text = '{"crops":[{"crop":"wheat","confidence":"high"}],"summary":"ok"}' if "response_format" in payload else "answer"
        return httpx.Response(200, json={"id": "1", "object": "chat.completion", "created": 1, "model": "m",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}]})

    monkeypatch.setattr(openai_client, "_client", OpenAI(
        api_key="k", max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(handler))))
    monkeypatch.setattr(openai_client._settings, "openai_api_key", "k")
    return calls


def test_transcription_language_and_fallback(fake_openai):
    assert openai_client.transcribe(b"x", "a.webm", "hi") == "namaste"
    assert b'name="languages[]"' in fake_openai[0].content and b'name="language"' not in fake_openai[0].content
    assert openai_client.transcribe(b"x", "a.webm", "or") == "namaste"
    assert len(fake_openai) == 3


def test_photo_diagnosis_and_assistant(client, fake_openai):
    r = client.post("/api/health/diagnose", files={"file": ("a.jpg", b"img", "image/jpeg")}, data={"language": "en"})
    assert r.json()["diagnosis"] == "answer"
    assert "data:image/jpeg;base64" in fake_openai[0].content.decode()
    r = client.post("/api/voice/assistant", json={"message": "hi", "language": "en"})
    assert r.json()["reply"] == "answer"


def test_assistant_looks_up_the_crop_it_is_asked_about(client, monkeypatch):
    prompts, fetched = [], []

    async def fresh(_s, crop, state):
        fetched.append((crop, state))

    monkeypatch.setattr(openai_client, "chat_json", lambda *a, **k: {
        "price_crops": ["Askcrop"], "state": "Punjab", "language": "hi"})
    monkeypatch.setattr(openai_client, "chat", lambda p, **k: prompts.append((p, k["system"])) or "ok")
    monkeypatch.setattr(prices, "ensure_fresh", fresh)
    with Session(engine) as s:
        prices.upsert_snapshots(s, [_row("Askcrop", "M", TODAY, 3750)])
    r = client.post("/api/voice/assistant", json={
        "message": "bhav?", "language": "en", "history": [{"who": "farmer", "text": "earlier words"}]})
    assert r.json()["language"] == "hi" and "Answer in Hindi" in prompts[0][1]
    assert fetched == [("Askcrop", "Punjab")]
    assert "Rs 3750 per quintal" in prompts[0][0] and "earlier words" in prompts[0][0]


def test_assistant_uses_location_and_asks_when_missing(client, monkeypatch):
    prompts = []

    async def fresh(*_a):
        return None

    monkeypatch.setattr(openai_client, "chat_json", lambda *a, **k: {"price_crops": ["Loccrop"], "language": "en"})
    monkeypatch.setattr(openai_client, "chat", lambda p, **k: prompts.append(p) or "ok")
    monkeypatch.setattr(prices, "ensure_fresh", fresh)
    with Session(engine) as s:
        prices.upsert_snapshots(s, [{**_row("Loccrop", "Khanna", TODAY, 1234), "district": "Ludhiana"}])
    body, me = {"message": "price?"}, {"X-Device-Id": "no-plots"}
    assert client.post("/api/voice/assistant", json=body, headers=me).json()["needs_location"] is True
    r = client.post("/api/voice/assistant", json={**body, "lat": 30.9, "lon": 75.85}, headers=me)
    assert r.json()["needs_location"] is False
    assert "Khanna (Ludhiana district) Rs 1234" in prompts[-1]


def test_specialist_result_guides_the_plant_check(client, fake_openai, monkeypatch):
    from app.services import kindwise
    answer = {"result": {"is_plant": {"binary": True}, "disease": {"suggestions": [
        {"name": "late blight", "scientific_name": "P. infestans", "probability": 0.9,
         "details": {"treatment": {"prevention": ["Remove infected leaves"]}}}]}}}
    state = {"code": 201}
    real = httpx.AsyncClient
    transport = httpx.MockTransport(lambda q: httpx.Response(state["code"], json=answer, request=q))
    monkeypatch.setattr(kindwise.httpx, "AsyncClient", lambda **kw: real(transport=transport, **kw))
    monkeypatch.setattr(kindwise._settings, "kindwise_api_key", "k")

    def check():
        return client.post("/api/health/diagnose", files={"file": ("a.jpg", b"img", "image/jpeg")}, data={"language": "hi"})

    assert check().json() == {"diagnosis": "answer", "language": "hi", "checked_by": "Kindwise"}
    assert "late blight" in fake_openai[-1].content.decode()
    state["code"] = 429  # out of credits: the general model carries on alone
    assert check().json()["checked_by"] == "" and check().status_code == 200
    state["code"] = 201
    monkeypatch.setattr(openai_client._settings, "openai_api_key", "")
    alone = check().json()
    assert alone["language"] == "en" and "late blight (90% likely)" in alone["diagnosis"]
    answer["result"]["is_plant"]["binary"] = False
    assert check().status_code == 422


def test_ai_failures_are_friendly_and_fall_back(client, fake_openai):
    r = client.post("/api/voice/assistant", json={"message": "quota"})
    assert r.status_code == 502 and "secret" not in r.text and "busy or out of credit" in r.text
    r = client.post("/api/recommend", json={"location": "quota", "season": "Rabi"})
    assert r.status_code == 200 and r.json()["ai"] is False
