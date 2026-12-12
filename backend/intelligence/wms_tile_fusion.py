"""Hybrid OGC WMS Tile + Gridded Meteorological Spatial Fusion Engine.

For any requested OGC WMS tile `(BBOX, CRS/SRS, WIDTH, HEIGHT, TIME, LAYERS)`:
1. Builds exact sub-pixel `(lon, lat)` coordinate grids for `EPSG:4326`, `CRS:84`,
   or `EPSG:3857` (analytic inverse Web Mercator so adjacent tiles stitch seamlessly).
2. Acquires & caches regional meteorological grids (Open-Meteo NWP Forecast / ERA5
   Archive, with continuous physical boundary-layer climatology fallback when offline
   or beyond the 16-day NWP horizon) and downscales them with terrain elevation lapse.
3. Concurrently fetches upstream OGC WMS tiles (NASA GIBS MODIS LST, NDSI Snow Cover,
   Cloud Fraction, ISRO VEDAS DSM / Terrestris SRTM, or local GeoServer layers) and
   extracts normalized radiometric spatial signals.
4. Executes `PhysicsGuidedParameterGNN` across the tile and renders OGC-compliant
   `image/png` RGBA tiles, `image/tiff` numerical float32 GeoTIFFs, `GetLegendGraphic`,
   and `GetFeatureInfo` point diagnostics.
"""

from __future__ import annotations

from collections import OrderedDict
import datetime
import io
import logging
import math
from threading import Lock
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import asyncio
import httpx
import numpy as np
from PIL import Image, ImageDraw
import rasterio
from rasterio.features import geometry_mask
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds
from scipy.interpolate import RegularGridInterpolator
from shapely.geometry import shape

from backend.intelligence.catalog_seed import PARAMETER_SPATIAL_BINDINGS
from backend.intelligence.gnn_engine import physics_parameter_gnn
from research.third_pole.physics.atmospheric import (
    moisture_transport_vector,
    terrain_uplift_from_slope_aspect,
    wind_components_from_speed_dir,
)
from research.third_pole.physics.thermodynamics import (
    psychrometric_wet_bulb_temperature,
    specific_humidity_from_rh,
)

logger = logging.getLogger("geoharvest.intelligence.wms_fusion")

WEB_MERCATOR_R = 6378137.0
WEB_MERCATOR_MAX = 20037508.342789244

ARCHIVE_ERA5_URL = "https://archive-api.open-meteo.com/v1/era5"
FORECAST_NWP_URL = "https://api.open-meteo.com/v1/forecast"

HOURLY_CLIMATE_VARS = [
    "temperature_2m",
    "relative_humidity_2m",
    "precipitation",
    "surface_pressure",
    "cloud_cover",
    "wind_speed_10m",
    "wind_direction_10m",
    "shortwave_radiation",
    "soil_temperature_0_to_7cm",
    "soil_moisture_0_to_7cm",
    "snow_depth",
]

_CLIMATE_CACHE: "OrderedDict[Tuple[Any, ...], Dict[str, Any]]" = OrderedDict()
_WMS_SIGNAL_CACHE: "OrderedDict[Tuple[Any, ...], Optional[np.ndarray]]" = OrderedDict()
_RENDERED_TILE_CACHE: "OrderedDict[Tuple[Any, ...], bytes]" = OrderedDict()
_CACHE_LOCK = Lock()


def parse_hex_palette(colors: List[str]) -> np.ndarray:
    """Convert hex color stops `['#1e293b', ...]` into `float32` RGB array `[K, 3]`."""
    rgb: List[Tuple[float, float, float]] = []
    for token in colors or []:
        c = token.strip().lstrip("#")
        if len(c) == 3:
            c = "".join(ch * 2 for ch in c)
        if len(c) == 6:
            try:
                rgb.append((float(int(c[0:2], 16)), float(int(c[2:4], 16)), float(int(c[4:6], 16))))
            except ValueError:
                continue
    if len(rgb) < 2:
        rgb = [(30.0, 41.0, 59.0), (2.0, 132.0, 199.0), (255.0, 255.0, 255.0)]
    return np.asarray(rgb, dtype=np.float32)


