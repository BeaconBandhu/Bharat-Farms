"""Historical Sentinel-2 imagery for a plot, via Microsoft Planetary Computer.

Free, no signup. STAC search is well-documented and stable; the raster/
tiler endpoints are best-effort (any failure just yields fewer data points,
never an exception that breaks plot analysis).
"""
from __future__ import annotations

import io
from datetime import date, datetime, timedelta, timezone

import httpx
import numpy as np
from shapely import contains_xy
from shapely.geometry import shape

STAC_API = "https://planetarycomputer.microsoft.com/api/stac/v1"
DATA_API = "https://planetarycomputer.microsoft.com/api/data/v1"
COLLECTION = "sentinel-2-l2a"

_HTTP_TIMEOUT = 20


def _search_items(bbox: list[float], geometry: dict, years: int, max_items: int) -> list[dict]:
    """STAC search, the least cloudy scene of each month."""
    try:
        from pystac_client import Client
    except ImportError:  # pragma: no cover
        return []

    end = datetime.now(timezone.utc)
    start = end - timedelta(days=365 * years)
    try:
        client = Client.open(STAC_API)
        search = client.search(
            collections=[COLLECTION],
            bbox=bbox,
            datetime=f"{start.date()}/{end.date()}",
            query={"eo:cloud_cover": {"lt": 25}},
            sortby=[{"field": "properties.datetime", "direction": "asc"}],
            max_items=600,
        )
        items = [it.to_dict() for it in search.items()]
    except Exception:  # noqa: BLE001
        return []

    buckets: dict[str, dict] = {}
    for it in items:
        props = it.get("properties", {})
        dt = props.get("datetime", "")[:10]
        if not dt:
            continue
        d = date.fromisoformat(dt)
        key = f"{d.year}-{d.month:02d}"
        cloud = props.get("eo:cloud_cover", 100)
        if key not in buckets or cloud < buckets[key]["properties"].get("eo:cloud_cover", 100):
            buckets[key] = it

    chosen = sorted(buckets.values(), key=lambda it: it["properties"]["datetime"])
    if len(chosen) > max_items:
        step = len(chosen) / max_items
        chosen = [chosen[int(i * step)] for i in range(max_items)]
    return chosen


def _bbox_str(bbox: list[float]) -> str:
    return ",".join(f"{c:.6f}" for c in bbox)


def _thumb_url(item: dict, bbox: list[float]) -> str:
    """True-colour PNG clipped to the plot bbox (Planetary Computer tiler)."""
    item_id = item.get("id", "")
    return (
        f"{DATA_API}/item/bbox/{_bbox_str(bbox)}.png"
        f"?collection={COLLECTION}&item={item_id}"
        f"&assets=visual&asset_bidx=visual|1,2,3&nodata=0&max_size=480"
    )


def _reflectance_offset(item: dict) -> float:
    """Sentinel-2 scenes from processing baseline 04.00 (Jan 2022) onwards store
    reflectance with +1000 added. Left in, it roughly halves every NDVI value."""
    try:
        baseline = float(item.get("properties", {}).get("s2:processing_baseline") or 0)
    except (TypeError, ValueError):
        baseline = 0.0
    return 1000.0 if baseline >= 4.0 else 0.0


def _inside_plot(geometry: dict, bbox: list[float], shape_hw: tuple[int, int]) -> np.ndarray:
    """Mask of pixels whose centre lies inside the plot (all pixels if none do)."""
    h, w = shape_hw
    minx, miny, maxx, maxy = bbox
    xs = minx + (np.arange(w) + 0.5) * (maxx - minx) / w
    ys = maxy - (np.arange(h) + 0.5) * (maxy - miny) / h
    gx, gy = np.meshgrid(xs, ys)
    mask = contains_xy(shape(geometry), gx, gy)
    return mask if mask.any() else np.ones((h, w), dtype=bool)


def _mean_ndvi(
    item: dict, bbox: list[float], geometry: dict, client: httpx.Client | None = None
) -> float | None:
    """Fetch a tiny B04/B08 array as .npy and return mean NDVI inside the plot."""
    item_id = item.get("id", "")
    url = (
        f"{DATA_API}/item/bbox/{_bbox_str(bbox)}.npy"
        f"?collection={COLLECTION}&item={item_id}"
        f"&assets=B04&assets=B08&max_size=64"
    )
    try:
        resp = (client or httpx).get(url, timeout=_HTTP_TIMEOUT)
        resp.raise_for_status()
        arr = np.load(io.BytesIO(resp.content), allow_pickle=False)
    except Exception:  # noqa: BLE001
        return None

    # titiler .npy -> (bands[, mask], h, w); first two bands are B04, B08.
    if arr.ndim != 3 or arr.shape[0] < 2:
        return None
    offset = _reflectance_offset(item)
    red = np.clip(arr[0].astype("float32") - offset, 0, None)
    nir = np.clip(arr[1].astype("float32") - offset, 0, None)
    outside = ~_inside_plot(geometry, bbox, red.shape)
    red[outside] = np.nan
    nir[outside] = np.nan
    if arr.shape[0] >= 3:  # last band is an alpha/mask
        mask = arr[-1].astype(bool)
        red[~mask] = np.nan
        nir[~mask] = np.nan

    denom = nir + red
    denom[denom == 0] = np.nan
    ndvi = (nir - red) / denom
    ndvi = ndvi[np.isfinite(ndvi)]
    if ndvi.size == 0:
        return None
    return round(float(np.mean(ndvi)), 3)


def _drop_cloud_dips(series: list[dict]) -> list[dict]:
    """Remove single readings far below both neighbours: no crop vanishes and
    fully regrows within two months, so these are clouds or their shadows."""
    return [
        p
        for i, p in enumerate(series)
        if not (
            0 < i < len(series) - 1
            and min(series[i - 1]["ndvi"], series[i + 1]["ndvi"]) - p["ndvi"] > 0.3
        )
    ]


def plot_imagery(
    geometry: dict,
    bbox: list[float],
    *,
    ndvi_bbox: list[float] | None = None,
    years: int = 2,
    max_items: int = 24,
    max_thumbs: int = 12,
) -> dict:
    """Return {thumbnails: [{date,url}], ndvi_series: [{date,ndvi}], note}.

    NDVI tiles are fetched concurrently so this stays well under a serverless
    function timeout.
    """
    from concurrent.futures import ThreadPoolExecutor

    items = _search_items(bbox, geometry, years, max_items)
    if not items:
        return {
            "thumbnails": [],
            "ndvi_series": [],
            "note": "No cloud-free Sentinel-2 scenes found for this plot.",
        }

    thumbnails = [
        {"date": it["properties"]["datetime"][:10], "url": _thumb_url(it, bbox)}
        for it in items[-max_thumbs:]
    ]

    with httpx.Client() as client, ThreadPoolExecutor(max_workers=24) as pool:
        ndvis = list(
            pool.map(lambda it: _mean_ndvi(it, ndvi_bbox or bbox, geometry, client), items)
        )
    ndvi_series = _drop_cloud_dips([
        {"date": it["properties"]["datetime"][:10], "ndvi": n}
        for it, n in zip(items, ndvis)
        if n is not None
    ])

    note = "" if ndvi_series else "Imagery found, but NDVI values could not be computed."
    return {"thumbnails": thumbnails, "ndvi_series": ndvi_series, "note": note}
