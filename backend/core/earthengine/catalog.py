import json
from typing import Dict, Any, List, Optional
from pydantic import BaseModel


class EEDatasetSpec(BaseModel):
    id: str
    name: str
    category: str  # optical, radar, landcover, elevation, climate, water
    type: str  # image_collection, image
    provider: str
    resolution: str
    temporal_range: str
    description: str
    cloud_filter_field: Optional[str] = None
    default_vis_mode: str = "true_color"
    supported_vis_modes: List[str] = ["true_color"]
    default_bands: List[str] = []
    vis_presets: Dict[str, Any] = {}


CURATED_EE_DATASETS: List[EEDatasetSpec] = [
    # 1. OPTICAL SATELLITE MISSIONS
    EEDatasetSpec(
        id="COPERNICUS/S2_SR_HARMONIZED",
        name="Sentinel-2 MSI Harmonized (L2A)",
        category="optical",
        type="image_collection",
        provider="ESA / Copernicus",
        resolution="10m",
        temporal_range="2017 - Present",
        description="Harmonized Sentinel-2 Surface Reflectance with atmospheric correction, 13 spectral bands, and 5-day global revisit.",
        cloud_filter_field="CLOUDY_PIXEL_PERCENTAGE",
        default_vis_mode="true_color",
        supported_vis_modes=["true_color", "false_color", "ndvi", "ndwi", "mndwi", "swir"],
        default_bands=["B4", "B3", "B2"],
        vis_presets={
            "true_color": {"bands": ["B4", "B3", "B2"], "min": 0, "max": 3000, "gamma": 1.4},
            "false_color": {"bands": ["B8", "B4", "B3"], "min": 0, "max": 3500, "gamma": 1.3},
            "ndvi": {"min": -0.2, "max": 0.85, "palette": ["#a50026", "#d73027", "#f46d43", "#fdae61", "#fee08b", "#ffffbf", "#d9ef8b", "#a6d96a", "#66bd63", "#1a9850", "#006837"]},
            "ndwi": {"min": -0.5, "max": 0.5, "palette": ["#ece7f2", "#d0d1e6", "#a6bddb", "#67a9cf", "#3690c0", "#02818a", "#016450"]},
            "swir": {"bands": ["B12", "B8A", "B4"], "min": 0, "max": 4000, "gamma": 1.4},
        }
    ),
    EEDatasetSpec(
        id="LANDSAT/LC09/C02/T1_L2",
        name="Landsat 9 OLI-2/TIRS-2 Surface Reflectance (L2)",
        category="optical",
        type="image_collection",
        provider="USGS / NASA",
        resolution="30m",
        temporal_range="2021 - Present",
        description="USGS Landsat 9 Collection 2 Tier 1 Surface Reflectance with 14-bit radiometric resolution and calibrated thermal sensors.",
        cloud_filter_field="CLOUD_COVER",
        default_vis_mode="true_color",
        supported_vis_modes=["true_color", "false_color", "ndvi", "ndwi", "thermal"],
        default_bands=["SR_B4", "SR_B3", "SR_B2"],
        vis_presets={
            "true_color": {"bands": ["SR_B4", "SR_B3", "SR_B2"], "min": 7000, "max": 18000, "gamma": 1.4},
            "false_color": {"bands": ["SR_B5", "SR_B4", "SR_B3"], "min": 7000, "max": 20000, "gamma": 1.3},
            "ndvi": {"min": -0.2, "max": 0.85, "palette": ["#a50026", "#d73027", "#f46d43", "#fdae61", "#ffffbf", "#a6d96a", "#1a9850", "#006837"]},
            "ndwi": {"min": -0.5, "max": 0.5, "palette": ["#ece7f2", "#a6bddb", "#3690c0", "#016450"]},
        }
    ),
    EEDatasetSpec(
        id="LANDSAT/LC08/C02/T1_L2",
        name="Landsat 8 OLI/TIRS Surface Reflectance (L2)",
        category="optical",
        type="image_collection",
        provider="USGS / NASA",
        resolution="30m",
        temporal_range="2013 - Present",
        description="USGS Landsat 8 Collection 2 Tier 1 Surface Reflectance with global decadal coverage and consistent radiometric calibration.",
        cloud_filter_field="CLOUD_COVER",
        default_vis_mode="true_color",
        supported_vis_modes=["true_color", "false_color", "ndvi", "ndwi"],
        default_bands=["SR_B4", "SR_B3", "SR_B2"],
        vis_presets={
            "true_color": {"bands": ["SR_B4", "SR_B3", "SR_B2"], "min": 7000, "max": 18000, "gamma": 1.4},
            "false_color": {"bands": ["SR_B5", "SR_B4", "SR_B3"], "min": 7000, "max": 20000, "gamma": 1.3},
            "ndvi": {"min": -0.2, "max": 0.85, "palette": ["#a50026", "#d73027", "#f46d43", "#fdae61", "#ffffbf", "#a6d96a", "#1a9850", "#006837"]},
            "ndwi": {"min": -0.5, "max": 0.5, "palette": ["#ece7f2", "#a6bddb", "#3690c0", "#016450"]},
        }
    ),
    EEDatasetSpec(
        id="MODIS/061/MOD09GA",
        name="MODIS Terra Surface Reflectance Daily (MOD09GA)",
        category="optical",
        type="image_collection",
        provider="NASA LP DAAC",
        resolution="500m / 1km",
        temporal_range="2000 - Present",
        description="Daily global surface reflectance bands 1-7 from the MODIS sensor on NASA's Terra satellite.",
        cloud_filter_field=None,
        default_vis_mode="true_color",
        supported_vis_modes=["true_color", "false_color", "ndvi"],
        default_bands=["sur_refl_b01", "sur_refl_b04", "sur_refl_b03"],
        vis_presets={
            "true_color": {"bands": ["sur_refl_b01", "sur_refl_b04", "sur_refl_b03"], "min": -100, "max": 8000},
            "false_color": {"bands": ["sur_refl_b02", "sur_refl_b01", "sur_refl_b04"], "min": -100, "max": 8000},
        }
    ),

    # 2. RADAR / SYNTHETIC APERTURE RADAR (SAR)
    EEDatasetSpec(
        id="COPERNICUS/S1_GRD",
        name="Sentinel-1 SAR Ground Range Detected (GRD)",
        category="radar",
        type="image_collection",
        provider="ESA / Copernicus",
        resolution="10m",
        temporal_range="2014 - Present",
        description="C-band Synthetic Aperture Radar calibrated backscatter amplitude (dual-pol VV/VH or polar HH/HV). Penetrates cloud and darkness.",
        cloud_filter_field=None,
        default_vis_mode="sar_composite",
        supported_vis_modes=["sar_composite", "vv_amplitude", "vh_amplitude", "hh_amplitude", "hv_amplitude"],
        default_bands=["VV", "VH"],
        vis_presets={
            "sar_composite": {"bands": ["VV", "VH", "VV"], "min": -25, "max": 0},
            "vv_amplitude": {"bands": ["VV"], "min": -25, "max": 0, "palette": ["#000000", "#777777", "#ffffff"]},
            "vh_amplitude": {"bands": ["VH"], "min": -30, "max": -5, "palette": ["#000000", "#777777", "#ffffff"]},
            "hh_amplitude": {"bands": ["HH"], "min": -25, "max": 0, "palette": ["#000000", "#777777", "#ffffff"]},
            "hv_amplitude": {"bands": ["HV"], "min": -30, "max": -5, "palette": ["#000000", "#777777", "#ffffff"]},
        }
    ),

    # 3. LAND COVER, FORESTRY & ECOSYSTEMS
    EEDatasetSpec(
        id="GOOGLE/DYNAMICWORLD/V1",
        name="Dynamic World V1 (10m Near-Real-Time LULC)",
        category="landcover",
        type="image_collection",
        provider="Google & World Resources Institute (WRI)",
        resolution="10m",
        temporal_range="2015 - Present",
        description="Near-real-time 10m land use & land cover classifications generated from Sentinel-2 imagery with deep learning.",
        cloud_filter_field=None,
        default_vis_mode="lulc_classified",
        supported_vis_modes=["lulc_classified", "water_prob", "trees_prob", "built_prob"],
        default_bands=["label"],
        vis_presets={
            "lulc_classified": {
                "bands": ["label"],
                "min": 0,
                "max": 8,
                "palette": ["#419BDF", "#397D49", "#88B053", "#7A87C6", "#E49635", "#DFC35A", "#C4281B", "#A59B8F", "#B39FE1"]
            },
            "trees_prob": {"bands": ["trees"], "min": 0, "max": 1, "palette": ["#ffffff", "#238b45", "#00441b"]},
            "water_prob": {"bands": ["water"], "min": 0, "max": 1, "palette": ["#ffffff", "#2171b5", "#08306b"]},
            "built_prob": {"bands": ["built"], "min": 0, "max": 1, "palette": ["#ffffff", "#cb181d", "#67000d"]},
        }
    ),
    EEDatasetSpec(
        id="ESA/WorldCover/v200",
        name="ESA WorldCover 10m 2021",
        category="landcover",
        type="image_collection",
        provider="ESA / VITO",
        resolution="10m",
        temporal_range="2021",
        description="Global 10m land cover product with 11 discrete land cover classes derived from Sentinel-1 and Sentinel-2 data.",
        cloud_filter_field=None,
        default_vis_mode="discrete_classification",
        supported_vis_modes=["discrete_classification"],
        default_bands=["Map"],
        vis_presets={
            "discrete_classification": {
                "bands": ["Map"],
                "min": 10,
                "max": 100,
                "palette": ["#006400", "#ffbb22", "#ffff4c", "#f096ff", "#fa0000", "#b4b4b4", "#f0f0f0", "#0064c8", "#0096a0", "#00cf75", "#fae6a0"]
            }
        }
    ),
    EEDatasetSpec(
        id="UMD/hansen/global_forest_change_2024_v1_12",
        name="Hansen Global Forest Change (2000-2024)",
        category="landcover",
        type="image",
        provider="University of Maryland / Google",
        resolution="30m",
        temporal_range="2000 - 2024",
        description="High-resolution global maps of forest cover extent, annual loss, and gain from 2000 through 2024.",
        cloud_filter_field=None,
        default_vis_mode="forest_loss_gain",
        supported_vis_modes=["forest_loss_gain", "treecover2000", "lossyear"],
        default_bands=["treecover2000", "loss", "gain"],
        vis_presets={
            "forest_loss_gain": {"bands": ["treecover2000", "loss", "gain"], "min": [0, 0, 0], "max": [100, 1, 1]},
            "treecover2000": {"bands": ["treecover2000"], "min": 0, "max": 100, "palette": ["#000000", "#1b7837", "#00441b"]},
            "lossyear": {"bands": ["lossyear"], "min": 1, "max": 24, "palette": ["#ffffcc", "#ffeda0", "#feb24c", "#f03b20", "#bd0026"]},
        }
    ),

    # 4. TOPOGRAPHY & DIGITAL ELEVATION MODELS (DEM)
    EEDatasetSpec(
        id="USGS/SRTMGL1_003",
        name="NASA Shuttle Radar Topography Mission (SRTM 30m)",
        category="elevation",
        type="image",
        provider="NASA / USGS",
        resolution="30m",
        temporal_range="Static (Feb 2000)",
        description="Global 1 arc-second (30m) void-filled elevation model covering land masses between 60°N and 56°S.",
        cloud_filter_field=None,
        default_vis_mode="elevation_colormap",
        supported_vis_modes=["elevation_colormap", "hillshade"],
        default_bands=["elevation"],
        vis_presets={
            "elevation_colormap": {"bands": ["elevation"], "min": 0, "max": 4000, "palette": ["#006600", "#002200", "#fff700", "#ab7634", "#c4d0ff", "#ffffff"]},
            "hillshade": {"bands": ["elevation"], "min": 0, "max": 4000, "palette": ["#000000", "#777777", "#ffffff"]},
        }
    ),
    EEDatasetSpec(
        id="NASA/NASADEM_HGT/001",
        name="NASADEM Merged Global Elevation (30m)",
        category="elevation",
        type="image",
        provider="NASA JPL",
        resolution="30m",
        temporal_range="Static (Feb 2000 reprocessed)",
        description="Reprocessed SRTM radar data fused with ASTER GDEM and ICESat GLAS spaceborne lidar control points.",
        cloud_filter_field=None,
        default_vis_mode="elevation_colormap",
        supported_vis_modes=["elevation_colormap"],
        default_bands=["elevation"],
        vis_presets={
            "elevation_colormap": {"bands": ["elevation"], "min": 0, "max": 4500, "palette": ["#006600", "#739900", "#ffee00", "#ffaa00", "#b35900", "#ffffff"]},
        }
    ),

    # 5. CLIMATE & PRECIPITATION
    EEDatasetSpec(
        id="UCSB-CHG/CHIRPS/DAILY",
        name="CHIRPS Daily Global Rainfall (0.05°)",
        category="climate",
        type="image_collection",
        provider="UCSB Climate Hazards Center",
        resolution="~5km (0.05°)",
        temporal_range="1981 - Present",
        description="High-resolution daily precipitation dataset combining in-situ rain gauges with satellite infrared estimates.",
        cloud_filter_field=None,
        default_vis_mode="precipitation",
        supported_vis_modes=["precipitation"],
        default_bands=["precipitation"],
        vis_presets={
            "precipitation": {"bands": ["precipitation"], "min": 0, "max": 50, "palette": ["#ffffff", "#e0f3f8", "#abd9e9", "#74add1", "#4575b4", "#313695", "#000080"]},
        }
    ),
    EEDatasetSpec(
        id="ECMWF/ERA5_LAND/DAILY_RAW",
        name="ERA5-Land Daily Climate Reanalysis",
        category="climate",
        type="image_collection",
        provider="ECMWF / Copernicus",
        resolution="9km",
        temporal_range="1950 - Present",
        description="Consistent global hourly and daily climate variables (2m air temperature, soil moisture, surface runoff).",
        cloud_filter_field=None,
        default_vis_mode="temperature_kelvin",
        supported_vis_modes=["temperature_kelvin", "dewpoint"],
        default_bands=["temperature_2m"],
        vis_presets={
            "temperature_kelvin": {"bands": ["temperature_2m"], "min": 250, "max": 320, "palette": ["#053061", "#2166ac", "#4393c3", "#92c5de", "#fddbc7", "#f4a582", "#d6604d", "#b2182b", "#67001f"]},
        }
    ),

    # 6. WATER & CRYOSPHERE
    EEDatasetSpec(
        id="JRC/GSW1_4/GlobalSurfaceWater",
        name="JRC Global Surface Water (1984-2021)",
        category="water",
        type="image",
        provider="European Commission JRC",
        resolution="30m",
        temporal_range="1984 - 2021",
        description="Global 30m maps of the location, persistence, and changes of surface water over a 38-year record.",
        cloud_filter_field=None,
        default_vis_mode="water_occurrence",
        supported_vis_modes=["water_occurrence", "seasonality"],
        default_bands=["occurrence"],
        vis_presets={
            "water_occurrence": {"bands": ["occurrence"], "min": 0, "max": 100, "palette": ["#ffffff", "#c6dbef", "#6baed6", "#2171b5", "#08306b"]},
            "seasonality": {"bands": ["seasonality"], "min": 1, "max": 12, "palette": ["#fee8c8", "#fdbb84", "#e34a33"]},
        }
    ),
]


