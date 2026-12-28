"""Orchestrates the locked-plot analysis pipeline.

satellite imagery -> crop-history inference -> per-crop price outlook.
Run as a FastAPI background task (async); blocking work is pushed to the
threadpool so it never stalls the event loop.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime

from fastapi.concurrency import run_in_threadpool
from sqlmodel import Session, select

from ..db import engine
from ..models import Plot, PlotAnalysis, utcnow
from . import agro, crop_history, forecast, open_meteo, prices, satellite
from .geometry import padded_bbox, polygon_stats

log = logging.getLogger(__name__)


def _json_safe(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    return value


def get_or_create_analysis(session: Session, plot_id: int) -> PlotAnalysis:
    analysis = session.exec(
        select(PlotAnalysis).where(PlotAnalysis.plot_id == plot_id)
    ).first()
    if analysis is None:
        analysis = PlotAnalysis(plot_id=plot_id, status="pending")
        session.add(analysis)
        session.commit()
        session.refresh(analysis)
    return analysis


def _monthly_best(series: list[dict]) -> list[dict]:
    """Highest reading per month: cloud only ever lowers NDVI."""
    best: dict[str, dict] = {}
    for point in series:
        month = point["date"][:7]
        if month not in best or point["ndvi"] > best[month]["ndvi"]:
            best[month] = point
    return [best[m] for m in sorted(best)]


async def _field_conditions(session: Session, plot: Plot) -> tuple[list[dict], dict, dict]:
    """(NDVI history, soil, accumulated weather) for the plot."""
    ndvi: list[dict] = []
    soil: dict = {}
    accumulated: dict = {}
    if agro.enabled():
        if not plot.agro_polygon_id:
            pid = await run_in_threadpool(
                agro.ensure_polygon, plot.name, plot.geojson, plot.area_hectares
            )
            if pid:
                plot.agro_polygon_id = pid
                session.add(plot)
                session.commit()
        if plot.agro_polygon_id:
            pid = plot.agro_polygon_id
            ndvi, soil, accumulated = await asyncio.gather(
                run_in_threadpool(agro.ndvi_history, pid),
                run_in_threadpool(agro.soil, pid),
                run_in_threadpool(agro.accumulated, pid),
            )

    # Keyless model data covers soil + rainfall when Agromonitoring has none.
    if not soil or not accumulated:
        fallback = await open_meteo.soil_and_rain(plot.centroid_lat, plot.centroid_lon)
        soil = soil or fallback["soil"]
        accumulated = accumulated or fallback["accumulated"]
    return ndvi, soil, accumulated


async def run_analysis(plot_id: int) -> None:
    with Session(engine) as session:
        plot = session.get(Plot, plot_id)
        if plot is None:
            return
        analysis = get_or_create_analysis(session, plot_id)
        analysis.status = "running"
        analysis.error = ""
        analysis.updated_at = utcnow()
        session.add(analysis)
        session.commit()

        try:
            stats = polygon_stats(plot.geojson)
            bbox = padded_bbox(stats["bbox"])
            geometry = stats["geometry"]

            # Independent sources, fetched side by side to keep the wait short.
            (agro_ndvi, soil_data, accumulated_data), imagery = await asyncio.gather(
                _field_conditions(session, plot),
                run_in_threadpool(satellite.plot_imagery, geometry, bbox, ndvi_bbox=stats["bbox"]),
            )

            # Agromonitoring's history includes cloudy passes and its cloud figure
            # does not identify them, so it only stands in when ours is too thin.
            ndvi_series = imagery["ndvi_series"]
            ndvi_source = "planetary-computer" if ndvi_series else ""
            if len(ndvi_series) < 4 and len(agro_ndvi) >= 4:
                ndvi_series = _monthly_best(agro_ndvi)
                ndvi_source = "agromonitoring"

            crop_info = await run_in_threadpool(
                crop_history.infer_crops,
                state=plot.state,
                district=plot.district,
                area_hectares=plot.area_hectares,
                ndvi_series=ndvi_series,
                thumbnails=imagery["thumbnails"],
            )

            await asyncio.gather(
                *(
                    prices.ensure_history(session, c["crop"], plot.state)
                    for c in crop_info["inferred_crops"]
                ),
                return_exceptions=True,
            )
            outlook: list[dict] = []
            for entry in crop_info["inferred_crops"]:
                crop = entry["crop"]
                history = prices.get_history(session, crop, plot.state, days=150)
                quote = prices.get_quote(session, crop, plot.state)
                if quote is None and crop == "Rice":
                    # Farmers sell paddy; many states report no milled rice price.
                    await prices.ensure_history(session, "Paddy", plot.state)
                    quote = prices.get_quote(session, "Paddy", plot.state)
                    if quote:
                        crop = "Paddy"
                        history = prices.get_history(session, crop, plot.state, days=150)
                outlook.append(
                    {
                        "crop": crop,
                        "confidence": entry.get("confidence"),
                        "quote": _json_safe(quote) if quote else None,
                        "forecast": forecast.forecast_price(history),
                        "history_points": len(history),
                    }
                )

            analysis.thumbnails = _json_safe(imagery["thumbnails"])
            analysis.ndvi_series = _json_safe(ndvi_series)
            analysis.ndvi_source = ndvi_source
            analysis.soil = _json_safe(soil_data)
            analysis.accumulated = _json_safe(accumulated_data)
            analysis.inferred_crops = _json_safe(crop_info["inferred_crops"])
            analysis.price_outlook = _json_safe(outlook)
            analysis.summary_text = crop_info["summary_text"]
            analysis.ai_model = crop_info["ai_model"]
            analysis.error = imagery.get("note", "") if not ndvi_series else ""
            analysis.status = "ready"
        except Exception:  # noqa: BLE001
            session.rollback()
            analysis.status = "error"
            log.exception("analysis failed for plot %s", plot_id)
            analysis.error = "The field report could not be completed. Run it again in a minute."

        analysis.updated_at = utcnow()
        session.add(analysis)
        session.commit()
