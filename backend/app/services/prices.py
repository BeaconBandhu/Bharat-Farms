"""Agmarknet mandi prices via the data.gov.in OGD API.

Resource: 35985678-0d79-46b4-9ed6-6f13308a1d24
(Variety-wise Daily Market Prices Data of Commodity). Unlike the "current
daily price" resource it also holds history, which day-change, trend charts and
the forecast all need.
"""
from __future__ import annotations

import asyncio
import logging
import math
import statistics
from datetime import date, datetime, timedelta, timezone

import httpx
from dateutil import parser as dateparser
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from ..config import get_settings
from ..models import CropPriceSnapshot
from .district_points import POINTS

_settings = get_settings()

log = logging.getLogger(__name__)

RESOURCE_ID = "35985678-0d79-46b4-9ed6-6f13308a1d24"
API_URL = f"https://api.data.gov.in/resource/{RESOURCE_ID}"

# Snapshots older than this are refetched on the next request.
STALE_AFTER = timedelta(hours=6)


# data.gov.in silently ignores requests carrying httpx's default User-Agent
# (they hang until timeout), so always identify the app.
_HEADERS = {"User-Agent": "BharatFarms/1.0"}

# Common Agmarknet commodities, for the search box before the DB warms up.
COMMON_COMMODITIES = [
    "Wheat", "Rice", "Paddy", "Maize", "Bajra", "Jowar", "Barley",
    "Soybean", "Groundnut", "Mustard", "Sunflower", "Cotton",
    "Onion", "Potato", "Tomato", "Garlic", "Ginger", "Green Chilli",
    "Gram", "Tur", "Moong", "Urad", "Masur", "Ragi", "Jute",
    "Sugarcane", "Turmeric", "Coriander", "Cumin", "Banana", "Apple",
]

# Our crop name -> Agmarknet's exact spelling (filters need an exact match).
_OFFICIAL = {
    "Paddy": "Paddy(Common)",
    "Bajra": "Bajra(Pearl Millet/Cumbu)",
    "Jowar": "Jowar(Sorghum)",
    "Barley": "Barley(Jau)",
    "Soybean": "Soyabean",
    "Ginger": "Ginger(Green)",
    "Gram": "Bengal Gram(Gram)(Whole)",
    "Tur": "Arhar(Tur/Red Gram)(Whole)",
    "Moong": "Green Gram(Moong)(Whole)",
    "Urad": "Black Gram(Urd Beans)(Whole)",
    "Masur": "Lentil(Masur)(Whole)",
    "Ragi": "Ragi(Finger Millet)",
    "Coriander": "Coriander(Leaves)",
    "Cumin": "Cummin Seed(Jeera)",
}
_FROM_OFFICIAL = {v.lower(): k for k, v in _OFFICIAL.items()}
_SYNONYMS = {
    "soyabean": "Soybean", "soya bean": "Soybean", "bengal gram": "Gram", "chana": "Gram",
    "chickpea": "Gram", "arhar": "Tur", "red gram": "Tur", "pigeon pea": "Tur",
    "green gram": "Moong", "black gram": "Urad", "lentil": "Masur", "jeera": "Cumin",
    "pearl millet": "Bajra", "sorghum": "Jowar", "finger millet": "Ragi",
    "chilli": "Green Chilli", "corn": "Maize", "haldi": "Turmeric",
    "rice (boro)": "Rice", "rice (sali)": "Rice",
}
_OFFICIAL_STATE = {
    "Chhattisgarh": "Chattisgarh", "Jammu And Kashmir": "Jammu and Kashmir",
    "Kerala": "Keralam", "Delhi": "NCT of Delhi", "Puducherry": "Pondicherry",
}
_FROM_OFFICIAL_STATE = {v.lower(): k for k, v in _OFFICIAL_STATE.items()}


def canonical(name: str) -> str:
    """One display name per crop, whatever the farmer or Agmarknet calls it."""
    text = (name or "").strip()
    low = text.lower()
    return _FROM_OFFICIAL.get(low) or _SYNONYMS.get(low) or text.title()


class PricesUnavailable(RuntimeError):
    pass


def _num(value) -> float | None:
    if value in (None, "", "NA", "-"):
        return None
    try:
        number = float(str(value).replace(",", "").strip())
        return number if number >= 1 else None  # 0 and 0.01 are placeholder entries
    except (TypeError, ValueError):
        return None


def _parse_date(value) -> date | None:
    if not value:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(str(value).strip(), fmt).date()
        except ValueError:
            continue
    try:
        return dateparser.parse(str(value), dayfirst=True).date()
    except (ValueError, OverflowError):
        return None