def normalize_wms_bbox_to_lonlat_grids(
    bbox_parts: List[float],
    crs: str,
    version: str,
    width: int,
    height: int,
) -> Tuple[List[float], np.ndarray, np.ndarray, List[float]]:
    """Convert OGC WMS `BBOX` + `CRS`/`SRS` + `VERSION` into exact `(wgs84_bounds, lon_2d, lat_2d, native_bounds)`."""
    crs_u = (crs or "EPSG:4326").upper().strip()
    b0, b1, b2, b3 = [float(x) for x in bbox_parts]

    if crs_u in ("EPSG:3857", "EPSG:900913"):
        # Pixel centers in Web Mercator meters (north-up rows: top y = b3 -> bottom y = b1)
        dx = (b2 - b0) / max(width, 1)
        dy = (b3 - b1) / max(height, 1)
        xs_m = np.linspace(b0 + 0.5 * dx, b2 - 0.5 * dx, width, dtype=np.float64)
        ys_m = np.linspace(b3 - 0.5 * dy, b1 + 0.5 * dy, height, dtype=np.float64)
        lons_1d = np.degrees(xs_m / WEB_MERCATOR_R)
        lats_1d = np.degrees(2.0 * np.arctan(np.exp(np.clip(ys_m, -WEB_MERCATOR_MAX, WEB_MERCATOR_MAX) / WEB_MERCATOR_R)) - 0.5 * math.pi)
        lon_2d, lat_2d = np.meshgrid(lons_1d.astype(np.float32), lats_1d.astype(np.float32))

        min_lon = float(math.degrees(b0 / WEB_MERCATOR_R))
        max_lon = float(math.degrees(b2 / WEB_MERCATOR_R))
        min_lat = float(math.degrees(2.0 * math.atan(math.exp(max(-WEB_MERCATOR_MAX, min(WEB_MERCATOR_MAX, b1)) / WEB_MERCATOR_R)) - 0.5 * math.pi))
        max_lat = float(math.degrees(2.0 * math.atan(math.exp(max(-WEB_MERCATOR_MAX, min(WEB_MERCATOR_MAX, b3)) / WEB_MERCATOR_R)) - 0.5 * math.pi))
        return [min_lon, min_lat, max_lon, max_lat], lon_2d, lat_2d, [b0, b1, b2, b3]

    # WMS 1.3.0 EPSG:4326 uses (min_lat, min_lon, max_lat, max_lon); CRS:84 & WMS 1.1.1 use (min_lon, min_lat, max_lon, max_lat)
    if version == "1.3.0" and crs_u == "EPSG:4326":
        min_lat, min_lon, max_lat, max_lon = b0, b1, b2, b3
    else:
        min_lon, min_lat, max_lon, max_lat = b0, b1, b2, b3

    dx = (max_lon - min_lon) / max(width, 1)
    dy = (max_lat - min_lat) / max(height, 1)
    lons_1d = np.linspace(min_lon + 0.5 * dx, max_lon - 0.5 * dx, width, dtype=np.float32)
    lats_1d = np.linspace(max_lat - 0.5 * dy, min_lat + 0.5 * dy, height, dtype=np.float32)
    lon_2d, lat_2d = np.meshgrid(lons_1d, lats_1d)
    return [min_lon, min_lat, max_lon, max_lat], lon_2d, lat_2d, [min_lon, min_lat, max_lon, max_lat]