THEMATIC_SNIPPETS: List[Dict[str, Any]] = [
    {
        "id": "s2_ndvi",
        "title": "Sentinel-2 Cloud-Free RGB & NDVI",
        "category": "optical",
        "mode": "gee",
        "description": "Filters Sentinel-2 Surface Reflectance for cloud-free pixels, builds median composite, and calculates NDVI vegetation index.",
        "code": """import ee

# 1. Filter Sentinel-2 MSI Harmonized collection
collection = (
    ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
    .filterDate("2024-01-01", "2024-06-30")
    .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 20))
)
if aoi is not None:
    collection = collection.filterBounds(aoi)

# 2. Compute cloud-free median composite
image = collection.median()
if aoi is not None:
    image = image.clip(aoi)

# 3. Add True-Color RGB Layer
rgb_vis = {"bands": ["B4", "B3", "B2"], "min": 0, "max": 3000}
Map.addLayer(image, rgb_vis, "Sentinel-2 True Color RGB")

# 4. Compute NDVI (Normalized Difference Vegetation Index)
ndvi = image.normalizedDifference(["B8", "B4"]).rename("NDVI")
ndvi_vis = {
    "min": -0.1, "max": 0.8,
    "palette": ["#a50026", "#d73027", "#f46d43", "#fdae61", "#ffffbf", "#a6d96a", "#1a9850", "#006837"]
}
Map.addLayer(ndvi, ndvi_vis, "Sentinel-2 NDVI")

# 5. Extract statistics
if aoi is not None:
    stats = ndvi.reduceRegion(
        reducer=ee.Reducer.mean().combine(ee.Reducer.minMax(), sharedInputs=True),
        geometry=aoi,
        scale=20,
        maxPixels=1e8
    ).getInfo()
    print("AOI NDVI Statistics:", stats)
    data["mean_ndvi"] = stats.get("NDVI_mean")
    data["max_ndvi"] = stats.get("NDVI_max")
    data["min_ndvi"] = stats.get("NDVI_min")
else:
    print("Sentinel-2 Composite visualized on map.")
"""
    },
    {
        "id": "s1_sar_flood",
        "title": "Sentinel-1 SAR Radar & Water Backscatter",
        "category": "radar",
        "mode": "gee",
        "description": "Extracts dual-pol VV/VH SAR backscatter amplitude and detects potential surface water & flooded areas.",
        "code": """import ee

# 1. Filter Sentinel-1 C-band Synthetic Aperture Radar
collection = (
    ee.ImageCollection("COPERNICUS/S1_GRD")
    .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV"))
    .filter(ee.Filter.eq("instrumentMode", "IW"))
    .filterDate("2024-01-01", "2024-06-30")
)
if aoi is not None:
    collection = collection.filterBounds(aoi)

sar_img = collection.mosaic()
if aoi is not None:
    sar_img = sar_img.clip(aoi)

# 2. Display SAR VV Amplitude
sar_vis = {"bands": ["VV"], "min": -25, "max": 0, "palette": ["#000000", "#777777", "#ffffff"]}
Map.addLayer(sar_img, sar_vis, "Sentinel-1 SAR (VV)")

# 3. Detect low-backscatter water threshold (typically < -16 dB)
water_mask = sar_img.select("VV").lt(-16).selfMask()
water_vis = {"palette": ["#0055ff"]}
Map.addLayer(water_mask, water_vis, "Detected Water (SAR < -16dB)")

print("SAR Backscatter Mosaic loaded. Low radar backscatter denotes smooth open water.")
"""
    },
    {
        "id": "dynamic_world_lulc",
        "title": "Dynamic World 10m NRT Land Cover",
        "category": "landcover",
        "mode": "gee",
        "description": "Visualizes Google & WRI Dynamic World 10m deep-learning land cover classifications.",
        "code": """import ee

# 1. Filter Dynamic World collection
dw = (
    ee.ImageCollection("GOOGLE/DYNAMICWORLD/V1")
    .filterDate("2024-01-01", "2024-06-30")
)
if aoi is not None:
    dw = dw.filterBounds(aoi)

# 2. Take mode (most frequent classification)
classification = dw.select("label").reduce(ee.Reducer.mode())
if aoi is not None:
    classification = classification.clip(aoi)

# 3. Dynamic World color palette for 9 land cover classes
dw_vis = {
    "min": 0,
    "max": 8,
    "palette": [
        "#419BDF", # 0: Water
        "#397D49", # 1: Trees
        "#88B053", # 2: Grass
        "#7A87C6", # 3: Flooded vegetation
        "#E49635", # 4: Crops
        "#DFC35A", # 5: Shrub & scrub
        "#C4281B", # 6: Built area
        "#A59B8F", # 7: Bare ground
        "#B39FE1"  # 8: Snow & ice
    ]
}
Map.addLayer(classification, dw_vis, "Dynamic World Land Cover (10m)")
print("Dynamic World 10m Land Cover classification map rendered.")
"""
    },
    {
        "id": "srtm_dem",
        "title": "NASA SRTM 30m Elevation & Slope",
        "category": "elevation",
        "mode": "gee",
        "description": "Computes terrain elevation color ramp and calculates slope angle in degrees.",
        "code": """import ee

# 1. Load NASA SRTM 30m Global Digital Elevation Model
dem = ee.Image("USGS/SRTMGL1_003")
if aoi is not None:
    dem = dem.clip(aoi)

# 2. Elevation Colormap
elev_vis = {
    "bands": ["elevation"],
    "min": 0,
    "max": 4000,
    "palette": ["#006600", "#002200", "#fff700", "#ab7634", "#c4d0ff", "#ffffff"]
}
Map.addLayer(dem, elev_vis, "SRTM Elevation (m)")

# 3. Calculate Slope in degrees
slope = ee.Terrain.slope(dem)
slope_vis = {"min": 0, "max": 45, "palette": ["#ffffff", "#ffcc00", "#ff0000"]}
Map.addLayer(slope, slope_vis, "Terrain Slope (deg)")

if aoi is not None:
    elev_stats = dem.reduceRegion(
        reducer=ee.Reducer.minMax().combine(ee.Reducer.mean(), sharedInputs=True),
        geometry=aoi,
        scale=30,
        maxPixels=1e8
    ).getInfo()
    print("Elevation Stats (m):", elev_stats)
    data["elevation_min"] = elev_stats.get("elevation_min")
    data["elevation_max"] = elev_stats.get("elevation_max")
    data["elevation_mean"] = elev_stats.get("elevation_mean")
"""
    },
    {
        "id": "chirps_rainfall",
        "title": "CHIRPS Precipitation Total & Reducer",
        "category": "climate",
        "mode": "gee",
        "description": "Computes cumulative precipitation (rainfall sum in mm) over the study area for a multi-month period.",
        "code": """import ee

# 1. Filter CHIRPS daily precipitation collection
chirps = (
    ee.ImageCollection("UCSB-CHG/CHIRPS/DAILY")
    .filterDate("2024-01-01", "2024-03-31")
)
if aoi is not None:
    chirps = chirps.filterBounds(aoi)

# 2. Calculate cumulative rainfall sum (mm)
total_precip = chirps.sum()
if aoi is not None:
    total_precip = total_precip.clip(aoi)

precip_vis = {
    "min": 0,
    "max": 300,
    "palette": ["#ffffff", "#e0f3f8", "#abd9e9", "#74add1", "#4575b4", "#313695", "#000080"]
}
Map.addLayer(total_precip, precip_vis, "CHIRPS Total Rainfall (mm)")

if aoi is not None:
    mean_precip = total_precip.reduceRegion(
        reducer=ee.Reducer.mean(),
        geometry=aoi,
        scale=5000,
        maxPixels=1e8
    ).getInfo()
    print("AOI Cumulative Rainfall Mean (mm):", mean_precip)
    data["mean_cumulative_rainfall_mm"] = mean_precip.get("precipitation")
"""
    },
    {
        "id": "local_rasterio_ndvi",
        "title": "Local: Rasterio NDVI Calculation",
        "category": "local",
        "mode": "local",
        "description": "Processes a downloaded multi-band GeoTIFF on your local disk using Rasterio & NumPy to compute NDVI and save to ./data/processed/.",
        "code": """import os
from pathlib import Path
import numpy as np
import rasterio

print("Available downloaded files in local storage:")
for f in local_files[:5]:
    print(f" - {f['name']} ({f['root']})")

# Look for downloaded GeoTIFFs
tif_candidates = [f['absolute_path'] for f in local_files if f['extension'] in ['.tif', '.tiff']]

if not tif_candidates:
    print("No downloaded GeoTIFF found in ./data/downloads or ./data/processed.")
    print("Tip: Harvest a Sentinel-2 or Landsat scene, or specify a direct local path.")
else:
    input_tif = tif_candidates[0]
    print(f"Processing local raster: {input_tif}")

    with rasterio.open(input_tif) as src:
        print(f"Raster Dimensions: {src.width} x {src.height}, Bands: {src.count}, CRS: {src.crs}")
        # If at least 4 bands, assume B4 (Red) is band 3 or 4, B8 (NIR) is band 4 or 8
        red_band_idx = 1
        nir_band_idx = min(src.count, 4)

        red = src.read(red_band_idx).astype(float)
        nir = src.read(nir_band_idx).astype(float)

        # Avoid division by zero
        denom = (nir + red)
        denom[denom == 0] = np.nan
        ndvi = (nir - red) / denom

        # Save output strictly in EPSG:4326 to processed_dir
        out_path = Path(processed_dir) / "local_ndvi_output.tif"
        meta = src.meta.copy()
        meta.update(count=1, dtype=rasterio.float32, nodata=-9999.0)

        with rasterio.open(out_path, "w", **meta) as dst:
            dst.write(ndvi.astype(rasterio.float32), 1)
        if src.crs and src.crs.to_string() != "EPSG:4326":
            from backend.core.processing.scene_stacker import reproject_file_to_crs_task
            reproject_file_to_crs_task(str(out_path), "EPSG:4326")

        print(f"Saved processed NDVI raster to: {out_path}")
        valid_ndvi = ndvi[~np.isnan(ndvi)]
        mean_val = float(np.mean(valid_ndvi)) if valid_ndvi.size else 0.0
        max_val = float(np.max(valid_ndvi)) if valid_ndvi.size else 0.0
        min_val = float(np.min(valid_ndvi)) if valid_ndvi.size else 0.0
        print(f"Computed NDVI Statistics: Mean={mean_val:.3f}, Min={min_val:.3f}, Max={max_val:.3f}")

        data["mean_ndvi"] = round(mean_val, 4)
        data["max_ndvi"] = round(max_val, 4)
        data["min_ndvi"] = round(min_val, 4)

        # Preview layer on the map
        Map.addLayer(str(out_path), name="Processed Local NDVI")
"""
    },
    {
        "id": "gee_aoi_geometric",
        "title": "GEE: Access Drawn / Uploaded AOI (ee.geometric)",
        "category": "optical",
        "mode": "gee",
        "description": "Accesses map-drawn or uploaded AOI coordinates via ee.geometric() and filters/clips Sentinel-2 imagery.",
        "code": """import ee

# Access drawn or uploaded AOI directly via ee.geometric() (or get_aoi_geometry())
if get_aoi_geometry() is None:
    print("Draw a Polygon/Box on the Map or click 'Load AOI Geometry' to upload an AOI first.")
else:
    roi = ee.geometric()
    coords = get_aoi_coords()
    bbox = get_aoi_bbox()  # [west, south, east, north]
    print(f"AOI Type: {roi.getInfo()['type']} | BBox: {bbox}")

    s2 = (
        ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
        .filterBounds(roi)
        .filterDate("2024-01-01", "2024-06-30")
        .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 20))
        .median()
        .clip(roi)
    )

    Map.centerObject(roi, 11)
    Map.addLayer(s2, {"bands": ["B4", "B3", "B2"], "min": 0, "max": 3000}, "Sentinel-2 Clipped to AOI")
    Map.addLayer(roi, {"color": "#2DD4BF"}, "Active AOI Boundary")
    data["aoi_bbox"] = bbox
"""
    },
    {
        "id": "local_aoi_helpers",
        "title": "Local: Prebuilt Drawn / Uploaded AOI GeoJSON Helpers",
        "category": "local",
        "mode": "local",
        "description": "Uses prebuilt get_aoi_geojson(), get_aoi_shape(), get_aoi_bbox(), and get_aoi_gdf() for local file workflows.",
        "code": """# Prebuilt Local Python functions for drawn or uploaded AOIs:
# - get_aoi_geojson() -> full GeoJSON dict
# - get_aoi_geometry(target_crs=None) -> normalized Polygon/MultiPolygon dict
# - get_aoi_coords() -> raw coordinate rings
# - get_aoi_bbox() -> [west, south, east, north]
# - get_aoi_shape(target_crs=None) -> Shapely geometry (auto-reprojects if target_crs passed)
# - get_aoi_gdf(crs="EPSG:4326") -> GeoPandas GeoDataFrame
# - find_rasters_for_aoi() -> lists local GeoTIFFs overlapping the active AOI
# - clip_raster_to_aoi(raster_path) -> clips local GeoTIFF to AOI and saves to processed_dir

aoi_json = get_aoi_geojson()
if aoi_json is None:
    print("No AOI active. Draw a Polygon/Box on the Map or upload an AOI file first.")
else:
    aoi_geom = get_aoi_geometry()
    aoi_poly = get_aoi_shape()
    aoi_bounds = get_aoi_bbox()
    aoi_gdf = get_aoi_gdf()

    print(f"AOI Type: {aoi_geom['type']} | Features in GDF: {len(aoi_gdf)}")
    print(f"AOI Bounding Box (EPSG:4326): {aoi_bounds}")
    data["aoi_type"] = aoi_geom["type"]
    data["aoi_bbox"] = aoi_bounds

    Map.centerObject(aoi_json, 11)
    Map.addLayer(aoi_json, {"color": "#2DD4BF"}, "Drawn / Uploaded AOI")
"""
    },
    {
        "id": "local_clip_aoi",
        "title": "Local: Clip GeoTIFF to Loaded AOI GeoJSON",
        "category": "local",
        "mode": "local",
        "description": "Clips a local downloaded raster overlapping the active AOI using prebuilt find_rasters_for_aoi() & clip_raster_to_aoi().",
        "code": """from pathlib import Path
import rasterio

if get_aoi_geojson() is None:
    print("Warning: No AOI GeoJSON loaded. Please load a GeoJSON or draw an AOI on the map.")
else:
    matching_tifs = find_rasters_for_aoi()
    if not matching_tifs:
        print(f"No local GeoTIFF overlaps the active AOI bbox {get_aoi_bbox()}.")
        print("Draw an AOI over one of your downloaded scenes or harvest imagery for this AOI first.")
    else:
        input_tif = matching_tifs[0]
        print(f"Clipping {Path(input_tif).name} using prebuilt clip_raster_to_aoi()...")

        out_path = clip_raster_to_aoi(input_tif)
        with rasterio.open(out_path) as clipped_src:
            data["clipped_width"] = clipped_src.width
            data["clipped_height"] = clipped_src.height
            data["bands"] = clipped_src.count

        print(f"Clipped raster saved to: {out_path}")
        Map.addLayer(out_path, name=f"Clipped {Path(input_tif).name}")
"""
    }
]