def normalize_record(rec: dict) -> dict | None:
    """Map one API record to CropPriceSnapshot kwargs. Returns None if unusable."""
    def pick(*keys: str):
        for k in keys:
            if k in rec and rec[k] not in (None, ""):
                return rec[k]
        return None

    commodity = pick("commodity", "Commodity")
    arrival = _parse_date(pick("arrival_date", "Arrival_Date", "arrival_date "))
    if not commodity or not arrival:
        return None

    state = str(pick("state", "State") or "").strip()
    return {
        "commodity": canonical(str(commodity)),
        "variety": str(pick("variety", "Variety") or "").strip(),
        "state": _FROM_OFFICIAL_STATE.get(state.lower(), state.title()),
        "district": str(pick("district", "District") or "").strip().title(),
        "market": str(pick("market", "Market") or "").strip().title(),
        "min_price": _num(pick("min_price", "Min_Price", "min_x0020_price")),
        "max_price": _num(pick("max_price", "Max_Price", "max_x0020_price")),
        "modal_price": _num(pick("modal_price", "Modal_Price", "modal_x0020_price")),
        "arrival_date": arrival,
    }


_TIMEOUT = 12
_HISTORY_DAYS = 4  # past dates fetched per visit
_HISTORY_BUDGET = 4  # seconds
_cooldown_until: datetime | None = None
# (crop, state) -> earliest next fetch, so misses are not retried on every request.
_next_try: dict[tuple[str, str], datetime] = {}
_locks: dict[tuple[str, str], asyncio.Lock] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _pause(delay: timedelta) -> None:
    global _cooldown_until
    _cooldown_until = _now() + delay


async def _fetch(
    client: httpx.AsyncClient, commodity: str, state: str | None, limit: int, on: date | None = None
) -> list[dict]:
    """Newest rows first, or the rows for one date."""
    params: dict[str, str | int] = {
        "api-key": _settings.data_gov_key,
        "format": "json",
        "limit": limit,
        "filters[Commodity]": _OFFICIAL.get(commodity, commodity),
    }
    if state:
        params["filters[State]"] = _OFFICIAL_STATE.get(state, state)
    if on:
        params["filters[Arrival_Date]"] = on.strftime("%d/%m/%Y")
    else:
        params["sort[Arrival_Date]"] = "desc"
    try:
        resp = await client.get(API_URL, params=params)
        if resp.status_code == 429:
            _pause(timedelta(minutes=1))
            raise PricesUnavailable("data.gov.in rate limit reached")
        resp.raise_for_status()
        records = resp.json().get("records") or []
    except (httpx.HTTPError, ValueError) as exc:
        # Never include the exception text: it contains the request URL and key.
        raise PricesUnavailable(f"data.gov.in failed: {type(exc).__name__}") from exc
    rows = [r for r in map(normalize_record, records) if r and r["commodity"] == commodity]
    if state:
        rows = [r for r in rows if r["state"] == state]
    return rows


def _sample_dates(today: date, have: set[date]) -> list[date]:
    """Past dates to fetch so there is a trend, skipping ones already stored."""
    # The shared sample key allows only ~30 requests at a time, 10 rows each.
    offsets = range(7, 98, 7) if _settings.data_gov_in_api_key else (7, 28, 56)
    out = []
    for offset in offsets:
        day = today - timedelta(days=offset)
        if day.weekday() == 6:  # most mandis close on Sunday
            day -= timedelta(days=1)
        if not any(abs((day - d).days) <= 2 for d in have):
            out.append(day)
    return out


async def refresh(session: Session, commodity: str, state: str | None) -> int:
    """Fetch and store the newest rows, usually several days' worth.

    Raises PricesUnavailable."""
    commodity = canonical(commodity)
    state = state.strip().title() if state else None
    if _cooldown_until and _now() < _cooldown_until:
        raise PricesUnavailable("data.gov.in recently failed; waiting before retrying")

    # An own key allows large pages, so one request covers day-on-day change too.
    limit = 1000 if _settings.data_gov_in_api_key else 10
    async with httpx.AsyncClient(timeout=_TIMEOUT, headers=_HEADERS) as client:
        try:
            rows = await _fetch(client, commodity, state, limit)
        except PricesUnavailable:
            if not (_cooldown_until and _now() < _cooldown_until):
                _pause(timedelta(minutes=2))
            raise
    return upsert_snapshots(session, rows)


async def refresh_history(session: Session, commodity: str, state: str | None) -> int:
    """Fill a few gaps in the past months. Later calls fill the rest."""
    have = {r.arrival_date for r in _rows_for(session, commodity, state)}
    days = _sample_dates(date.today(), have)[:_HISTORY_DAYS] if have else []
    if not days:
        return 0
    limit = 200 if _settings.data_gov_in_api_key else 10
    rows: list[dict] = []
    async with httpx.AsyncClient(timeout=_TIMEOUT, headers=_HEADERS) as client:
        tasks = [asyncio.create_task(_fetch(client, commodity, state, limit, on=d)) for d in days]
        # After a burst of requests data.gov.in stops answering, so don't wait long.
        done, late = await asyncio.wait(tasks, timeout=_HISTORY_BUDGET)
        for task in late:
            task.cancel()
        await asyncio.gather(*late, return_exceptions=True)
        for task in done:
            if task.exception() is None:
                rows += task.result()
    if len(rows) == 0 or late:
        log.info("price history for %s: %d of %d dates answered", commodity, len(done), len(days))
    return upsert_snapshots(session, rows)


