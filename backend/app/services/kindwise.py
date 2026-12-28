"""Kindwise crop.health: identifies crop diseases and pests from a photo.

Each check uses one credit, so callers must cope with None (no key, no credit
left, or no answer) by falling back to the general vision model.
Docs: https://crop.kindwise.com/docs
"""
from __future__ import annotations

import logging

import httpx

from ..config import get_settings

_settings = get_settings()
log = logging.getLogger(__name__)

URL = "https://crop.kindwise.com/api/v1/identification"
_DETAILS = "common_names,type,description,symptoms,treatment"
_MIN_PROBABILITY = 0.05


def enabled() -> bool:
    return bool(_settings.kindwise_api_key)


async def identify(image: bytes, mime: str) -> dict | None:
    """{is_plant, problems: [{name, scientific_name, probability, ...}]} or None."""
    if not enabled():
        return None
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.post(
                URL,
                params={"details": _DETAILS, "language": "en"},
                headers={"Api-Key": _settings.kindwise_api_key},
                files={"images": ("plant", image, mime)},
            )
        resp.raise_for_status()
        result = resp.json()["result"]
        found = result["disease"]["suggestions"]
        return {
            "is_plant": bool(result.get("is_plant", {}).get("binary", True)),
            "problems": [
                {
                    "name": s["name"],
                    "scientific_name": s.get("scientific_name") or "",
                    "probability": float(s["probability"]),
                    "details": s.get("details") or {},
                }
                for s in found[:3]
                if float(s["probability"]) >= _MIN_PROBABILITY
            ],
        }
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
        code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else ""
        log.warning("Kindwise check failed: %s %s", type(exc).__name__, code)
        return None


def as_notes(found: dict) -> str:
    """The findings as text, for the model that writes the farmer's answer."""
    lines = []
    for p in found["problems"]:
        d = p["details"]
        lines.append(f"- {p['name']} ({p['scientific_name']}), {p['probability']:.0%} likely")
        for label in ("symptoms", "treatment"):
            if d.get(label):
                lines.append(f"  {label}: {d[label]}")
    return "\n".join(lines)[:6000]


def as_answer(found: dict) -> str:
    """A plain English answer for when no language model is available."""
    if not found["problems"]:
        return "No disease or pest could be named from this photo. Try a closer photo in daylight."
    top = found["problems"][0]
    lines = [f"Most likely: {top['name']} ({top['probability']:.0%} likely)"]
    if top["details"].get("description"):
        lines.append(top["details"]["description"])
    care = top["details"].get("treatment") or {}
    for label in ("prevention", "biological"):
        for step in (care.get(label) or [])[:3]:
            lines.append(f"- {step}")
    lines.append("Confirm with your local extension officer before treating.")
    return "\n\n".join(lines)
