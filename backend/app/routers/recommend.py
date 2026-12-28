"""Smart crop recommendation from a short questionnaire.

Uses OpenAI when configured, otherwise matches crops on season, soil, rainfall
and region so the page still gives a useful answer.
"""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from ..config import get_settings
from ..services import openai_client, region_priors

router = APIRouter(prefix="/api", tags=["recommend"])
_settings = get_settings()

# crop: (seasons, suitable soils, water need, rainfall in mm it grows well with)
_CROPS: dict[str, tuple[set[str], set[str], str, tuple[int, int]]] = {
    "Rice": ({"Kharif"}, {"Clay Loam", "Alluvial"}, "high", (1000, 2500)),
    "Maize": ({"Kharif", "Rabi", "Zaid"}, {"Loamy", "Alluvial", "Red Soil"}, "medium", (500, 1100)),
    "Cotton": ({"Kharif"}, {"Black Soil", "Clay Loam"}, "medium", (500, 1100)),
    "Soybean": ({"Kharif"}, {"Black Soil", "Clay Loam", "Loamy"}, "medium", (600, 1100)),
    "Groundnut": ({"Kharif", "Zaid"}, {"Sandy", "Red Soil", "Loamy"}, "low", (450, 1000)),
    "Bajra": ({"Kharif"}, {"Sandy", "Loamy", "Red Soil"}, "low", (250, 700)),
    "Jowar": ({"Kharif", "Rabi"}, {"Black Soil", "Red Soil", "Clay Loam"}, "low", (400, 900)),
    "Ragi": ({"Kharif"}, {"Red Soil", "Loamy", "Sandy"}, "low", (450, 1100)),
    "Tur": ({"Kharif"}, {"Black Soil", "Red Soil", "Loamy"}, "low", (550, 1100)),
    "Moong": ({"Kharif", "Zaid"}, {"Loamy", "Sandy", "Alluvial"}, "low", (350, 900)),
    "Urad": ({"Kharif", "Zaid"}, {"Black Soil", "Loamy", "Clay Loam"}, "low", (500, 1000)),
    "Sugarcane": ({"Zaid"}, {"Alluvial", "Clay Loam", "Black Soil"}, "high", (900, 2000)),
    "Wheat": ({"Rabi"}, {"Alluvial", "Loamy", "Clay Loam"}, "medium", (300, 1000)),
    "Mustard": ({"Rabi"}, {"Loamy", "Alluvial", "Sandy"}, "low", (250, 700)),
    "Gram": ({"Rabi"}, {"Black Soil", "Loamy", "Clay Loam"}, "low", (350, 950)),
    "Masur": ({"Rabi"}, {"Alluvial", "Loamy", "Clay Loam"}, "low", (350, 900)),
    "Barley": ({"Rabi"}, {"Sandy", "Loamy", "Alluvial"}, "low", (250, 700)),
    "Potato": ({"Rabi"}, {"Loamy", "Alluvial", "Sandy"}, "medium", (300, 1000)),
    "Onion": ({"Rabi", "Kharif"}, {"Loamy", "Alluvial", "Red Soil", "Black Soil"}, "medium", (400, 900)),
    "Sunflower": ({"Rabi", "Zaid"}, {"Black Soil", "Red Soil", "Loamy"}, "medium", (400, 900)),
    "Cumin": ({"Rabi"}, {"Sandy", "Loamy"}, "low", (150, 500)),
    "Watermelon": ({"Zaid"}, {"Sandy", "Alluvial", "Loamy"}, "medium", (200, 800)),
}
_WATER_ORDER = {"low": 0, "medium": 1, "high": 2}


def _rule_based(payload: "RecommendIn", local: list[str]) -> dict:
    """Season, soil, rainfall and region matching; needs no AI key."""
    ranked = []
    for crop, (seasons, soils, water, (low, high)) in _CROPS.items():
        if payload.season and payload.season not in seasons:
            continue
        score, why = 0.0, []
        if crop in local:
            score += 2
            why.append("widely grown in your state")
        if payload.soil_type in soils:
            score += 2
            soil = payload.soil_type.lower()
            why.append(f"suits {soil}" if "soil" in soil else f"suits {soil} soil")
        if payload.rainfall_mm:
            if low <= payload.rainfall_mm <= high:
                score += 2
                why.append(f"grows well with about {payload.rainfall_mm:.0f} mm of rain")
            elif payload.rainfall_mm < low:
                score -= 1
                why.append("needs irrigation at this rainfall")
            else:
                score -= 1
                why.append("needs good drainage at this rainfall")
        ranked.append((-score, _WATER_ORDER[water], crop, water, why))
    ranked.sort()
    crops = []
    for _, _, crop, water, why in ranked[:5]:
        text = ", ".join(why) or "in season now"
        crops.append({"crop": crop, "why": text[0].upper() + text[1:] + ".", "water_need": water})
    return {
        "crops": crops,
        "notes": "Matched on season, soil, rainfall and what your state usually grows. "
        "Budget is not used here. Confirm with your local Krishi Vigyan Kendra before sowing.",
        "ai": False,
    }


class RecommendIn(BaseModel):
    location: str = ""
    state: str = ""
    soil_type: str = ""
    season: str = ""
    rainfall_mm: float | None = None
    land_size_ha: float | None = None
    budget_inr: float | None = None
    language: str = "en"


@router.post("/recommend")
async def recommend(payload: RecommendIn):
    priors = region_priors.likely_crops(payload.state or payload.location)

    if not _settings.openai_enabled:
        return _rule_based(payload, priors)

    lang = openai_client.language_name(payload.language)
    system = (
        "You are an Indian agronomy advisor. Recommend crops for the coming season "
        f"given the farmer's constraints. Reply ONLY as JSON. Write the prose in {lang}."
    )
    prompt = (
        f"Location: {payload.location or payload.state or 'India'}\n"
        f"Soil: {payload.soil_type or 'unknown'}\n"
        f"Season: {payload.season or 'unknown'}\n"
        f"Rainfall: {payload.rainfall_mm or 'unknown'} mm\n"
        f"Land size: {payload.land_size_ha or 'unknown'} ha\n"
        f"Budget: Rs {payload.budget_inr or 'unknown'}\n"
        f"Regionally common crops: {', '.join(priors)}\n\n"
        'Return: {"crops":[{"crop":"...","why":"<=25 words","est_input_cost_per_acre":"Rs ...",'
        '"water_need":"low|medium|high"}],"notes":"2-3 sentences of practical advice"}\n'
        "List 3-5 crops best matched to the constraints, best first."
    )
    data = await run_in_threadpool(openai_client.chat_json, prompt, system=system)
    crops = [c for c in data.get("crops") or [] if isinstance(c, dict) and c.get("crop")]
    if not crops:
        return _rule_based(payload, priors)
    return {"crops": crops[:5], "notes": data.get("notes", ""), "ai": True}
