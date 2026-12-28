"""Crop photo diagnosis: Kindwise names the problem, OpenAI explains it in the
farmer's language. Either one works alone if the other is unavailable."""
from __future__ import annotations

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool

from ..services import kindwise, openai_client

router = APIRouter(prefix="/api/health", tags=["crop-health"])

# Vercel rejects request bodies over 4.5 MB; the page shrinks photos before upload.
MAX_IMAGE_BYTES = 12 * 1024 * 1024
ALLOWED_MIME = {"image/jpeg", "image/png", "image/webp"}


@router.post("/diagnose")
async def diagnose(
    file: UploadFile = File(...),
    language: str = Form("hi"),
    crop: str = Form(""),
):
    mime = file.content_type or "image/jpeg"
    if mime not in ALLOWED_MIME:
        raise HTTPException(422, "Upload a JPEG, PNG or WebP image.")
    data = await file.read()
    if not data:
        raise HTTPException(422, "Empty image upload.")
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "Image too large (max 12 MB).")

    found = await kindwise.identify(data, mime)
    if found and not found["is_plant"]:
        raise HTTPException(422, "No plant could be seen in that photo. Take a closer one in daylight.")

    lang = openai_client.language_name(language)
    crop_hint = f" The crop is {crop}." if crop.strip() else ""
    system = (
        "You are a plant pathologist helping Indian smallholder farmers. "
        f"Answer in {lang}, in short labelled sections. Plain text only, no Markdown."
    )
    prompt = (
        f"Examine this crop photo.{crop_hint} Identify the crop if you can, then the "
        "most likely disease, pest or deficiency, your confidence, and 2-4 concrete, "
        "low-cost management steps. If the plant looks healthy, say so. "
        "End with a one-line caution to confirm with a local extension officer."
    )
    if found:
        prompt += (
            "\n\nA specialist crop disease service examined the same photo and returned the "
            "candidates below. Treat its first result as the most likely answer and give its "
            "percentage as the confidence, unless the photo or the stated crop clearly "
            "contradicts it, in which case say so. Use its treatment notes, adapted to India. "
            "Do not state pesticide doses; point to the product label.\n"
            + (kindwise.as_notes(found) or "It found no disease or pest it could name.")
        )
    checked_by = "Kindwise" if found and found["problems"] else ""
    try:
        result = await run_in_threadpool(
            openai_client.vision_analyze, data, mime, prompt, system=system
        )
    except Exception as exc:  # noqa: BLE001
        if found:
            return {"diagnosis": kindwise.as_answer(found), "language": "en", "checked_by": "Kindwise"}
        if isinstance(exc, openai_client.OpenAIUnavailable):
            raise HTTPException(503, str(exc)) from exc
        raise HTTPException(502, openai_client.friendly_error(exc)) from exc

    return {"diagnosis": result, "language": language, "checked_by": checked_by}
