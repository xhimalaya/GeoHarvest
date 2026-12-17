"""Read a polygon shapefile with its index, attributes and coordinate system."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import pyogrio
from shapely.geometry import mapping


MAX_BYTES = 32 * 1024 * 1024
EXTENSIONS = {".shp", ".shx", ".dbf", ".prj", ".cpg"}


def read_shapefile(parts: dict[str, bytes], zipped: bool, strict_polygon: bool = False) -> dict:
    if zipped:
        with ZipFile(BytesIO(next(iter(parts.values())))) as archive:
            entries = [e for e in archive.infolist() if not e.is_dir() and "__MACOSX" not in Path(e.filename).parts
                       and Path(e.filename).suffix.lower() in EXTENSIONS]
            if sum(e.file_size for e in entries) > MAX_BYTES:
                raise ValueError("The unpacked shapefile exceeds 32 MB.")
            parts = {e.filename: archive.read(e) for e in entries}
    stems = [Path(name).with_suffix("").as_posix().casefold() for name in parts if name.lower().endswith(".shp")]
    if len(stems) != 1:
        raise ValueError("Select one polygon shapefile and its matching .shx, .dbf and .prj files.")
    components = {Path(name).suffix.lower(): data for name, data in parts.items()
                  if Path(name).with_suffix("").as_posix().casefold() == stems[0]}
    missing = {".shx", ".dbf", ".prj"} - components.keys()
    if missing:
        raise ValueError(f"Missing shapefile components: {', '.join(sorted(missing))}.")
    with TemporaryDirectory() as directory:
        base = Path(directory) / "aoi"
        for extension in EXTENSIONS & components.keys():
            base.with_suffix(extension).write_bytes(components[extension])
        frame = pyogrio.read_dataframe(base.with_suffix(".shp"), columns=[])
        if frame.crs is None:
            raise ValueError("The .prj file must specify the shapefile coordinate system.")
        shapes = frame.to_crs(4326).geometry.dropna()
        if shapes.empty or not shapes.geom_type.isin(["Polygon", "MultiPolygon"]).all():
            raise ValueError("Choose a polygon or multipolygon shapefile.")
        if strict_polygon and not shapes.is_valid.all():
            raise ValueError("The shapefile contains an invalid polygon.")
        return mapping(shapes.make_valid().union_all())