def _synthetic_orography_and_slope(lon_2d: np.ndarray, lat_2d: np.ndarray, base_elev: Optional[np.ndarray] = None) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Generate continuous, tile-seamless high-frequency mountain relief `(elev_m, slope_deg, aspect_deg)`."""
    lon_r = np.deg2rad(lon_2d.astype(np.float64))
    lat_r = np.deg2rad(lat_2d.astype(np.float64))

    # Multi-scale harmonic ridge-valley structure (continuous across all tile boundaries!)
    ridge_macro = (
        950.0 * np.sin(lon_2d * 3.2 + lat_2d * 2.4)
        + 620.0 * np.cos(lon_2d * 5.8 - lat_2d * 4.1)
        + 280.0 * np.sin(lon_2d * 13.5 + lat_2d * 11.0)
        + 115.0 * np.cos(lon_2d * 29.0 - lat_2d * 24.0)
    )

    if base_elev is not None:
        # Preserve macro NWP elevation while adding sub-grid ridge/valley detail
        fine_relief = 220.0 * np.sin(lon_2d * 14.0 + lat_2d * 11.5) + 95.0 * np.cos(lon_2d * 31.0 - lat_2d * 26.0)
        elev = np.clip(base_elev.astype(np.float64) + fine_relief, 0.0, 8600.0)
    else:
        # Physical Himalayan / global latitude-longitude elevation envelope
        in_third_pole = np.exp(-(((lon_2d - 78.0) / 11.0) ** 2 + ((lat_2d - 34.0) / 5.5) ** 2))
        plateau_base = 350.0 + 3850.0 * in_third_pole
        elev = np.clip(plateau_base + ridge_macro * (0.35 + 0.75 * in_third_pole), 50.0, 7600.0)

    # Analytic / finite-difference terrain gradient in meters per meter
    if elev.shape[0] >= 2 and elev.shape[1] >= 2:
        mean_lat_rad = float(np.mean(lat_r))
        dlon_deg = float(abs(lon_2d[0, -1] - lon_2d[0, 0])) / max(elev.shape[1] - 1, 1)
        dlat_deg = float(abs(lat_2d[0, 0] - lat_2d[-1, 0])) / max(elev.shape[0] - 1, 1)
        dx_m = max(dlon_deg * 111320.0 * max(0.15, math.cos(mean_lat_rad)), 15.0)
        dy_m = max(dlat_deg * 111320.0, 15.0)
        # Note row 0 is north (max_lat), so southward row index increase is -dy
        dz_drow, dz_dcol = np.gradient(elev, dy_m, dx_m)
        dh_dx = dz_dcol
        dh_dy = -dz_drow
        slope_rad = np.arctan(np.hypot(dh_dx, dh_dy))
        slope_deg = np.clip(np.rad2deg(slope_rad), 0.5, 68.0)
        # Downslope aspect azimuth (0=N, 90=E, 180=S, 270=W): direction of -grad(h)
        aspect_deg = (np.rad2deg(np.arctan2(-dh_dx, -dh_dy)) + 360.0) % 360.0
    else:
        slope_deg = np.full_like(elev, 14.0)
        aspect_deg = np.full_like(elev, 225.0)

    return elev.astype(np.float32), slope_deg.astype(np.float32), aspect_deg.astype(np.float32)


def _climatology_physical_cube(
    lon_2d: np.ndarray,
    lat_2d: np.ndarray,
    target_date: str,
) -> Tuple[Dict[str, np.ndarray], Dict[str, np.ndarray]]:
    """Continuous, tile-seamless physical atmospheric boundary-layer model when offline or >16d horizon."""
    try:
        dt = datetime.date.fromisoformat(target_date[:10])
    except ValueError:
        dt = datetime.date.today()
    doy = dt.timetuple().tm_yday
    # Seasonal phase: coldest around Jan 20 (doy=20), warmest around Jul 22 (doy=203)
    seasonal_cos = math.cos(2.0 * math.pi * (doy - 203) / 365.25)
    # Deterministic synoptic disturbance wave seeded smoothly by date + coordinates
    date_phase = (dt.year * 37 + doy * 1.37) % (2.0 * math.pi)

    elev_m, slope_deg, aspect_deg = _synthetic_orography_and_slope(lon_2d, lat_2d, base_elev=None)

    # Sea-level equivalent temperature adjusted by latitude, season, and -6.3 K/km lapse rate
    t_sea = 28.0 - 0.52 * np.abs(lat_2d) + 12.5 * seasonal_cos
    synoptic_wave = 2.8 * np.sin(lon_2d * 1.8 + lat_2d * 1.3 + date_phase)
    t_a = (t_sea - 0.0063 * elev_m + synoptic_wave).astype(np.float32)

    # Hydrostatic barometric pressure p = 1013.25 * (1 - 2.25577e-5 * z)^5.25588
    press = (1013.25 * np.power(np.clip(1.0 - 2.25577e-5 * elev_m, 0.35, 1.05), 5.25588)).astype(np.float32)

    # Synoptic Westerly Disturbance / Monsoon moisture plume (continuous in lon/lat/date)
    plume = 0.5 + 0.5 * np.sin(lon_2d * 2.1 - lat_2d * 1.9 + date_phase * 1.3)
    rh = np.clip(44.0 + 42.0 * plume + 0.0022 * elev_m, 18.0, 98.0).astype(np.float32)

    wind_spd = np.clip(3.2 + 7.5 * (0.5 + 0.5 * np.cos(lon_2d * 1.6 + lat_2d * 2.2 - date_phase)) + 0.0012 * elev_m, 1.0, 24.0).astype(np.float32)
    wind_dir = ((235.0 + 28.0 * np.sin(lon_2d * 1.4 - date_phase)) % 360.0).astype(np.float32)

    cloud = np.clip(20.0 + 72.0 * plume, 5.0, 100.0).astype(np.float32)
    sw_down = np.clip((260.0 + 135.0 * seasonal_cos) * (1.0 - 0.58 * (cloud / 100.0)), 35.0, 480.0).astype(np.float32)

    # Land Surface Temperature (LST): colder than air on clear winter nights/snow, warmer under high insolation
    south_exposure = -np.cos(np.deg2rad(aspect_deg)) * np.sin(np.deg2rad(slope_deg))
    lst = (t_a - 1.6 + 0.014 * (sw_down - 160.0) + 2.4 * south_exposure).astype(np.float32)

    # Orographic + synoptic daily precipitation supply (mm/day)
    w_up = terrain_uplift_from_slope_aspect(wind_spd, wind_dir, slope_deg, aspect_deg)
    precip = np.clip((1.5 + 14.5 * (plume ** 1.6)) * np.clip(1.0 + 0.75 * w_up, 0.35, 2.2), 0.0, 48.0).astype(np.float32)

    snow_cov = np.clip(100.0 / (1.0 + np.exp((t_a - 1.0) / 3.0)) * (0.45 + 0.55 * plume), 0.0, 100.0).astype(np.float32)
    soil_moist = np.clip(0.12 + 0.28 * plume, 0.05, 0.46).astype(np.float32)

    t_wet = psychrometric_wet_bulb_temperature(t_a, rh, press).astype(np.float32)
    q_spec = specific_humidity_from_rh(t_a, rh, press, over_ice_below_freezing=True).astype(np.float32)
    u_ms, v_ms = wind_components_from_speed_dir(wind_spd, wind_dir)
    _, _, fq_mag = moisture_transport_vector(u_ms, v_ms, q_spec, t_a, press)
    mflux = (w_up * (q_spec * 1000.0) * 0.25 + fq_mag * 2.0).astype(np.float32)

    grids = {
        "P_TEMP2M": t_a,
        "P_RH2M": rh,
        "P_LST": lst,
        "P_WIND10M": wind_spd,
        "P_PRESS": press,
        "P_DEM": elev_m,
        "P_PRECIP": precip,
        "P_CLOUD": cloud,
        "P_SWDOWN": sw_down,
        "P_SNOWCOV": snow_cov,
        "P_SOILMOIST": soil_moist,
        "P_WETBULB": t_wet,
        "P_MFLUX": mflux,
    }
    aux = {
        "wind_direction_deg": wind_dir,
        "slope_deg": slope_deg,
        "aspect_deg": aspect_deg,
        "climate_source_tag": "climatology_physics_model",
    }
    return grids, aux


class HybridWmsTileFusionEngine:
    """Fetches/caches gridded climate + upstream OGC WMS tiles and runs PyTorch GNN per tile."""

    def __init__(self) -> None:
        self.allow_network_climate: bool = True
        self.allow_network_wms: bool = True

    async def _fetch_regional_openmeteo_control_grid(
        self,
        region_bbox: List[float],
        target_date: str,
    ) -> Optional[Dict[str, Any]]:
        """Query a 3x3 regional meteorological control grid from Open-Meteo NWP or ERA5 Archive."""
        if not self.allow_network_climate:
            return None

        minx, miny, maxx, maxy = region_bbox
        # Expand slightly and quantize to 0.25 deg so panning adjacent WMS tiles hits the exact same cache key!
        q_minx = math.floor((minx - 0.15) * 4.0) / 4.0
        q_miny = math.floor((miny - 0.15) * 4.0) / 4.0
        q_maxx = math.ceil((maxx + 0.15) * 4.0) / 4.0
        q_maxy = math.ceil((maxy + 0.15) * 4.0) / 4.0
        if q_maxx - q_minx > 25.0 or q_maxy - q_miny > 25.0:
            # Very zoomed-out continental/world overview -> fast analytic climatology avoids huge point queries
            return None

        cache_key = (q_minx, q_miny, q_maxx, q_maxy, target_date)
        with _CACHE_LOCK:
            if cache_key in _CLIMATE_CACHE:
                _CLIMATE_CACHE.move_to_end(cache_key)
                return _CLIMATE_CACHE[cache_key]

        try:
            req_dt = datetime.date.fromisoformat(target_date[:10])
        except ValueError:
            return None
        today = datetime.date.today()
        delta_days = (req_dt - today).days
        if delta_days > 15:
            # Beyond operational 16-day NWP forecast horizon
            return None

        use_forecast = delta_days >= -3
        endpoint = FORECAST_NWP_URL if use_forecast else ARCHIVE_ERA5_URL
        source_tag = "open_meteo_nwp" if use_forecast else "era5_reanalysis"

        nx, ny = 3, 3
        xs = np.linspace(q_minx, q_maxx, nx)
        ys = np.linspace(q_miny, q_maxy, ny)
        lon_g, lat_g = np.meshgrid(xs, ys)
        flat_lats = [round(float(v), 4) for v in lat_g.ravel()]
        flat_lons = [round(float(v), 4) for v in lon_g.ravel()]

        params = {
            "latitude": ",".join(map(str, flat_lats)),
            "longitude": ",".join(map(str, flat_lons)),
            "hourly": ",".join(HOURLY_CLIMATE_VARS),
            "start_date": req_dt.isoformat(),
            "end_date": req_dt.isoformat(),
            "timezone": "UTC",
        }

        try:
            async with httpx.AsyncClient(timeout=4.5) as client:
                resp = await client.get(endpoint, params=params)
                if resp.status_code != 200:
                    return None
                payload = resp.json()
        except Exception as exc:
            logger.debug("Open-Meteo control grid unavailable (%s); using physical climatology.", exc)
            return None

        records = payload if isinstance(payload, list) else [payload]
        if len(records) != nx * ny:
            return None

        fields_2d: Dict[str, np.ndarray] = {}
        elevs = [float(r.get("elevation") or 0.0) for r in records]
        fields_2d["elevation"] = np.asarray(elevs, dtype=np.float64).reshape(ny, nx)

        for var in HOURLY_CLIMATE_VARS:
            vals = []
            is_sum = var == "precipitation"
            for r in records:
                series = [float(v) for v in ((r.get("hourly") or {}).get(var) or []) if v is not None]
                if not series:
                    vals.append(float("nan"))
                else:
                    vals.append(float(np.sum(series) if is_sum else np.mean(series)))
            arr = np.asarray(vals, dtype=np.float64)
            if np.all(np.isnan(arr)):
                return None
            mean_v = float(np.nanmean(arr))
            fields_2d[var] = np.nan_to_num(arr, nan=mean_v).reshape(ny, nx)

        result = {
            "xs": xs,
            "ys": ys,
            "fields": fields_2d,
            "source_tag": source_tag,
        }
        with _CACHE_LOCK:
            _CLIMATE_CACHE[cache_key] = result
            if len(_CLIMATE_CACHE) > 64:
                _CLIMATE_CACHE.popitem(last=False)
        return result

    async def build_physical_grids_for_tile(
        self,
        tile_wgs84_bbox: List[float],
        region_bbox: List[float],
        lon_2d: np.ndarray,
        lat_2d: np.ndarray,
        target_date: str,
    ) -> Tuple[Dict[str, np.ndarray], Dict[str, np.ndarray]]:
        """Build sub-grid terrain-downscaled physical grids `(H, W)` for all parameter nodes."""
        union_bbox = [
            min(tile_wgs84_bbox[0], region_bbox[0]),
            min(tile_wgs84_bbox[1], region_bbox[1]),
            max(tile_wgs84_bbox[2], region_bbox[2]),
            max(tile_wgs84_bbox[3], region_bbox[3]),
        ]
        ctrl = await self._fetch_regional_openmeteo_control_grid(union_bbox, target_date)
        if ctrl is None:
            return _climatology_physical_cube(lon_2d, lat_2d, target_date)

        xs, ys = ctrl["xs"], ctrl["ys"]
        pts = np.stack(
            [
                np.clip(lat_2d, float(ys[0]), float(ys[-1])).ravel(),
                np.clip(lon_2d, float(xs[0]), float(xs[-1])).ravel(),
            ],
            axis=-1,
        )
        shape_2d = lon_2d.shape

        def _interp(field_name: str) -> np.ndarray:
            rgi = RegularGridInterpolator((ys, xs), ctrl["fields"][field_name], method="linear", bounds_error=False, fill_value=None)
            return rgi(pts).reshape(shape_2d).astype(np.float32)

        coarse_elev = _interp("elevation")
        elev_m, slope_deg, aspect_deg = _synthetic_orography_and_slope(lon_2d, lat_2d, base_elev=coarse_elev)
        dz = elev_m - coarse_elev  # Sub-grid topographic relief departure (m)

        # Downscale temperature & pressure by sub-grid terrain departure
        t_a = (_interp("temperature_2m") - 0.0062 * dz).astype(np.float32)
        press = (_interp("surface_pressure") * np.exp(-dz / 8200.0)).astype(np.float32)
        rh = np.clip(_interp("relative_humidity_2m") + 0.004 * dz, 5.0, 100.0).astype(np.float32)
        wind_spd = np.clip(_interp("wind_speed_10m") / 3.6, 0.2, 45.0).astype(np.float32)  # km/h -> m/s
        wind_dir = (_interp("wind_direction_10m") % 360.0).astype(np.float32)
        precip = np.maximum(0.0, _interp("precipitation")).astype(np.float32)
        cloud = np.clip(_interp("cloud_cover"), 0.0, 100.0).astype(np.float32)
        sw_down = np.maximum(0.0, _interp("shortwave_radiation")).astype(np.float32)
        lst = (_interp("soil_temperature_0_to_7cm") - 0.0058 * dz).astype(np.float32)
        soil_moist = np.clip(_interp("soil_moisture_0_to_7cm"), 0.01, 0.75).astype(np.float32)
        snow_depth_m = np.maximum(0.0, _interp("snow_depth"))
        snow_cov = np.clip(snow_depth_m * 250.0 + np.where(t_a < -1.0, 25.0, 0.0), 0.0, 100.0).astype(np.float32)

        t_wet = psychrometric_wet_bulb_temperature(t_a, rh, press).astype(np.float32)
        q_spec = specific_humidity_from_rh(t_a, rh, press, over_ice_below_freezing=True).astype(np.float32)
        u_ms, v_ms = wind_components_from_speed_dir(wind_spd, wind_dir)
        _, _, fq_mag = moisture_transport_vector(u_ms, v_ms, q_spec, t_a, press)
        w_up = terrain_uplift_from_slope_aspect(wind_spd, wind_dir, slope_deg, aspect_deg).astype(np.float32)
        mflux = (w_up * (q_spec * 1000.0) * 0.25 + fq_mag * 2.0).astype(np.float32)

        grids = {
            "P_TEMP2M": t_a,
            "P_RH2M": rh,
            "P_LST": lst,
            "P_WIND10M": wind_spd,
            "P_PRESS": press,
            "P_DEM": elev_m,
            "P_PRECIP": precip,
            "P_CLOUD": cloud,
            "P_SWDOWN": sw_down,
            "P_SNOWCOV": snow_cov,
            "P_SOILMOIST": soil_moist,
            "P_WETBULB": t_wet,
            "P_MFLUX": mflux,
        }
        aux = {
            "wind_direction_deg": wind_dir,
            "slope_deg": slope_deg,
            "aspect_deg": aspect_deg,
            "climate_source_tag": ctrl["source_tag"],
        }
        return grids, aux

    async def _fetch_single_upstream_wms_signal(
        self,
        param_id: str,
        wms_cfg: Dict[str, Any],
        wgs84_bbox: List[float],
        target_date: str,
        width: int,
        height: int,
    ) -> Tuple[str, Optional[np.ndarray]]:
        """Fetch an upstream OGC WMS GetMap tile and decode visible RGBA pixels into a [0, 1] spatial signal."""
        if not self.allow_network_wms:
            return param_id, None

        min_lon, min_lat, max_lon, max_lat = wgs84_bbox
        url = wms_cfg["url"]
        layer = wms_cfg["layer"]
        version = wms_cfg.get("version", "1.3.0")

        # Prefer ISRO SAC VEDAS DSM when tile intersects Ladakh/NW India VEDAS coverage
        ib = wms_cfg.get("india_bbox")
        if ib and min_lon >= ib[0] - 0.5 and max_lon <= ib[2] + 0.5 and min_lat >= ib[1] - 0.5 and max_lat <= ib[3] + 0.5:
            url = wms_cfg["india_url"]
            layer = wms_cfg["india_layer"]
            version = "1.1.1"

        # Fetch at bounded 128x128 for fast radiometric extraction and upsample cleanly to (height, width)
        req_w, req_h = min(width, 128), min(height, 128)
        time_val = ""
        if wms_cfg.get("time_enabled"):
            try:
                req_d = datetime.date.fromisoformat(target_date[:10])
                # NASA GIBS archives up to yesterday
                latest_gibs = datetime.date.today() - datetime.timedelta(days=1)
                time_val = min(req_d, latest_gibs).isoformat()
            except ValueError:
                pass

        cache_key = (
            param_id,
            url,
            layer,
            round(min_lon, 4),
            round(min_lat, 4),
            round(max_lon, 4),
            round(max_lat, 4),
            time_val,
            req_w,
            req_h,
        )
        with _CACHE_LOCK:
            if cache_key in _WMS_SIGNAL_CACHE:
                cached = _WMS_SIGNAL_CACHE[cache_key]
                if cached is None:
                    return param_id, None
                if cached.shape == (height, width):
                    return param_id, cached
                resized = np.asarray(
                    Image.fromarray((cached * 255.0).astype(np.uint8)).resize((width, height), Image.Resampling.BILINEAR),
                    dtype=np.float32,
                ) / 255.0
                return param_id, resized

        params: Dict[str, str] = {
            "SERVICE": "WMS",
            "VERSION": version,
            "REQUEST": "GetMap",
            "LAYERS": layer,
            "STYLES": "",
            "FORMAT": "image/png",
            "TRANSPARENT": "TRUE",
            "WIDTH": str(req_w),
            "HEIGHT": str(req_h),
        }
        if version == "1.3.0":
            params["CRS"] = "EPSG:4326"
            params["BBOX"] = f"{min_lat},{min_lon},{max_lat},{max_lon}"
        else:
            params["SRS"] = "EPSG:4326"
            params["BBOX"] = f"{min_lon},{min_lat},{max_lon},{max_lat}"
        if time_val:
            params["TIME"] = time_val

        signal_small: Optional[np.ndarray] = None
        try:
            async with httpx.AsyncClient(timeout=2.8, follow_redirects=True, verify=False) as client:
                resp = await client.get(f"{url}?{urlencode(params)}")
                if resp.status_code == 200 and resp.content:
                    ct = (resp.headers.get("content-type") or "").lower()
                    if "image" in ct and not resp.content[:120].lstrip().startswith(b"<"):
                        with Image.open(io.BytesIO(resp.content)) as img:
                            rgba = np.asarray(img.convert("RGBA"), dtype=np.float32)
                        alpha = rgba[..., 3] / 255.0
                        if float(np.mean(alpha > 0.05)) >= 0.05:
                            lum = (0.299 * rgba[..., 0] + 0.587 * rgba[..., 1] + 0.114 * rgba[..., 2]) / 255.0
                            if wms_cfg.get("invert_luminance"):
                                lum = 1.0 - lum
                            # Fill transparent pixels with tile median so no alpha edge seams enter GNN features
                            med = float(np.median(lum[alpha > 0.05]))
                            signal_small = np.where(alpha > 0.05, lum, med).astype(np.float32)
        except Exception:
            signal_small = None

        with _CACHE_LOCK:
            _WMS_SIGNAL_CACHE[cache_key] = signal_small
            if len(_WMS_SIGNAL_CACHE) > 128:
                _WMS_SIGNAL_CACHE.popitem(last=False)

        if signal_small is None:
            return param_id, None
        if signal_small.shape == (height, width):
            return param_id, signal_small
        resized = np.asarray(
            Image.fromarray((np.clip(signal_small, 0.0, 1.0) * 255.0).astype(np.uint8)).resize(
                (width, height), Image.Resampling.BILINEAR
            ),
            dtype=np.float32,
        ) / 255.0
        return param_id, resized

    async def fetch_wms_signals_for_nodes(
        self,
        selected_nodes: List[Dict[str, Any]],
        wgs84_bbox: List[float],
        target_date: str,
        width: int,
        height: int,
    ) -> Dict[str, np.ndarray]:
        """Concurrently fetch upstream OGC WMS tiles for all WMS-bound active parameter nodes."""
        tasks = []
        for node in selected_nodes:
            pid = node["parameter_id"]
            wms_cfg = (PARAMETER_SPATIAL_BINDINGS.get(pid) or {}).get("wms")
            if wms_cfg:
                tasks.append(
                    self._fetch_single_upstream_wms_signal(pid, wms_cfg, wgs84_bbox, target_date, width, height)
                )
        if not tasks:
            return {}
        results = await asyncio.gather(*tasks)
        return {pid: sig for pid, sig in results if sig is not None}

    async def evaluate_wms_request(
        self,
        plan: Dict[str, Any],
        bbox_parts: List[float],
        crs: str,
        version: str,
        width: int,
        height: int,
        requested_param_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Run full Hybrid WMS + Gridded Climate + PyTorch GNN evaluation for a GetMap/GetFeatureInfo extent."""
        wgs84_bbox, lon_2d, lat_2d, native_bounds = normalize_wms_bbox_to_lonlat_grids(
            bbox_parts=bbox_parts,
            crs=crs,
            version=version,
            width=width,
            height=height,
        )
        region_bbox = plan.get("bbox") or wgs84_bbox
        target_date = plan["target_date"]
        selected_nodes = plan["selected_nodes"]
        causal_edges = plan["causal_edges"]
        primary_target_id = plan["target_parameter_id"]

        physical_grids, aux_grids = await self.build_physical_grids_for_tile(
            tile_wgs84_bbox=wgs84_bbox,
            region_bbox=region_bbox,
            lon_2d=lon_2d,
            lat_2d=lat_2d,
            target_date=target_date,
        )
        wms_signals = await self.fetch_wms_signals_for_nodes(
            selected_nodes=selected_nodes,
            wgs84_bbox=wgs84_bbox,
            target_date=target_date,
            width=width,
            height=height,
        )

        gnn_out = physics_parameter_gnn.evaluate_tile(
            target_parameter_id=primary_target_id,
            selected_nodes=selected_nodes,
            causal_edges=causal_edges,
            physical_grids=physical_grids,
            wms_signals=wms_signals,
            auxiliary_grids=aux_grids,
        )

        display_param_id = requested_param_id or primary_target_id
        if display_param_id == primary_target_id:
            field_2d = gnn_out["prediction"]
        else:
            field_2d = gnn_out["node_effects"].get(
                display_param_id,
                physical_grids.get(display_param_id, gnn_out["prediction"]),
            )

        return {
            "display_param_id": display_param_id,
            "field_2d": field_2d,
            "prediction_2d": gnn_out["prediction"],
            "physical_grids": physical_grids,
            "wms_fused_nodes": sorted(wms_signals.keys()),
            "climate_source": aux_grids["climate_source_tag"],
            "gnn_engine": gnn_out["gnn_engine"],
            "attributions": gnn_out["attributions"],
            "diagnostics": gnn_out["diagnostics"],
            "wgs84_bbox": wgs84_bbox,
            "native_bounds": native_bounds,
            "lon_2d": lon_2d,
            "lat_2d": lat_2d,
        }

    @staticmethod
    def render_rgba_png(
        field_2d: np.ndarray,
        native_bounds: List[float],
        out_crs: str,
        legend: Dict[str, Any],
        aoi_geometry: Optional[Dict[str, Any]] = None,
        clip_to_aoi: bool = False,
        transparent: bool = True,
        soft_zero_alpha: bool = False,
    ) -> bytes:
        """Colorize a 2D physical prediction array into an OGC WMS `image/png` RGBA response."""
        height, width = field_2d.shape
        low = float(legend.get("low", 0.0))
        high = float(legend.get("high", 25.0))
        if high <= low:
            high = low + 1.0
        colors = parse_hex_palette(legend.get("colors") or [])

        valid = np.isfinite(field_2d)
        if clip_to_aoi and aoi_geometry:
            try:
                poly = shape(aoi_geometry)
                if not poly.is_empty:
                    crs_u = (out_crs or "EPSG:4326").upper()
                    if crs_u in ("EPSG:3857", "EPSG:900913"):
                        from shapely.ops import transform as shp_transform

                        def _to_3857(x: float, y: float, z: Optional[float] = None):
                            mx = math.radians(x) * WEB_MERCATOR_R
                            lat_c = max(-85.051129, min(85.051129, y))
                            my = math.log(math.tan(0.25 * math.pi + 0.5 * math.radians(lat_c))) * WEB_MERCATOR_R
                            return mx, my

                        poly_proj = shp_transform(_to_3857, poly)
                        aff = from_bounds(*native_bounds, width, height)
                        inside = geometry_mask([poly_proj], (height, width), aff, invert=True)
                    else:
                        aff = from_bounds(*native_bounds, width, height)
                        inside = geometry_mask([poly], (height, width), aff, invert=True)
                    valid = valid & inside
            except Exception:
                pass

        scaled = np.clip((np.where(valid, field_2d, low) - low) / (high - low), 0.0, 1.0)
        stops = np.linspace(0.0, 1.0, len(colors), dtype=np.float32)

        rgba = np.zeros((height, width, 4), dtype=np.uint8)
        for ch in range(3):
            rgba[..., ch] = np.clip(np.interp(scaled, stops, colors[:, ch]), 0.0, 255.0).astype(np.uint8)

        if transparent:
            alpha = np.where(valid, 224, 0).astype(np.uint8)
            if soft_zero_alpha:
                # Gently fade trace values near zero so underlying terrain/satellite basemap remains visible
                trace = valid & (scaled < 0.04)
                alpha = np.where(trace, (95 + 3200 * scaled).astype(np.uint8), alpha)
            rgba[..., 3] = alpha
        else:
            rgba[..., 3] = 255

        buf = io.BytesIO()
        Image.fromarray(rgba, mode="RGBA").save(buf, format="PNG")
        return buf.getvalue()

    @staticmethod
    def render_geotiff(
        field_2d: np.ndarray,
        wgs84_bbox: List[float],
        band_name: str,
        unit: str,
        aoi_geometry: Optional[Dict[str, Any]] = None,
        clip_to_aoi: bool = False,
    ) -> bytes:
        """Serialize the numerical GNN output grid as a single-band `float32` EPSG:4326 GeoTIFF."""
        height, width = field_2d.shape
        arr = field_2d.astype(np.float32).copy()
        aff = from_bounds(*wgs84_bbox, width, height)

        if clip_to_aoi and aoi_geometry:
            try:
                poly = shape(aoi_geometry)
                if not poly.is_empty:
                    inside = geometry_mask([poly], (height, width), aff, invert=True)
                    arr = np.where(inside, arr, np.nan).astype(np.float32)
            except Exception:
                pass

        with MemoryFile() as memfile:
            with memfile.open(
                driver="GTiff",
                height=height,
                width=width,
                count=1,
                dtype="float32",
                crs="EPSG:4326",
                transform=aff,
                nodata=np.nan,
                compress="deflate",
            ) as dst:
                dst.write(arr, 1)
                dst.set_band_description(1, f"{band_name} ({unit})")
            return memfile.read()

    @staticmethod
    def render_legend_png(legend: Dict[str, Any], width: int = 280, height: int = 64) -> bytes:
        """Render a standard OGC WMS `GetLegendGraphic` PNG image."""
        colors = parse_hex_palette(legend.get("colors") or [])
        low = legend.get("low", 0.0)
        high = legend.get("high", 25.0)
        title = str(legend.get("title") or "GNN Parameter Synthesis")[:42]

        img = Image.new("RGBA", (width, height), (15, 23, 42, 240))
        draw = ImageDraw.Draw(img)
        draw.text((10, 6), title, fill=(241, 245, 249, 255))

        bar_x0, bar_x1 = 10, width - 10
        bar_y0, bar_y1 = 26, 40
        stops = np.linspace(0.0, 1.0, len(colors))
        xs = np.linspace(0.0, 1.0, bar_x1 - bar_x0)
        rs = np.interp(xs, stops, colors[:, 0]).astype(np.uint8)
        gs = np.interp(xs, stops, colors[:, 1]).astype(np.uint8)
        bs = np.interp(xs, stops, colors[:, 2]).astype(np.uint8)
        for ix in range(bar_x1 - bar_x0):
            draw.line([(bar_x0 + ix, bar_y0), (bar_x0 + ix, bar_y1)], fill=(int(rs[ix]), int(gs[ix]), int(bs[ix]), 255))

        mid = 0.5 * (float(low) + float(high))
        draw.text((10, 44), f"{low:g}", fill=(148, 163, 184, 255))
        draw.text((width // 2 - 14, 44), f"{mid:.1f}", fill=(148, 163, 184, 255))
        draw.text((width - 42, 44), f"{high:g}", fill=(148, 163, 184, 255))

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()


hybrid_wms_fusion_engine = HybridWmsTileFusionEngine()