def upsert_snapshots(session: Session, rows: list[dict]) -> int:
    """Insert rows not stored yet. Rows are all for one commodity."""
    if not rows:
        return 0
    stored = session.exec(
        select(CropPriceSnapshot.market, CropPriceSnapshot.arrival_date).where(
            CropPriceSnapshot.commodity == rows[0]["commodity"],
            CropPriceSnapshot.arrival_date >= min(r["arrival_date"] for r in rows),
        )
    ).all()
    seen = {(market, day) for market, day in stored}
    inserted = 0
    for row in rows:
        key = (row["market"], row["arrival_date"])
        if key in seen:
            continue
        seen.add(key)
        session.add(CropPriceSnapshot(**row))
        inserted += 1
    if inserted:
        try:
            session.commit()
        except IntegrityError:  # another request stored the same rows first
            session.rollback()
            return 0
    return inserted


def _latest_fetch(session: Session, commodity: str, state: str | None) -> datetime | None:
    stmt = select(func.max(CropPriceSnapshot.fetched_at)).where(
        func.lower(CropPriceSnapshot.commodity) == commodity.lower()
    )
    if state:
        stmt = stmt.where(func.lower(CropPriceSnapshot.state) == state.lower())
    return session.exec(stmt).first()


def is_stale(session: Session, commodity: str, state: str | None) -> bool:
    if not state:
        # Lookups for single states also store rows, so recent rows only count as
        # an all-India fetch when they come from several states.
        states = session.exec(
            select(CropPriceSnapshot.state).distinct().where(
                func.lower(CropPriceSnapshot.commodity) == commodity.lower(),
                CropPriceSnapshot.fetched_at >= _now() - STALE_AFTER,
            )
        ).all()
        return len(states) < 5
    last = _latest_fetch(session, commodity, state)
    if last is None:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - last > STALE_AFTER


async def ensure_fresh(session: Session, commodity: str, state: str | None) -> None:
    """Fetch + store if we have nothing recent. Swallows upstream errors."""
    commodity = canonical(commodity)
    state = state.strip().title() if state else None
    key = (commodity, state or "")
    async with _locks.setdefault(key, asyncio.Lock()):
        wait_until = _next_try.get(key)
        if wait_until and _now() < wait_until:
            return
        if not is_stale(session, commodity, state):
            return
        try:
            await refresh(session, commodity, state)
            _next_try[key] = _now() + timedelta(hours=1)
        except PricesUnavailable as exc:
            log.warning("prices for %s/%s: %s", commodity, state or "India", exc)
            _next_try[key] = _now() + timedelta(minutes=1)


async def ensure_history(session: Session, commodity: str, state: str | None) -> None:
    """ensure_fresh, plus older dates for charts and outlooks."""
    await ensure_fresh(session, commodity, state)
    commodity = canonical(commodity)
    state = state.strip().title() if state else None
    key = (commodity, f"history:{state or ''}")
    async with _locks.setdefault(key, asyncio.Lock()):
        wait_until = _next_try.get(key)
        if wait_until and _now() < wait_until:
            return
        _next_try[key] = _now() + timedelta(minutes=10)
        await refresh_history(session, commodity, state)


def _rows_for(session: Session, commodity: str, state: str | None) -> list[CropPriceSnapshot]:
    stmt = select(CropPriceSnapshot).where(
        func.lower(CropPriceSnapshot.commodity) == canonical(commodity).lower(),
        CropPriceSnapshot.modal_price.is_not(None),
        CropPriceSnapshot.arrival_date >= date.today() - timedelta(days=365),
    )
    if state:
        stmt = stmt.where(func.lower(CropPriceSnapshot.state) == state.strip().lower())
    return list(session.exec(stmt.order_by(CropPriceSnapshot.arrival_date.desc())))


def _by_date(rows: list[CropPriceSnapshot], state: str | None) -> dict[date, list[CropPriceSnapshot]]:
    days: dict[date, list[CropPriceSnapshot]] = {}
    for r in rows:
        days.setdefault(r.arrival_date, []).append(r)
    if not state:
        # An all-India figure from one or two states would be misleading, so keep
        # only days with at least half the coverage of the best day.
        spread = {d: len({r.state for r in v}) for d, v in days.items()}
        most = max(spread.values(), default=0)
        days = {d: v for d, v in days.items() if spread[d] * 2 >= most}
    return days


