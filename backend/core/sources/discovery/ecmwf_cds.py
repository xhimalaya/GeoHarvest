"""Dynamic ECMWF / ERA5 & Forecast Climate Discovery Adapter (Zero Hardcoded Coordinates or Fake URLs)."""

from typing import Dict, Any, List, Optional
from urllib.parse import urlencode
import shapely.geometry

from backend.core.sources.base import DiscoveryAdapter


class EcmwfCdsDiscoveryAdapter(DiscoveryAdapter):
    """Dynamically constructs live queryable gridded ERA5 / NWP climate items for any AOI & date window."""

    def __init__(
        self,
        base_url: str = "https://archive-api.open-meteo.com/v1/era5",
        api_key: Optional[str] = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    async def discover(
        self,
        aoi: Optional[Dict[str, Any]],
        start_date: str,
        end_date: str,
        filters: Dict[str, Any],
    ) -> List[Any]:
        bbox = filters.get("bbox")
        poly_geom: Optional[Dict[str, Any]] = None

        if aoi:
            geom_obj = aoi.get("geometry") if aoi.get("type") == "Feature" else aoi
            shp = shapely.geometry.shape(geom_obj)
            minx, miny, maxx, maxy = shp.bounds
            bbox = [float(minx), float(miny), float(maxx), float(maxy)]
            poly_geom = shapely.geometry.mapping(shp)
        elif bbox and len(bbox) == 4:
            bbox = [float(x) for x in bbox]
            poly_geom = shapely.geometry.mapping(shapely.geometry.box(*bbox))
        else:
            # No hardcoded bbox fallback — return empty if caller supplied no spatial query
            return []

        if not start_date or not end_date:
            return []

        s_iso = start_date[:10]
        e_iso = end_date[:10]
        collection = filters.get("collection") or "ecmwf-era5-reanalysis"
        variables = filters.get("variables") or [
            "temperature_2m",
            "relative_humidity_2m",
            "dew_point_2m",
            "surface_pressure",
            "wind_speed_10m",
            "wind_direction_10m",
            "precipitation",
            "snowfall",
            "snow_depth",
            "shortwave_radiation",
            "soil_moisture_0_to_7cm",
        ]
        center_lon = round((bbox[0] + bbox[2]) / 2.0, 5)
        center_lat = round((bbox[1] + bbox[3]) / 2.0, 5)

        query_qs = urlencode(
            {
                "latitude": center_lat,
                "longitude": center_lon,
                "start_date": s_iso,
                "end_date": e_iso,
                "hourly": ",".join(variables),
                "timezone": "UTC",
            }
        )
        live_json_href = f"{self.base_url}?{query_qs}"
        item_id = f"{collection.upper().replace('-', '_')}_{s_iso.replace('-', '')}_{e_iso.replace('-', '')}"

        return [
            {
                "id": item_id,
                "collection": collection,
                "bbox": bbox,
                "geometry": poly_geom,
                "properties": {
                    "datetime": f"{s_iso}T00:00:00Z",
                    "start_datetime": f"{s_iso}T00:00:00Z",
                    "end_datetime": f"{e_iso}T23:59:59Z",
                    "title": f"Dynamic ERA5 Reanalysis ({s_iso} to {e_iso})",
                    "variables": variables,
                    "source": "ECMWF ERA5",
                },
                "assets": {
                    "era5_timeseries_json": {
                        "href": live_json_href,
                        "title": "ERA5 Hourly Multi-Variable Stream",
                        "type": "application/json",
                    }
                },
            }
        ]

    async def get_metadata(self, item_id: str) -> Dict[str, Any]:
        return {"id": item_id, "provider": "ecmwf-cds", "endpoint": self.base_url}
