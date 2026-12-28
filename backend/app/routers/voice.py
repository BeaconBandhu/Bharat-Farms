"""Voice: OpenAI speech-to-text and a small text assistant.

Reading answers aloud happens in the browser: OpenAI retires every
/v1/audio/speech model on 2027-01-06, and device voices are free.

Covers the major Indian languages via ISO-639-1 codes.
"""
from __future__ import annotations

import asyncio
import re

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from sqlmodel import Session, select

from ..deps import get_device, get_session
from ..models import Device, NewsItem, Plot, PlotAnalysis, WatchlistItem
from ..schemas import AssistantRequest
from ..services import open_meteo, openai_client, prices as price_svc

router = APIRouter(prefix="/api/voice", tags=["voice"])

MAX_AUDIO_BYTES = 25 * 1024 * 1024


@router.get("/languages")
def languages():
    return {"languages": openai_client.LANGUAGE_NAMES}


@router.post("/stt")
async def speech_to_text(
    file: UploadFile = File(...),
    language: str = Form("hi"),
):
    data = await file.read()
    if not data:
        raise HTTPException(422, "Empty audio upload.")
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "Audio file too large (max 25 MB).")
    try:
        text = await run_in_threadpool(
            openai_client.transcribe, data, file.filename or "audio.webm", language
        )
    except openai_client.OpenAIUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, openai_client.friendly_error(exc)) from exc
    return {"text": text, "language": language}


@router.post("/assistant")
async def assistant(
    payload: AssistantRequest,
    device: Device = Depends(get_device),
    session: Session = Depends(get_session),
):
    talk = "".join(f"{t.who}: {t.text}\n" for t in payload.history)
    try:
        topic = await run_in_threadpool(_question_topic, payload.message, talk)
    except openai_client.OpenAIUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc

    here = (payload.lat, payload.lon) if None not in (payload.lat, payload.lon) else None
    asked, needs_location = await _asked_prices(session, device.id, topic, here)
    context = "\n".join(asked + [_build_context(session, device.id, payload.plot_id)])
    # Answer in the language of the question, whatever the picker says.
    language = topic["language"] or payload.language
    lang = openai_client.language_name(language)
    system = (
        f"You are Bharat Farms, a helpful assistant for Indian farmers. "
        f"Answer in {lang}. Be concise and practical. For prices, news and "
        f"facts about the farmer's own field use ONLY the context below, and say so plainly "
        f"when it is missing. Prices are per quintal (100 kg). When giving one, name its area "
        f"and date, and work out totals if a quantity is given, before mandi charges. "
        f"When nearby mandis are listed, use their middle price for the total and name the two "
        f"or three closest with their own rates. Never state a distance. "
        f"For general farming questions use sound Indian agronomy. "
        f"Never invent prices. Plain text only, no Markdown. "
        f"Suggest the local Krishi Vigyan Kendra for risky decisions."
    )
    prompt = f"Context:\n{context}\n\n"
    if talk:
        prompt += f"Conversation so far:\n{talk}\n"
    prompt += f"Farmer's question: {payload.message}"
    try:
        reply = await run_in_threadpool(openai_client.chat, prompt, system=system)
    except openai_client.OpenAIUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, openai_client.friendly_error(exc)) from exc
    # The reply is shown as is and read aloud, so stray Markdown marks must go.
    reply = re.sub(r"\*\*|__|`|^#+ *", "", reply, flags=re.M)
    return {"reply": reply, "language": language, "needs_location": needs_location}


def _question_topic(message: str, talk: str) -> dict:
    """The crops, state and language of a question asked in any language."""
    data = openai_client.chat_json(
        (f"Conversation so far:\n{talk}\n" if talk else "") + f"Question: {message}",
        system=(
            "Read a farmer's question. Return JSON: "
            '{"price_crops": [], "place": "", "state": "", "language": ""}. '
            "price_crops: English names of crops whose market price is needed to answer, "
            "including a crop carried over from the conversation; empty if no price is needed. "
            f"Use these names where they fit: {', '.join(price_svc.COMMON_COMMODITIES)}. "
            "place: the village, city, district or mandi named, in English, without the state; "
            "else empty. state: the Indian state named or containing that place, in English; "
            "else empty. A place carried over from the conversation counts. "
            f"language: the question's language, one of {', '.join(openai_client.LANGUAGE_NAMES)}."
        ),
    )
    crops = data.get("price_crops")
    language = str(data.get("language") or "").lower()
    return {
        "crops": [c.strip() for c in crops if isinstance(c, str) and c.strip()][:3]
        if isinstance(crops, list) else [],
        "place": str(data.get("place") or "").strip()[:80],
        "state": str(data.get("state") or "").strip(),
        "language": language if language in openai_client.LANGUAGE_NAMES else "",
    }