def get_quote(session: Session, commodity: str, state: str | None) -> dict | None:
    days = _by_date(_rows_for(session, commodity, state), state)
    if not days:
        return None
    latest = max(days)
    today_rows = days[latest]
    modal = round(statistics.median(r.modal_price for r in today_rows), 2)

    # Compare only mandis that reported on both days. Medians over different
    # sets of mandis would show swings that never happened.
    prev_date = prev_modal = change_abs = change_pct = None
    now_by_market = {r.market: r.modal_price for r in today_rows}
    for day in sorted((d for d in days if d < latest), reverse=True):
        before = {r.market: r.modal_price for r in days[day]}
        common = [m for m in now_by_market if before.get(m)]
        if len(common) >= 3:
            ratio = statistics.median(now_by_market[m] / before[m] for m in common)
            if ratio > 0:
                prev_date = day
                prev_modal = round(modal / ratio, 2)
                change_abs = round(modal - prev_modal, 2)
                change_pct = round((ratio - 1) * 100, 1)
            break

    mins = [r.min_price for r in today_rows if r.min_price is not None]
    maxs = [r.max_price for r in today_rows if r.max_price is not None]
    count = len(now_by_market)
    return {
        "commodity": today_rows[0].commodity,
        "variety": "",
        "state": state or "India",
        "district": "",
        "market": f"{count} mandi" + ("" if count == 1 else "s"),
        "modal_price": modal,
        "min_price": round(min(mins), 2) if mins else None,
        "max_price": round(max(maxs), 2) if maxs else None,
        "arrival_date": latest,
        "prev_date": prev_date,
        "prev_modal_price": prev_modal,
        "change_abs": change_abs,
        "change_pct": change_pct,
    }


# --- nearest mandis -------------------------------------------------------
_NEAR_MAX_KM = 150
_NEAR_MANDIS = 5


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 12742 * math.asin(math.sqrt(h))


def district_point(place: str) -> tuple[float, float] | None:
    """Coordinates when `place` is a district Agmarknet reports from."""
    low = place.strip().lower()
    return next((p for (_, d), p in POINTS.items() if d.lower() == low), None)


async def ensure_nearby(session: Session, commodity: str, here: tuple[float, float]) -> None:
    """Fresh prices for the state(s) around a location, including across a border."""
    closest = sorted((_km(here, p), state) for (state, _), p in POINTS.items())[:6]
    states = list(dict.fromkeys(s for km, s in closest if km <= _NEAR_MAX_KM))[:2]
    await asyncio.gather(*(ensure_fresh(session, commodity, s) for s in states))


def get_nearby(session: Session, commodity: str, here: tuple[float, float]) -> dict | None:
    """The latest rate at each of the closest mandis, and the middle of them.

    Closeness is judged by the mandi's district headquarters. That ranks mandis
    well but is not the distance to the mandi itself, so none is reported."""
    latest: dict[tuple[str, str], CropPriceSnapshot] = {}
    recent = date.today() - timedelta(days=5)
    for row in _rows_for(session, commodity, None):  # newest first
        if row.arrival_date < recent:
            break
        latest.setdefault((row.state, row.market), row)
    found = sorted(
        (
            (_km(here, POINTS[(r.state, r.district)]), r)
            for r in latest.values()
            if (r.state, r.district) in POINTS
        ),
        key=lambda pair: (pair[0], pair[1].market),
    )
    found = [(km, r) for km, r in found if km <= _NEAR_MAX_KM]
    if not found:
        return None
    reach = found[min(_NEAR_MANDIS, len(found)) - 1][0]
    found = [(km, r) for km, r in found if km <= reach]  # whole districts, no arbitrary cut
    rates = [r.modal_price for _, r in found]
    count = len(found)
    return {
        "commodity": found[0][1].commodity,
        "variety": "",
        "state": "Near you",
        "district": "",
        "market": f"{count} mandi" + ("" if count == 1 else "s") + " near you",
        "modal_price": round(statistics.median(rates), 2),
        "min_price": min(rates),
        "max_price": max(rates),
        "arrival_date": max(r.arrival_date for _, r in found),
        "mandis": [
            {
                "market": r.market,
                "district": r.district,
                "state": r.state,
                "modal_price": r.modal_price,
                "arrival_date": r.arrival_date,
            }
            for _, r in found[:8]
        ],
    }


def get_history(
    session: Session, commodity: str, state: str | None, days: int = 45
) -> list[dict]:
    cutoff = date.today() - timedelta(days=days)
    return [
        {
            "arrival_date": d,
            "modal_price": round(statistics.median(r.modal_price for r in rows), 2),
        }
        for d, rows in sorted(_by_date(_rows_for(session, commodity, state), state).items())
        if d >= cutoff
    ]
