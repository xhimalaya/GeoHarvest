import io
import sys
import os
import copy
import time
import json
import logging
import threading
import traceback
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

from backend.app.dependencies.config import settings
from backend.core.earthengine.auth import ee_auth_manager

logger = logging.getLogger("geoharvest.earthengine.emulator")

try:
    import ee
    EE_AVAILABLE = True
except ImportError:
    EE_AVAILABLE = False
    ee = None


NO_AOI_ERROR_MSG = (
    "No AOI drawn or uploaded. Draw a Polygon/Box on the Map or click "
    "'Load AOI Geometry' to upload an AOI first."
)


def _extract_aoi_components(aoi_geojson: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Normalizes any drawn or uploaded GeoJSON (FeatureCollection, Feature, or raw Geometry)
    into pure JSON geometry, coordinates, bounding box, centroid, and Shapely geometry.
    """
    empty = {
        "raw_geojson": None,
        "geometry_dict": None,
        "shape": None,
        "coords": None,
        "bbox": None,
        "centroid": None,
    }
    if not aoi_geojson or not isinstance(aoi_geojson, dict):
        return empty

    try:
        import shapely.geometry
        import shapely.ops

        gtype = aoi_geojson.get("type", "")
        shp = None
        geom_dict: Optional[Dict[str, Any]] = None

        if gtype == "FeatureCollection":
            features = aoi_geojson.get("features", [])
            geoms = [
                f.get("geometry")
                for f in features
                if isinstance(f, dict) and isinstance(f.get("geometry"), dict)
            ]
            if not geoms:
                return empty
            if len(geoms) == 1:
                shp = shapely.geometry.shape(geoms[0])
                geom_dict = json.loads(json.dumps(geoms[0]))
            else:
                shapes = [shapely.geometry.shape(g) for g in geoms]
                shp = shapely.ops.unary_union(shapes)
                geom_dict = json.loads(json.dumps(shapely.geometry.mapping(shp)))
        elif gtype == "Feature":
            feat_geom = aoi_geojson.get("geometry")
            if not isinstance(feat_geom, dict):
                return empty
            shp = shapely.geometry.shape(feat_geom)
            geom_dict = json.loads(json.dumps(feat_geom))
        elif "coordinates" in aoi_geojson and gtype:
            shp = shapely.geometry.shape(aoi_geojson)
            geom_dict = json.loads(json.dumps({
                "type": gtype,
                "coordinates": aoi_geojson["coordinates"],
            }))
        else:
            return empty

        if shp is None or shp.is_empty or geom_dict is None:
            return empty

        minx, miny, maxx, maxy = shp.bounds
        c = shp.centroid
        return {
            "raw_geojson": copy.deepcopy(aoi_geojson),
            "geometry_dict": geom_dict,
            "shape": shp,
            "coords": geom_dict.get("coordinates"),
            "bbox": [float(minx), float(miny), float(maxx), float(maxy)],
            "centroid": [float(c.x), float(c.y)],
        }
    except Exception as exc:
        logger.warning(f"Failed to normalize AOI GeoJSON components: {exc}")
        geom_fallback = aoi_geojson.get("geometry", aoi_geojson)
        coords_fallback = geom_fallback.get("coordinates") if isinstance(geom_fallback, dict) else None
        return {
            "raw_geojson": copy.deepcopy(aoi_geojson),
            "geometry_dict": copy.deepcopy(geom_fallback) if isinstance(geom_fallback, dict) else None,
            "shape": None,
            "coords": copy.deepcopy(coords_fallback),
            "bbox": None,
            "centroid": None,
        }


class _SimEEValue:
    def __init__(self, val: Any):
        self._val = val

    def getInfo(self):
        return self._val

    def __repr__(self):
        return f"ee.ComputedObject({self._val!r})"


class _SimEEGeometry:
    def __init__(self, geojson: Optional[Dict[str, Any]] = None, *args, **kwargs):
        if isinstance(geojson, dict):
            comp = _extract_aoi_components(geojson)
            self.geojson = comp["geometry_dict"] or copy.deepcopy(geojson)
        else:
            self.geojson = {
                "type": "Polygon",
                "coordinates": [[[77.1, 33.9], [78.1, 33.9], [78.1, 34.6], [77.1, 34.6], [77.1, 33.9]]],
            }

    def type(self):
        return _SimEEValue(self.geojson.get("type", "Polygon"))

    def centroid(self, maxError: float = 10.0):
        comp = _extract_aoi_components(self.geojson)
        pt = comp["centroid"] or [77.6, 34.25]
        return _SimEEGeometry({"type": "Point", "coordinates": pt})

    def coordinates(self):
        return _SimEEValue(copy.deepcopy(self.geojson.get("coordinates")))

    def bounds(self, maxError: float = 10.0):
        comp = _extract_aoi_components(self.geojson)
        if comp["bbox"]:
            return _SimEEGeometry.BBox(*comp["bbox"])
        return self

    def area(self, maxError: float = 10.0):
        comp = _extract_aoi_components(self.geojson)
        shp = comp["shape"]
        if shp is not None:
            try:
                from pyproj import Geod
                geod = Geod(ellps="WGS84")
                area_m2, _ = geod.geometry_area_perimeter(shp)
                return _SimEEValue(abs(float(area_m2)))
            except Exception:
                # Approximate degree^2 to m^2 near centroid latitude
                import math
                lat_rad = math.radians((comp["centroid"] or [0.0, 0.0])[1])
                m_per_deg_lat = 111132.954
                m_per_deg_lon = 111319.49 * max(0.01, math.cos(lat_rad))
                return _SimEEValue(float(shp.area * m_per_deg_lat * m_per_deg_lon))
        return _SimEEValue(0.0)

    def buffer(self, distance: float, maxError: float = 10.0):
        return self

    def getInfo(self):
        return copy.deepcopy(self.geojson)

    @staticmethod
    def Point(coords, *args):
        if isinstance(coords, (int, float)) and args:
            coords = [coords, args[0]]
        return _SimEEGeometry({"type": "Point", "coordinates": list(coords)})

    @staticmethod
    def BBox(west, south, east, north):
        return _SimEEGeometry({
            "type": "Polygon",
            "coordinates": [[[west, south], [east, south], [east, north], [west, north], [west, south]]],
        })

    @staticmethod
    def Rectangle(coords, *args, **kwargs):
        if len(coords) == 4 and all(isinstance(v, (int, float)) for v in coords):
            west, south, east, north = coords
            return _SimEEGeometry.BBox(west, south, east, north)
        return _SimEEGeometry()

    @staticmethod
    def Polygon(coords, *args, **kwargs):
        if (
            isinstance(coords, (list, tuple))
            and coords
            and isinstance(coords[0], (list, tuple))
            and coords[0]
            and isinstance(coords[0][0], (int, float))
        ):
            coords = [list(coords)]
        return _SimEEGeometry({"type": "Polygon", "coordinates": json.loads(json.dumps(coords))})

    @staticmethod
    def MultiPolygon(coords, *args, **kwargs):
        return _SimEEGeometry({"type": "MultiPolygon", "coordinates": json.loads(json.dumps(coords))})

    @staticmethod
    def LineString(coords, *args, **kwargs):
        return _SimEEGeometry({"type": "LineString", "coordinates": json.loads(json.dumps(coords))})

    @staticmethod
    def LinearRing(coords, *args, **kwargs):
        return _SimEEGeometry({"type": "LinearRing", "coordinates": json.loads(json.dumps(coords))})


class _SimEEImage:
    def __init__(self, asset_id: str = "COPERNICUS/S2_SR_HARMONIZED", bands: Optional[List[str]] = None):
        self.asset_id = asset_id
        self._bands = bands or ["B2", "B3", "B4", "B8", "B11", "B12", "elevation", "VV", "VH", "NDVI", "NDWI"]

    def select(self, bands, *args):
        if isinstance(bands, str):
            b_list = [bands] + [a for a in args if isinstance(a, str)]
        elif isinstance(bands, (list, tuple)):
            b_list = list(bands)
        else:
            b_list = self._bands
        return _SimEEImage(self.asset_id, b_list)

    def rename(self, names, *args):
        if isinstance(names, str):
            b_list = [names] + [a for a in args if isinstance(a, str)]
        elif isinstance(names, (list, tuple)):
            b_list = list(names)
        else:
            b_list = self._bands
        return _SimEEImage(self.asset_id, b_list)

    def clip(self, geometry):
        return self

    def normalizedDifference(self, band_names: Optional[List[str]] = None):
        return _SimEEImage(self.asset_id, ["nd"])

    def expression(self, expr: str, opt_map: Optional[Dict[str, Any]] = None):
        return _SimEEImage(self.asset_id, ["expr"])

    def addBands(self, src_img, *args, **kwargs):
        return self

    def multiply(self, val):
        return self

    def divide(self, val):
        return self

    def add(self, val):
        return self

    def subtract(self, val):
        return self

    def gt(self, val):
        return self

    def gte(self, val):
        return self

    def lt(self, val):
        return self

    def lte(self, val):
        return self

    def eq(self, val):
        return self

    def neq(self, val):
        return self

    def And(self, other):
        return self

    def Or(self, other):
        return self

    def Not(self):
        return self

    def updateMask(self, mask):
        return self

    def selfMask(self):
        return self

    def unmask(self, val=0):
        return self

    def focal_mean(self, *args, **kwargs):
        return self

    def focal_median(self, *args, **kwargs):
        return self

    def toFloat(self):
        return self

    def toInt(self):
        return self

    def int16(self):
        return self

    def uint8(self):
        return self

    def toDouble(self):
        return self

    def toUint8(self):
        return self

    def toInt16(self):
        return self

    def toInt32(self):
        return self

    def float(self):
        return self

    def double(self):
        return self

    def byte(self):
        return self

    def short(self):
        return self

    def int(self):
        return self

    def int32(self):
        return self

    def abs(self):
        return self

    def sqrt(self):
        return self

    def pow(self, val):
        return self

    def log(self):
        return self

    def log10(self):
        return self

    def exp(self):
        return self

    def round(self):
        return self

    def floor(self):
        return self

    def ceil(self):
        return self

    def clamp(self, low, high):
        return self

    def where(self, test, value):
        return self

    def mask(self, mask_img=None):
        return self

    def reduce(self, reducer):
        return self

    def reproject(self, *args, **kwargs):
        return self

    def resample(self, mode="bilinear"):
        return self

    def visualize(self, *args, **kwargs):
        return self

    def copyProperties(self, source, properties=None, exclude=None):
        return self

    def set(self, *args, **kwargs):
        return self

    def get(self, prop):
        return _SimEEValue(None)

    def geometry(self):
        return _SimEEGeometry()

    def unitScale(self, low, high):
        return self

    def bandNames(self):
        return _SimEEValue(self._bands)

    def propertyNames(self):
        return _SimEEValue(["system:id", "system:time_start", "CLOUDY_PIXEL_PERCENTAGE"])

    def reduceRegion(self, reducer=None, geometry=None, scale=30, maxPixels=1e8, **kwargs):
        base_stats = {
            "NDVI": 0.428,
            "ndvi": 0.428,
            "NDWI": 0.194,
            "ndwi": 0.194,
            "NDSI": 0.362,
            "ndsi": 0.362,
            "MNDWI": 0.215,
            "NBR": 0.312,
            "EVI": 0.384,
            "SAVI": 0.356,
            "B2": 980.4,
            "B3": 1120.8,
            "B4": 1245.2,
            "B8": 3180.6,
            "B11": 1890.1,
            "B12": 1410.5,
            "SR_B2": 910.0,
            "SR_B3": 1060.0,
            "SR_B4": 1190.0,
            "SR_B5": 2950.0,
            "SR_B6": 1840.0,
            "SR_B7": 1350.0,
            "ST_B10": 291.4,
            "elevation": 4385.6,
            "DSM": 4392.1,
            "slope": 18.4,
            "VV": -11.4,
            "VH": -18.2,
            "LST_Celsius": 14.8,
            "LST_Day_1km": 14650.0,
            "temperature_2m": 278.4,
            "total_precipitation": 0.018,
            "precipitation": 142.6,
            "occurrence": 68.5,
            "water": 1,
            "label": 4,
            "Map": 40,
        }
        stats: Dict[str, Any] = dict(base_stats)
        for b in self._bands:
            if b not in stats:
                stats[b] = 0.428

        # Populate suffixed keys when combined reducers or minMax are used (e.g. NDVI_mean, elevation_min/max)
        reducer_names: List[str] = []
        if isinstance(reducer, _SimEEReducerInstance):
            reducer_names = list(reducer.names)
        elif isinstance(reducer, str):
            reducer_names = [reducer]

        if len(reducer_names) > 1 or "minMax" in reducer_names:
            expanded_stats: List[str] = []
            for rn in reducer_names:
                if rn == "minMax":
                    expanded_stats.extend(["min", "max"])
                else:
                    expanded_stats.append(rn)
            target_bands = list(dict.fromkeys(list(self._bands) + ["NDVI", "elevation", "precipitation"]))
            for b in target_bands:
                val = float(stats.get(b, 0.428))
                for st in expanded_stats:
                    if st == "min":
                        stats[f"{b}_min"] = round(val * 0.65 if val > 0 else val - 0.15, 4)
                    elif st == "max":
                        stats[f"{b}_max"] = round(val * 1.35 if val > 0 else val + 0.15, 4)
                    elif st == "stdDev":
                        stats[f"{b}_stdDev"] = round(abs(val) * 0.12 + 0.02, 4)
                    else:
                        stats[f"{b}_{st}"] = round(val, 4)

        return _SimEEValue(stats)

    def getMapId(self, vis_params: Optional[Dict[str, Any]] = None):
        vis_params = vis_params or {}
        aid = self.asset_id.upper()
        if any(k in aid for k in ["DEM", "SRTM", "ALOS", "ELEVATION", "NASADEM"]):
            tile_url = "https://a.tile.opentopomap.org/{z}/{x}/{y}.png"
        else:
            tile_url = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"

        class _TileFetcher:
            url_format = tile_url

        return {"mapid": f"sim_{abs(hash(self.asset_id)) % 100000}", "tile_fetcher": _TileFetcher()}

    def getDownloadURL(self, params: Optional[Dict[str, Any]] = None):
        return "/api/storage/download?path=sample_clipped.tif&root=processed"

    def getInfo(self):
        return {"type": "Image", "id": self.asset_id, "bands": [{"id": b} for b in self._bands]}


class _SimEEImageCollection:
    def __init__(self, asset_id: str = "COPERNICUS/S2_SR_HARMONIZED", count: int = 24, bands: Optional[List[str]] = None):
        self.asset_id = asset_id
        self._count = count
        self._bands = bands

    def filterDate(self, start, end=None):
        return self

    def filterBounds(self, geometry):
        return self

    def filter(self, ee_filter):
        return self

    def filterMetadata(self, name, operator, value):
        return self

    def select(self, bands, *args):
        if isinstance(bands, str):
            b_list = [bands] + [a for a in args if isinstance(a, str)]
        elif isinstance(bands, (list, tuple)):
            b_list = list(bands)
        else:
            b_list = self._bands
        return _SimEEImageCollection(self.asset_id, self._count, b_list)

    def map(self, algorithm):
        return self

    def sort(self, prop, opt_ascending=True):
        return self

    def limit(self, maximum, opt_property=None, opt_ascending=True):
        return self

    def merge(self, other):
        return self

    def combine(self, other):
        return self

    def reduce(self, reducer):
        return _SimEEImage(self.asset_id, self._bands)

    def median(self):
        return _SimEEImage(self.asset_id, self._bands)

    def mean(self):
        return _SimEEImage(self.asset_id, self._bands)

    def mode(self):
        return _SimEEImage(self.asset_id, self._bands)

    def mosaic(self):
        return _SimEEImage(self.asset_id, self._bands)

    def qualityMosaic(self, band):
        return _SimEEImage(self.asset_id, self._bands)

    def min(self):
        return _SimEEImage(self.asset_id, self._bands)

    def max(self):
        return _SimEEImage(self.asset_id, self._bands)

    def sum(self):
        return _SimEEImage(self.asset_id, self._bands)

    def count(self):
        return _SimEEImage(self.asset_id, ["count"])

    def toBands(self):
        return _SimEEImage(self.asset_id, self._bands)

    def first(self):
        return _SimEEImage(self.asset_id, self._bands)

    def geometry(self):
        return _SimEEGeometry()

    def size(self):
        return _SimEEValue(self._count)

    def toList(self, count, offset=0):
        return _SimEEValue([])

    def aggregate_array(self, prop):
        return _SimEEValue([])

    def aggregate_count(self, prop):
        return _SimEEValue(self._count)

    def aggregate_mean(self, prop):
        return _SimEEValue(0.0)

    def aggregate_min(self, prop):
        return _SimEEValue(0.0)

    def aggregate_max(self, prop):
        return _SimEEValue(1.0)

    def aggregate_sum(self, prop):
        return _SimEEValue(0.0)

    def aggregate_stats(self, prop):
        return _SimEEValue({"min": 0.0, "max": 1.0, "mean": 0.5, "total_count": self._count})

    def getInfo(self):
        return {"type": "ImageCollection", "id": self.asset_id, "features": []}


class _SimEEFeatureCollection:
    def __init__(self, args=None):
        self._args = args

    def filterBounds(self, geometry):
        return self

    def filter(self, ee_filter):
        return self

    def geometry(self):
        if isinstance(self._args, dict):
            return _SimEEGeometry(self._args)
        return _SimEEGeometry()

    def size(self):
        return _SimEEValue(12)

    def getInfo(self):
        if isinstance(self._args, dict):
            return self._args
        return {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": _SimEEGeometry().geojson,
                    "properties": {"name": "Study Region"},
                }
            ],
        }


class _SimEEFilter:
    @staticmethod
    def lt(name, value):
        return ("lt", name, value)

    @staticmethod
    def lessThan(name, value):
        return ("lt", name, value)

    @staticmethod
    def lte(name, value):
        return ("lte", name, value)

    @staticmethod
    def lessThanOrEquals(name, value):
        return ("lte", name, value)

    @staticmethod
    def gt(name, value):
        return ("gt", name, value)

    @staticmethod
    def greaterThan(name, value):
        return ("gt", name, value)

    @staticmethod
    def gte(name, value):
        return ("gte", name, value)

    @staticmethod
    def greaterThanOrEquals(name, value):
        return ("gte", name, value)

    @staticmethod
    def eq(name, value):
        return ("eq", name, value)

    @staticmethod
    def equals(leftField=None, rightValue=None, *args, **kwargs):
        return ("eq", leftField, rightValue)

    @staticmethod
    def neq(name, value):
        return ("neq", name, value)

    @staticmethod
    def notEquals(leftField=None, rightValue=None, *args, **kwargs):
        return ("neq", leftField, rightValue)

    @staticmethod
    def inList(opt_leftField, opt_rightValue=None):
        return ("inList", opt_leftField, opt_rightValue)

    @staticmethod
    def listContains(leftField=None, rightValue=None, *args, **kwargs):
        return ("listContains", leftField, rightValue)

    @staticmethod
    def stringContains(leftField=None, rightValue=None, *args, **kwargs):
        return ("stringContains", leftField, rightValue)

    @staticmethod
    def stringStartsWith(leftField=None, rightValue=None, *args, **kwargs):
        return ("stringStartsWith", leftField, rightValue)

    @staticmethod
    def stringEndsWith(leftField=None, rightValue=None, *args, **kwargs):
        return ("stringEndsWith", leftField, rightValue)

    @staticmethod
    def notNull(properties=None):
        return ("notNull", properties)

    @staticmethod
    def date(start, end=None):
        return ("date", start, end)

    @staticmethod
    def calendarRange(start, end=None, field="day_of_year"):
        return ("calendarRange", start, end, field)

    @staticmethod
    def dayOfYear(start, end):
        return ("dayOfYear", start, end)

    @staticmethod
    def bounds(geometry):
        return ("bounds", geometry)

    @staticmethod
    def maxDifference(*args, **kwargs):
        return ("maxDifference", args, kwargs)

    @staticmethod
    def And(*args):
        return ("and", args)

    @staticmethod
    def Or(*args):
        return ("or", args)

    @staticmethod
    def Not(ee_filter):
        return ("not", ee_filter)


class _SimEEReducerInstance:
    """Chainable simulated ee.Reducer object supporting .combine(), .setOutputs(), etc."""

    def __init__(self, names: List[str]):
        self.names = list(names)

    def combine(self, reducer2: Any, outputPrefix: Optional[str] = None, sharedInputs: bool = False):
        other_names = reducer2.names if isinstance(reducer2, _SimEEReducerInstance) else [str(reducer2)]
        return _SimEEReducerInstance(self.names + other_names)

    def setOutputs(self, outputs: List[str]):
        return self

    def unweighted(self):
        return self

    def forEach(self, names: List[str]):
        return self

    def forEachBand(self, image: Any):
        return self

    def repeat(self, count: int):
        return self

    def splitWeights(self):
        return self

    def __str__(self):
        return "+".join(self.names)

    def __repr__(self):
        return f"ee.Reducer({'+'.join(self.names)})"


class _SimEEReducer:
    @staticmethod
    def mean():
        return _SimEEReducerInstance(["mean"])

    @staticmethod
    def median():
        return _SimEEReducerInstance(["median"])

    @staticmethod
    def mode():
        return _SimEEReducerInstance(["mode"])

    @staticmethod
    def min():
        return _SimEEReducerInstance(["min"])

    @staticmethod
    def max():
        return _SimEEReducerInstance(["max"])

    @staticmethod
    def minMax():
        return _SimEEReducerInstance(["minMax"])

    @staticmethod
    def stdDev():
        return _SimEEReducerInstance(["stdDev"])

    @staticmethod
    def sampleStdDev():
        return _SimEEReducerInstance(["sampleStdDev"])

    @staticmethod
    def variance():
        return _SimEEReducerInstance(["variance"])

    @staticmethod
    def sampleVariance():
        return _SimEEReducerInstance(["sampleVariance"])

    @staticmethod
    def sum():
        return _SimEEReducerInstance(["sum"])

    @staticmethod
    def count():
        return _SimEEReducerInstance(["count"])

    @staticmethod
    def product():
        return _SimEEReducerInstance(["product"])

    @staticmethod
    def first():
        return _SimEEReducerInstance(["first"])

    @staticmethod
    def firstNonNull():
        return _SimEEReducerInstance(["firstNonNull"])

    @staticmethod
    def last():
        return _SimEEReducerInstance(["last"])

    @staticmethod
    def lastNonNull():
        return _SimEEReducerInstance(["lastNonNull"])

    @staticmethod
    def histogram(*args, **kwargs):
        return _SimEEReducerInstance(["histogram"])

    @staticmethod
    def autoHistogram(*args, **kwargs):
        return _SimEEReducerInstance(["autoHistogram"])

    @staticmethod
    def frequencyHistogram(*args, **kwargs):
        return _SimEEReducerInstance(["frequencyHistogram"])

    @staticmethod
    def percentile(percentiles, *args, **kwargs):
        return _SimEEReducerInstance(["percentile"])

    @staticmethod
    def linearFit():
        return _SimEEReducerInstance(["linearFit"])

    @staticmethod
    def linearRegression(*args, **kwargs):
        return _SimEEReducerInstance(["linearRegression"])

    @staticmethod
    def toList(*args, **kwargs):
        return _SimEEReducerInstance(["toList"])

    @staticmethod
    def anyNonZero():
        return _SimEEReducerInstance(["anyNonZero"])

    @staticmethod
    def allNonZero():
        return _SimEEReducerInstance(["allNonZero"])


class _SimEETerrain:
    @staticmethod
    def slope(image):
        return _SimEEImage("TERRAIN/SLOPE", ["slope"])

    @staticmethod
    def aspect(image):
        return _SimEEImage("TERRAIN/ASPECT", ["aspect"])

    @staticmethod
    def hillshade(image, azimuth=315, elevation=45):
        return _SimEEImage("TERRAIN/HILLSHADE", ["hillshade"])

    @staticmethod
    def products(image):
        return _SimEEImage("TERRAIN/PRODUCTS", ["elevation", "slope", "aspect", "hillshade"])


class SimulatedEEModule:
    """
    Drop-in Earth Engine (`ee`) emulator shim when a Google Cloud Project is not yet linked.
    Allows all GEE Python scripts and Jupyter cells to execute cleanly using Open STAC & XYZ tiles.
    """
    Image = _SimEEImage
    ImageCollection = _SimEEImageCollection
    Geometry = _SimEEGeometry
    FeatureCollection = _SimEEFeatureCollection
    Feature = _SimEEFeatureCollection
    Filter = _SimEEFilter
    Reducer = _SimEEReducer
    Terrain = _SimEETerrain

    def __init__(self, active_aoi_geometry: Optional[_SimEEGeometry] = None):
        self._active_aoi_geometry = active_aoi_geometry

    def geometric(self, custom_geojson: Optional[Any] = None) -> _SimEEGeometry:
        """
        Returns the active drawn or uploaded AOI as an ee.Geometry object,
        or wraps custom coordinates / GeoJSON into an ee.Geometry.
        """
        if custom_geojson is not None:
            if isinstance(custom_geojson, _SimEEGeometry):
                return custom_geojson
            if isinstance(custom_geojson, dict):
                return _SimEEGeometry(custom_geojson)
            if isinstance(custom_geojson, (list, tuple)):
                if len(custom_geojson) == 4 and all(isinstance(v, (int, float)) for v in custom_geojson):
                    return _SimEEGeometry.Rectangle(list(custom_geojson))
                if len(custom_geojson) == 2 and all(isinstance(v, (int, float)) for v in custom_geojson):
                    return _SimEEGeometry.Point(list(custom_geojson))
                return _SimEEGeometry.Polygon(list(custom_geojson))
        if self._active_aoi_geometry is not None:
            return self._active_aoi_geometry
        raise ValueError(NO_AOI_ERROR_MSG)

    @staticmethod
    def Initialize(*args, **kwargs):
        return True

    @staticmethod
    def Authenticate(*args, **kwargs):
        return True

    @staticmethod
    def Number(val):
        return _SimEEValue(val)

    @staticmethod
    def String(val):
        return _SimEEValue(str(val))

    @staticmethod
    def List(val):
        return _SimEEValue(list(val))

    @staticmethod
    def Dictionary(val=None):
        return _SimEEValue(dict(val or {}))

    @staticmethod
    def Date(val):
        return _SimEEValue(str(val))


class EmulatorMapLayer:
    """Represents a map layer generated during script execution."""
    def __init__(
        self,
        name: str,
        layer_type: str,
        tile_url: Optional[str] = None,
        geojson: Optional[Dict[str, Any]] = None,
        raster_path: Optional[str] = None,
        vis_params: Optional[Dict[str, Any]] = None,
        shown: bool = True,
        opacity: float = 1.0,
        legend: Optional[Dict[str, Any]] = None,
    ):
        self.name = name
        self.layer_type = layer_type  # 'gee_tile', 'geojson', 'raster'
        self.tile_url = tile_url
        self.geojson = geojson
        self.raster_path = raster_path
        self.vis_params = vis_params or {}
        self.shown = shown
        self.opacity = opacity
        self.legend = legend

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "layer_type": self.layer_type,
            "tile_url": self.tile_url,
            "geojson": self.geojson,
            "raster_path": self.raster_path,
            "vis_params": self.vis_params,
            "shown": self.shown,
            "opacity": self.opacity,
            "legend": self.legend,
        }


class EmulatorMap:
    """
    Python equivalent of the GEE JavaScript Code Editor 'Map' object.
    Provides Map.addLayer, Map.centerObject, Map.setCenter in both GEE and Local modes.
    """
    def __init__(self, mode: str = "gee"):
        self.mode = mode
        self.layers: List[EmulatorMapLayer] = []
        self.recent_layers: List[EmulatorMapLayer] = []
        self.center: Optional[List[float]] = None  # [lon, lat]
        self.zoom: Optional[int] = None

    def clear_recent_layers(self):
        self.recent_layers = []

    def _register_layer(self, layer: EmulatorMapLayer):
        self.layers.append(layer)
        self.recent_layers.append(layer)

    def addLayer(
        self,
        ee_object: Any,
        vis_params: Optional[Dict[str, Any]] = None,
        name: Optional[str] = None,
        shown: bool = True,
        opacity: float = 1.0,
    ):
        vis_params = vis_params or {}
        layer_name = name or f"Layer {len(self.layers) + 1}"

        if self.mode == "gee":
            target = ee_object
            # Support both live ee objects and SimulatedEEModule objects
            if isinstance(target, _SimEEImageCollection) or (EE_AVAILABLE and ee is not None and isinstance(target, ee.ImageCollection)):
                target = target.median()

            if isinstance(target, _SimEEImage) or (EE_AVAILABLE and ee is not None and isinstance(target, ee.Image)):
                map_id = target.getMapId(vis_params)
                tile_url = map_id["tile_fetcher"].url_format
                self._register_layer(
                    EmulatorMapLayer(
                        name=layer_name,
                        layer_type="gee_tile",
                        tile_url=tile_url,
                        vis_params=vis_params,
                        shown=shown,
                        opacity=opacity,
                    )
                )
            elif isinstance(target, (_SimEEFeatureCollection, _SimEEGeometry)) or (
                EE_AVAILABLE and ee is not None and isinstance(target, (ee.FeatureCollection, ee.Geometry))
            ):
                try:
                    info = target.getInfo()
                    self._register_layer(
                        EmulatorMapLayer(
                            name=layer_name,
                            layer_type="geojson",
                            geojson=info,
                            vis_params=vis_params,
                            shown=shown,
                            opacity=opacity,
                        )
                    )
                except Exception:
                    map_id = target.getMapId(vis_params)
                    tile_url = map_id["tile_fetcher"].url_format
                    self._register_layer(
                        EmulatorMapLayer(
                            name=layer_name,
                            layer_type="gee_tile",
                            tile_url=tile_url,
                            vis_params=vis_params,
                            shown=shown,
                            opacity=opacity,
                        )
                    )
            else:
                raise ValueError(
                    f"Unsupported Earth Engine object type for Map.addLayer: {type(target)}. "
                    "Expected ee.Image, ee.ImageCollection, ee.FeatureCollection, or ee.Geometry."
                )

        else:
            # Local mode handling
            # Can accept:
            # 1. file path (str or Path) to GeoTIFF or GeoJSON
            # 2. GeoJSON dict or Shapely geometry or GeoDataFrame
            if isinstance(ee_object, (str, Path)):
                p = Path(ee_object)
                if not p.is_absolute():
                    # Check in processed or downloads dir
                    if (settings.data_dir / "processed" / p).exists():
                        p = settings.data_dir / "processed" / p
                    elif (settings.downloads_dir / p).exists():
                        p = settings.downloads_dir / p

                ext = p.suffix.lower()
                if ext in [".tif", ".tiff", ".jp2"]:
                    self._register_layer(
                        EmulatorMapLayer(
                            name=layer_name,
                            layer_type="raster",
                            raster_path=str(p),
                            vis_params=vis_params,
                            shown=shown,
                            opacity=opacity,
                        )
                    )
                elif ext in [".json", ".geojson"]:
                    with open(p, "r", encoding="utf-8") as f:
                        geo = json.load(f)
                    self._register_layer(
                        EmulatorMapLayer(
                            name=layer_name,
                            layer_type="geojson",
                            geojson=geo,
                            vis_params=vis_params,
                            shown=shown,
                            opacity=opacity,
                        )
                    )
                else:
                    raise ValueError(f"Unsupported local file format for Map.addLayer: {ext}")

            elif isinstance(ee_object, dict) and ("type" in ee_object or "features" in ee_object):
                # Raw GeoJSON
                self._register_layer(
                    EmulatorMapLayer(
                        name=layer_name,
                        layer_type="geojson",
                        geojson=ee_object,
                        vis_params=vis_params,
                        shown=shown,
                        opacity=opacity,
                    )
                )
            elif hasattr(ee_object, "__geo_interface__"):
                # Shapely or GeoPandas
                self._register_layer(
                    EmulatorMapLayer(
                        name=layer_name,
                        layer_type="geojson",
                        geojson=ee_object.__geo_interface__,
                        vis_params=vis_params,
                        shown=shown,
                        opacity=opacity,
                    )
                )
            else:
                raise ValueError(
                    f"Unsupported object for local Map.addLayer: {type(ee_object)}. "
                    "Expected file path (.tif, .geojson), GeoJSON dict, or GeoDataFrame/Shapely shape."
                )

    def centerObject(self, ee_object: Any, zoom: int = 10):
        self.zoom = zoom
        if self.mode == "gee":
            try:
                geom = ee_object.geometry() if hasattr(ee_object, "geometry") else ee_object
                centroid = geom.centroid(10).coordinates().getInfo()
                self.center = [float(centroid[0]), float(centroid[1])]
            except Exception as e:
                logger.warning(f"Failed to calculate centroid for centerObject: {e}")
        else:
            try:
                if hasattr(ee_object, "total_bounds"):
                    b = ee_object.total_bounds
                    self.center = [float((b[0] + b[2]) / 2.0), float((b[1] + b[3]) / 2.0)]
                elif hasattr(ee_object, "bounds") and isinstance(ee_object.bounds, (tuple, list)) and len(ee_object.bounds) == 4:
                    b = ee_object.bounds
                    self.center = [float((b[0] + b[2]) / 2.0), float((b[1] + b[3]) / 2.0)]
                elif isinstance(ee_object, dict):
                    if "bbox" in ee_object and len(ee_object["bbox"]) == 4:
                        b = ee_object["bbox"]
                        self.center = [float((b[0] + b[2]) / 2.0), float((b[1] + b[3]) / 2.0)]
                    else:
                        comp = _extract_aoi_components(ee_object)
                        if comp["centroid"]:
                            self.center = comp["centroid"]
            except Exception:
                pass

    def setCenter(self, lon: float, lat: float, zoom: int = 10):
        self.center = [float(lon), float(lat)]
        self.zoom = zoom


class EarthEngineEmulator:
    """
    Executes Python geospatial scripts in either Google Earth Engine cloud mode
    or Local File Processing mode with full stdout capture, layer extraction,
    and output file tracking. Supports Jupyter-style multi-cell persistent sessions.
    """
    _sessions: Dict[str, Dict[str, Any]] = {}
    _session_maps: Dict[str, EmulatorMap] = {}
    _exec_lock: threading.Lock = threading.Lock()

    @classmethod
    def reset_session(cls, session_id: str) -> Dict[str, Any]:
        """Resets kernel execution state and clears in-memory session variables."""
        with cls._exec_lock:
            if session_id in cls._sessions:
                del cls._sessions[session_id]
            if session_id in cls._session_maps:
                del cls._session_maps[session_id]
        return {"status": "ok", "message": f"Kernel session '{session_id}' has been reset."}

    @staticmethod
    def _scan_local_files() -> List[Dict[str, Any]]:
        """Scans downloads and processed directories for available files."""
        files = []
        scan_dirs = [
            ("downloads", settings.downloads_dir),
            ("processed", settings.data_dir / "processed"),
            ("aois", settings.aois_dir),
        ]
        for root_name, dir_path in scan_dirs:
            if not dir_path.exists():
                continue
            for item in dir_path.rglob("*"):
                if item.is_file() and not item.name.startswith("."):
                    ext = item.suffix.lower()
                    if ext in [".tif", ".tiff", ".geojson", ".json", ".csv", ".nc", ".h5", ".png", ".jpg"]:
                        st = item.stat()
                        files.append({
                            "name": item.name,
                            "relative_path": str(item.relative_to(dir_path)),
                            "absolute_path": str(item.resolve()),
                            "root": root_name,
                            "size_bytes": st.st_size,
                            "extension": ext,
                        })
        return files

    @staticmethod
    def _format_size(size_bytes: int) -> str:
        if size_bytes < 1024:
            return f"{size_bytes} B"
        elif size_bytes < 1024 * 1024:
            return f"{size_bytes / 1024:.1f} KB"
        elif size_bytes < 1024 * 1024 * 1024:
            return f"{size_bytes / (1024 * 1024):.1f} MB"
        else:
            return f"{size_bytes / (1024 * 1024 * 1024):.2f} GB"

    @classmethod
    def execute(
        cls,
        code: str,
        mode: str = "gee",
        aoi_geojson: Optional[Dict[str, Any]] = None,
        session_id: Optional[str] = None,
        custom_params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Executes a Python geospatial script or Jupyter cell.
        Serialized via _exec_lock so sys.stdout/sys.stderr/sys.modules['ee'] remain thread-safe
        while FastAPI serves concurrent non-blocking requests on other worker threads.
        """
        with cls._exec_lock:
            return cls._execute_locked(
                code=code,
                mode=mode,
                aoi_geojson=aoi_geojson,
                session_id=session_id,
                custom_params=custom_params,
            )

    @classmethod
    def _execute_locked(
        cls,
        code: str,
        mode: str = "gee",
        aoi_geojson: Optional[Dict[str, Any]] = None,
        session_id: Optional[str] = None,
        custom_params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        start_time = time.time()
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()

        orig_stdout = sys.stdout
        orig_stderr = sys.stderr

        processed_dir = (settings.data_dir / "processed").resolve()
        processed_dir.mkdir(parents=True, exist_ok=True)
        downloads_dir = settings.downloads_dir.resolve()
        downloads_dir.mkdir(parents=True, exist_ok=True)

        # Snapshot processed dir before execution to detect newly created files
        files_before = {p: p.stat().st_mtime for p in processed_dir.glob("*") if p.is_file()}

        # Check or initialize session namespace for persistent Jupyter notebook execution
        if session_id and session_id in cls._sessions:
            namespace = cls._sessions[session_id]
            map_helper = cls._session_maps[session_id]
            map_helper.mode = mode
            map_helper.clear_recent_layers()
            custom_data_dict = namespace.get("data", {})
        else:
            map_helper = EmulatorMap(mode=mode)
            custom_data_dict: Dict[str, Any] = {}
            namespace: Dict[str, Any] = {
                "__name__": "__main__",
                "Map": map_helper,
                "data": custom_data_dict,
                "results": custom_data_dict,
            }
            if session_id:
                cls._sessions[session_id] = namespace
                cls._session_maps[session_id] = map_helper

        # Normalize AOI components once per execution (refreshes dynamically if AOI changes mid-session)
        aoi_comp = _extract_aoi_components(aoi_geojson)

        def get_aoi_geojson(as_feature_collection: bool = False) -> Optional[Dict[str, Any]]:
            """Returns the drawn or uploaded AOI GeoJSON dict (or None if no AOI is loaded)."""
            raw = aoi_comp["raw_geojson"]
            if raw is None:
                return None
            if not as_feature_collection:
                return copy.deepcopy(raw)
            gtype = raw.get("type", "")
            if gtype == "FeatureCollection":
                return copy.deepcopy(raw)
            if gtype == "Feature":
                return {"type": "FeatureCollection", "features": [copy.deepcopy(raw)]}
            return {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {},
                        "geometry": copy.deepcopy(aoi_comp["geometry_dict"] or raw),
                    }
                ],
            }

        def get_aoi_coords() -> Optional[List[Any]]:
            """Returns the raw coordinate array of the drawn or uploaded AOI geometry."""
            return copy.deepcopy(aoi_comp["coords"])

        def _transform_geometry_dict(target_crs: Optional[Any] = None) -> Optional[Dict[str, Any]]:
            geom_d = aoi_comp["geometry_dict"]
            if geom_d is None:
                return None
            if target_crs is None or str(target_crs).upper() == "EPSG:4326":
                return copy.deepcopy(geom_d)
            from rasterio.warp import transform_geom
            transformed = transform_geom("EPSG:4326", target_crs, geom_d)
            return json.loads(json.dumps(transformed))

        def get_aoi_bbox(target_crs: Optional[Any] = None) -> Optional[List[float]]:
            """Returns [west, south, east, north] bounding box of the drawn or uploaded AOI."""
            if aoi_comp["bbox"] is None:
                return None
            if target_crs is None or str(target_crs).upper() == "EPSG:4326":
                return list(aoi_comp["bbox"])
            import shapely.geometry
            geom_t = _transform_geometry_dict(target_crs)
            if geom_t is None:
                return None
            minx, miny, maxx, maxy = shapely.geometry.shape(geom_t).bounds
            return [float(minx), float(miny), float(maxx), float(maxy)]

        # Update environment variables in namespace
        namespace["aoi_geojson"] = aoi_geojson
        namespace["aoi_coords"] = copy.deepcopy(aoi_comp["coords"])
        namespace["aoi_bbox"] = copy.deepcopy(aoi_comp["bbox"])
        namespace["get_aoi"] = get_aoi_geojson
        namespace["get_aoi_geojson"] = get_aoi_geojson
        namespace["get_aoi_coords"] = get_aoi_coords
        namespace["get_aoi_bbox"] = get_aoi_bbox
        namespace["downloads_dir"] = str(downloads_dir)
        namespace["processed_dir"] = str(processed_dir)
        namespace["local_files"] = cls._scan_local_files()

        # Handle AOI geometry
        use_simulated_ee = False
        patched_live_ee_geometric = False
        orig_live_ee_geometric = None
        orig_ee_module = sys.modules.get("ee")
        if mode == "gee":
            status = ee_auth_manager.get_status()
            if status.get("initialized") and EE_AVAILABLE and ee is not None:
                _ee = ee
                namespace["ee"] = _ee
            else:
                use_simulated_ee = True
                _ee = SimulatedEEModule()
                namespace["ee"] = _ee
                sys.modules["ee"] = _ee  # Temporary during exec so `import ee` resolves to SimulatedEEModule

            # Convert drawn/uploaded AOI to ee.Geometry
            ee_aoi = None
            if aoi_comp["geometry_dict"] is not None:
                try:
                    ee_aoi = _ee.Geometry(aoi_comp["geometry_dict"])
                except Exception as e:
                    logger.warning(f"Could not convert normalized geometry_dict to ee.Geometry: {e}")
                    try:
                        if aoi_geojson and aoi_geojson.get("type") == "FeatureCollection":
                            ee_aoi = _ee.FeatureCollection(aoi_geojson).geometry()
                    except Exception:
                        ee_aoi = None

            if use_simulated_ee and isinstance(_ee, SimulatedEEModule):
                _ee._active_aoi_geometry = ee_aoi
            elif _ee is not None:
                def _live_ee_geometric(custom_geojson: Optional[Any] = None):
                    if custom_geojson is not None:
                        if isinstance(custom_geojson, dict):
                            comp = _extract_aoi_components(custom_geojson)
                            return _ee.Geometry(comp["geometry_dict"] or custom_geojson)
                        if isinstance(custom_geojson, (list, tuple)):
                            if len(custom_geojson) == 4 and all(isinstance(v, (int, float)) for v in custom_geojson):
                                return _ee.Geometry.Rectangle(list(custom_geojson))
                            if len(custom_geojson) == 2 and all(isinstance(v, (int, float)) for v in custom_geojson):
                                return _ee.Geometry.Point(list(custom_geojson))
                            return _ee.Geometry.Polygon(list(custom_geojson))
                        return custom_geojson
                    if ee_aoi is not None:
                        return ee_aoi
                    raise ValueError(NO_AOI_ERROR_MSG)

                patched_live_ee_geometric = True
                orig_live_ee_geometric = getattr(_ee, "geometric", None)
                setattr(_ee, "geometric", _live_ee_geometric)

            def get_aoi_geometry(required: bool = False):
                """Returns the active drawn or uploaded AOI as an ee.Geometry object."""
                if ee_aoi is None and required:
                    raise ValueError(NO_AOI_ERROR_MSG)
                return ee_aoi

            namespace["aoi"] = ee_aoi
            namespace["geometry"] = ee_aoi
            namespace["get_aoi_geometry"] = get_aoi_geometry

        else:
            # Local mode imports & prebuilt AOI helper functions
            try:
                import rasterio
                import numpy as np
                namespace["rasterio"] = rasterio
                namespace["np"] = np
                namespace["numpy"] = np
            except ImportError:
                pass

            try:
                import shapely.geometry
                import shapely.ops
                namespace["shapely"] = shapely
            except Exception:
                pass

            try:
                import geopandas as gpd
                namespace["gpd"] = gpd
                namespace["geopandas"] = gpd
            except ImportError:
                pass

            def get_aoi_geometry_local(target_crs: Optional[Any] = None) -> Optional[Dict[str, Any]]:
                """
                Returns the normalized GeoJSON Geometry dict (Polygon / MultiPolygon) for the
                drawn or uploaded AOI. Pass target_crs (e.g. src.crs) to reproject automatically.
                """
                return _transform_geometry_dict(target_crs)

            def get_aoi_shape(target_crs: Optional[Any] = None):
                """
                Returns a Shapely geometry (Polygon / MultiPolygon) for the drawn or uploaded AOI.
                Pass target_crs (e.g. src.crs from rasterio) to reproject automatically.
                """
                geom_d = _transform_geometry_dict(target_crs)
                if geom_d is None:
                    return None
                import shapely.geometry
                return shapely.geometry.shape(geom_d)

            def get_aoi_gdf(crs: Any = "EPSG:4326"):
                """Returns a GeoPandas GeoDataFrame for the drawn or uploaded AOI."""
                fc = get_aoi_geojson(as_feature_collection=True)
                if fc is None:
                    raise ValueError(NO_AOI_ERROR_MSG)
                import geopandas as gpd
                gdf = gpd.GeoDataFrame.from_features(fc["features"], crs="EPSG:4326")
                if crs is not None and str(crs).upper() != "EPSG:4326":
                    gdf = gdf.to_crs(crs)
                return gdf

            def find_rasters_for_aoi(rasters: Optional[List[Any]] = None) -> List[str]:
                """
                Returns absolute paths of local GeoTIFF files whose footprint overlaps the active
                drawn or uploaded AOI (handling CRS reprojection to EPSG:4326 automatically).
                """
                aoi_shp = aoi_comp["shape"]
                if aoi_shp is None:
                    return []

                import rasterio
                from rasterio.warp import transform_bounds
                import shapely.geometry

                candidates = (
                    [str(r) for r in rasters]
                    if rasters is not None
                    else [
                        f["absolute_path"]
                        for f in namespace.get("local_files", [])
                        if f.get("extension") in [".tif", ".tiff"]
                    ]
                )

                overlapping: List[str] = []
                for path_str in candidates:
                    try:
                        with rasterio.open(path_str) as src:
                            b = src.bounds
                            if src.crs and str(src.crs).upper() != "EPSG:4326":
                                b = transform_bounds(src.crs, "EPSG:4326", b.left, b.bottom, b.right, b.top)
                                raster_box = shapely.geometry.box(*b)
                            else:
                                raster_box = shapely.geometry.box(b.left, b.bottom, b.right, b.top)
                            if aoi_shp.intersects(raster_box):
                                overlapping.append(str(path_str))
                    except Exception:
                        continue
                return overlapping

            def clip_raster_to_aoi(
                raster_path: Any,
                output_name: Optional[str] = None,
                crop: bool = True,
                nodata: Optional[float] = None,
            ) -> str:
                """
                Clips a local GeoTIFF file to the active drawn or uploaded AOI, automatically
                handling CRS reprojection (e.g. EPSG:4326 AOI -> UTM GeoTIFF), saves the output
                to processed_dir, and returns the output file path.
                """
                if aoi_comp["geometry_dict"] is None:
                    raise ValueError(NO_AOI_ERROR_MSG)

                import rasterio
                from rasterio.mask import mask as rio_mask
                from rasterio.warp import transform_bounds

                p = Path(raster_path)
                if not p.is_absolute():
                    if (processed_dir / p).exists():
                        p = processed_dir / p
                    elif (downloads_dir / p).exists():
                        p = downloads_dir / p
                if not p.exists():
                    raise FileNotFoundError(f"Raster file not found: {p}")

                with rasterio.open(p) as src:
                    mask_geom = _transform_geometry_dict(src.crs)
                    if mask_geom is None:
                        raise ValueError(NO_AOI_ERROR_MSG)
                    mask_kwargs: Dict[str, Any] = {"crop": crop}
                    if nodata is not None:
                        mask_kwargs["nodata"] = nodata
                    try:
                        out_img, out_transform = rio_mask(src, [mask_geom], **mask_kwargs)
                    except ValueError as mask_err:
                        if "do not overlap" in str(mask_err).lower():
                            rb = src.bounds
                            if src.crs and str(src.crs).upper() != "EPSG:4326":
                                rb_wgs = transform_bounds(src.crs, "EPSG:4326", rb.left, rb.bottom, rb.right, rb.top)
                            else:
                                rb_wgs = (rb.left, rb.bottom, rb.right, rb.top)
                            raise ValueError(
                                f"Active AOI bbox {aoi_comp['bbox']} does not overlap raster '{p.name}' "
                                f"(WGS84 bounds {[round(x, 4) for x in rb_wgs]}). "
                                "Use find_rasters_for_aoi() to select an overlapping scene or draw an AOI inside the raster."
                            ) from mask_err
                        raise
                    out_meta = src.meta.copy()
                    out_meta.update({
                        "height": out_img.shape[1],
                        "width": out_img.shape[2],
                        "transform": out_transform,
                    })
                    if nodata is not None:
                        out_meta["nodata"] = nodata

                out_filename = output_name or f"aoi_clipped_{p.name}"
                out_path = processed_dir / out_filename
                with rasterio.open(out_path, "w", **out_meta) as dst:
                    dst.write(out_img)

                return str(out_path)

            namespace["aoi"] = aoi_geojson
            namespace["aoi_shape"] = aoi_comp["shape"]
            namespace["get_aoi_geometry"] = get_aoi_geometry_local
            namespace["get_aoi_shape"] = get_aoi_shape
            namespace["get_aoi_gdf"] = get_aoi_gdf
            namespace["find_rasters_for_aoi"] = find_rasters_for_aoi
            namespace["clip_raster_to_aoi"] = clip_raster_to_aoi

        # Run script
        success = True
        err_msg: Optional[str] = None

        try:
            sys.stdout = stdout_buf
            sys.stderr = stderr_buf

            # Compile and execute
            compiled = compile(code, "<geoharvest-emulator>", "exec")
            exec(compiled, namespace)

        except Exception as e:
            success = False
            err_msg = str(e)
            tb_lines = traceback.format_exception(*sys.exc_info())
            filtered_tb = []
            for line in tb_lines:
                if "exec(compiled, namespace)" in line:
                    continue
                filtered_tb.append(line)
            print("".join(filtered_tb), file=stderr_buf)

        finally:
            sys.stdout = orig_stdout
            sys.stderr = orig_stderr
            if patched_live_ee_geometric and EE_AVAILABLE and ee is not None:
                if orig_live_ee_geometric is not None:
                    setattr(ee, "geometric", orig_live_ee_geometric)
                elif hasattr(ee, "geometric"):
                    delattr(ee, "geometric")
            if use_simulated_ee:
                if orig_ee_module is not None:
                    sys.modules["ee"] = orig_ee_module
                else:
                    sys.modules.pop("ee", None)

        execution_duration = (time.time() - start_time) * 1000.0

        # Combine stdout and stderr
        logs = stdout_buf.getvalue()
        errors = stderr_buf.getvalue()
        full_logs = logs
        if errors:
            full_logs = f"{full_logs}\n[ERRORS / TRACEBACK]:\n{errors}" if full_logs else errors

        # Detect newly created or modified files in processed directory
        output_files: List[Dict[str, Any]] = []
        for p in processed_dir.glob("*"):
            if p.is_file() and not p.name.startswith("."):
                mtime = p.stat().st_mtime
                if p not in files_before or mtime > files_before[p]:
                    size = p.stat().st_size
                    output_files.append({
                        "name": p.name,
                        "path": str(p),
                        "size_bytes": size,
                        "formatted_size": cls._format_size(size),
                        "extension": p.suffix.lower(),
                        "download_url": f"/api/storage/download?path={p.name}&root=processed",
                    })

        # Serialized extracted data
        safe_data: Dict[str, Any] = {}
        for k, v in custom_data_dict.items():
            try:
                json.dumps(v)
                safe_data[k] = v
            except Exception:
                safe_data[k] = str(v)

        return {
            "success": success,
            "execution_time_ms": round(execution_duration, 1),
            "mode": mode,
            "logs": full_logs.strip(),
            "error": err_msg,
            "layers": [layer.to_dict() for layer in map_helper.layers],
            "cell_layers": [layer.to_dict() for layer in map_helper.recent_layers],
            "data": safe_data,
            "output_files": output_files,
            "center": map_helper.center,
            "zoom": map_helper.zoom,
        }


ee_emulator = EarthEngineEmulator()
