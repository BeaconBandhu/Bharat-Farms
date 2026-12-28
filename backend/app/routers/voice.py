"""Voice: OpenAI speech-to-text and a small text assistant.

Reading answers aloud happens in the browser: OpenAI retires every
/v1/audio/speech model on 2027-01-06, and device voices are free.

Covers the major Indian languages via ISO-639-1 codes.
"""
from __future__ import annotations

import asyncio
import re

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from sqlmodel import Session, select

from ..deps import get_device, get_session
from ..models import Device, NewsItem, Plot, PlotAnalysis, WatchlistItem
from ..schemas import AssistantRequest
from ..services import openai_client, prices as price_svc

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

    asked = await _asked_prices(session, device.id, topic)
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
    return {"reply": reply, "language": language}


def _question_topic(message: str, talk: str) -> dict:
    """The crops, state and language of a question asked in any language."""
    data = openai_client.chat_json(
        (f"Conversation so far:\n{talk}\n" if talk else "") + f"Question: {message}",
        system=(
            "Read a farmer's question. Return JSON: "
            '{"price_crops": [], "state": "", "language": ""}. '
            "price_crops: English names of crops whose market price is needed to answer, "
            "including a crop carried over from the conversation; empty if no price is needed. "
            f"Use these names where they fit: {', '.join(price_svc.COMMON_COMMODITIES)}. "
            "state: the Indian state named, or the one containing the named district, city or "
            "mandi, in English; else empty. "
            f"language: the question's language, one of {', '.join(openai_client.LANGUAGE_NAMES)}."
        ),
    )
    crops = data.get("price_crops")
    language = str(data.get("language") or "").lower()
    return {
        "crops": [c.strip() for c in crops if isinstance(c, str) and c.strip()][:3]
        if isinstance(crops, list) else [],
        "state": str(data.get("state") or "").strip(),
        "language": language if language in openai_client.LANGUAGE_NAMES else "",
    }


async def _asked_prices(session: Session, device_id: str, topic: dict) -> list[str]:
    """Current rates for the crops asked about: all India, plus the farmer's state."""
    if not topic["crops"]:
        return []
    state = topic["state"] or session.exec(
        select(Plot.state).where(Plot.device_id == device_id).order_by(Plot.locked_at.desc())
    ).first()
    wanted = [(c, area) for c in topic["crops"] for area in ([None, state] if state else [None])]
    await asyncio.gather(*(price_svc.ensure_fresh(session, c, area) for c, area in wanted))
    return [_price_line(session, c, area) for c, area in wanted]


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