class EarthEngineCatalog:
    """Provides dataset lookup, category filtering, and metadata extraction."""

    def __init__(self):
        self._datasets = {ds.id: ds for ds in CURATED_EE_DATASETS}

    def list_datasets(self, category: Optional[str] = None, query: Optional[str] = None) -> List[EEDatasetSpec]:
        results = list(self._datasets.values())
        if category and category != "all":
            results = [ds for ds in results if ds.category.lower() == category.lower()]
        if query and query.strip():
            q = query.lower().strip()
            results = [
                ds for ds in results
                if q in ds.id.lower() or q in ds.name.lower() or q in ds.description.lower() or q in ds.provider.lower()
            ]
        return results

    def get_dataset(self, dataset_id: str) -> Optional[EEDatasetSpec]:
        return self._datasets.get(dataset_id)

    def get_snippets(self, category: Optional[str] = None, mode: Optional[str] = None) -> List[Dict[str, Any]]:
        snippets = THEMATIC_SNIPPETS
        if category and category != "all":
            snippets = [s for s in snippets if s.get("category") == category]
        if mode:
            snippets = [s for s in snippets if s.get("mode") == mode]
        return snippets

    def get_code_template(self, dataset_id: str) -> str:
        """Generates ready-to-run Python starter code for any dataset in the catalog."""
        ds = self.get_dataset(dataset_id)
        if not ds:
            return f"# Earth Engine Script for {dataset_id}\nimport ee\n\nimage = ee.Image('{dataset_id}')\nif aoi is not None:\n    image = image.clip(aoi)\nMap.addLayer(image, {{}}, '{dataset_id}')\n"

        # Check if matched in thematic snippets
        for snip in THEMATIC_SNIPPETS:
            if ds.id in snip.get("code", ""):
                return snip["code"]

        vis_preset = ds.vis_presets.get(ds.default_vis_mode, {})
        vis_str = json.dumps(vis_preset, indent=4) if vis_preset else "{}"

        if ds.type == "image_collection":
            is_static_collection = (
                "present" not in ds.temporal_range.lower()
                and "2024" not in ds.temporal_range
            )
            date_filter = "" if is_static_collection else '    .filterDate("2024-01-01", "2024-06-30")\n'
            cloud_filter = ""
            if ds.cloud_filter_field:
                cloud_filter = f'    .filter(ee.Filter.lt("{ds.cloud_filter_field}", 20))\n'
            reduce_expr = "collection.first()" if is_static_collection else "collection.median()"

            return f'''import ee

# {ds.name} ({ds.provider})
# Spatial Resolution: {ds.resolution} | Temporal: {ds.temporal_range}

# 1. Load & filter image collection
collection = (
    ee.ImageCollection("{ds.id}")
{date_filter}{cloud_filter})
if aoi is not None:
    collection = collection.filterBounds(aoi)

# 2. Compute composite
image = {reduce_expr}
if aoi is not None:
    image = image.clip(aoi)

# 3. Add to Map
vis_params = {vis_str}
Map.addLayer(image, vis_params, "{ds.name}")

print("Visualized {ds.name} successfully.")
'''
        else:
            return f'''import ee

# {ds.name} ({ds.provider})
# Spatial Resolution: {ds.resolution} | Temporal: {ds.temporal_range}

# 1. Load Image
image = ee.Image("{ds.id}")
if aoi is not None:
    image = image.clip(aoi)

# 2. Add to Map
vis_params = {vis_str}
Map.addLayer(image, vis_params, "{ds.name}")

print("Visualized {ds.name} successfully.")
'''


ee_catalog = EarthEngineCatalog()