async def _asked_prices(
    session: Session, device_id: str, topic: dict, here: tuple[float, float] | None
) -> tuple[list[str], bool]:
    """(rates for the crops asked about, whether a location would improve them).

    Uses the mandis closest to the place named, else to the farmer, else to
    their saved field. Falls back to the state, then to all India."""
    if not topic["crops"]:
        return [], False
    label, point = "the farmer", here
    if topic["place"]:
        label, point = topic["place"], await _find_place(topic["place"], topic["state"])
    elif topic["state"]:
        point = None  # asked about a whole state
    elif not here:
        plot = session.exec(
            select(Plot).where(Plot.device_id == device_id).order_by(Plot.locked_at.desc())
        ).first()
        if plot:
            label, point = "the farmer's saved field", (plot.centroid_lat, plot.centroid_lon)

    lines = []
    for crop in topic["crops"]:
        if point:
            await price_svc.ensure_nearby(session, crop, point)
            near = price_svc.get_nearby(session, crop, point)
            if near:
                lines.append(_near_line(near, label))
                continue
            lines.append(f"{crop}: no mandi near {label} reported a price in the last 5 days.")
        area = topic["state"] or None
        await price_svc.ensure_fresh(session, crop, area)
        lines.append(_price_line(session, crop, area))
    return lines, not (point or topic["place"] or topic["state"])


async def _find_place(place: str, state: str) -> tuple[float, float] | None:
    point = price_svc.district_point(place)
    if point:
        return point
    try:
        found = await open_meteo.search_places(place)
    except (httpx.HTTPError, ValueError, KeyError):
        return None
    if state:  # many Indian towns share a name
        found = [p for p in found if state.lower() in p["region"].lower()]
    return (found[0]["lat"], found[0]["lon"]) if found else None


def _near_line(near: dict, label: str) -> str:
    each = "; ".join(
        f"{m['market']} ({m['district']} district) Rs {m['modal_price']:g} on {m['arrival_date']}"
        for m in near["mandis"]
    )
    return (
        f"{near['commodity']} near {label}: middle price Rs {near['modal_price']:g} per quintal, "
        f"{near['market'].removesuffix(' near you')} in the closest districts, latest {near['arrival_date']}. Closest first: {each}."
    )


def _price_line(session: Session, crop: str, state: str | None) -> str:
    area = state or "all India"
    quote = price_svc.get_quote(session, crop, state)
    if not quote:
        return f"{crop} ({area}): no recent price data."
    line = (
        f"{crop} ({area}): middle price Rs {quote['modal_price']:g} per quintal across "
        f"{quote['market']} on {quote['arrival_date']}"
    )
    if quote["min_price"] and quote["max_price"]:
        line += f", range Rs {quote['min_price']:g} to {quote['max_price']:g}"
    if quote["change_pct"] is not None:
        line += f", change {quote['change_pct']}% since {quote['prev_date']}"
    return line + "."


def _build_context(session: Session, device_id: str, plot_id: int | None) -> str:
    lines: list[str] = []

    stmt = select(Plot).where(Plot.device_id == device_id)
    if plot_id:
        stmt = stmt.where(Plot.id == plot_id)
    for plot in session.exec(stmt.order_by(Plot.locked_at.desc()).limit(3)).all():
        analysis = session.exec(
            select(PlotAnalysis).where(PlotAnalysis.plot_id == plot.id)
        ).first()
        crops = ", ".join(c.get("crop", "") for c in (analysis.inferred_crops if analysis else []))
        lines.append(
            f"Plot '{plot.name}': {plot.area_hectares:.2f} ha in "
            f"{plot.district or '?'}, {plot.state or '?'}."
            + (f" Likely crops: {crops}." if crops else "")
        )

    watches = session.exec(
        select(WatchlistItem).where(WatchlistItem.device_id == device_id)
    ).all()
    for w in watches[:8]:
        lines.append(_price_line(session, w.commodity, w.state or None))

    news = session.exec(
        select(NewsItem).order_by(NewsItem.published_at.desc()).limit(6)
    ).all()
    for n in news:
        lines.append(f"News [{n.impact}] {n.crop}: {n.title}")

    return "\n".join(lines) if lines else "No saved plots, watchlist or news yet."
