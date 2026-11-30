"""Dynamic GeoServer REST Manager — Raster Coverages & PostGIS Vector Stores.

Automatically stores and publishes harvested rasters (GeoTIFF / COG from any STAC,
Earth Engine, WMS, CDSE, NASA, ISRO, or meteorological source) and PostGIS spatial
tables/views into GeoServer without hardcoding workspaces, layers, CRS, or bounds.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import logging
import math
import re
import shutil
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlparse

import httpx
import rasterio
from rasterio.warp import Resampling, calculate_default_transform, reproject, transform_bounds
from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from backend.app.dependencies.config import settings
from backend.app.models.models import Asset, Dataset, GeoServerPublishedLayer

logger = logging.getLogger("geoharvest.geoserver")


def sanitize_geoserver_identifier(raw: str, prefix: str = "lyr") -> str:
    """Normalize any arbitrary dynamic ID into a valid GeoServer store/layer NCName."""
    cleaned = re.sub(r"[^A-Za-z0-9_\-]+", "_", (raw or "").strip()).strip("_")
    if not cleaned:
        cleaned = prefix
    if cleaned[0].isdigit() or cleaned[0] == "-":
        cleaned = f"{prefix}_{cleaned}"
    return cleaned[:120]


def inspect_raster_metadata(raster_path: Path) -> Dict[str, Any]:
    """Dynamically introspect CRS, WGS84 bounds, dimensions, and bands from any GeoTIFF/COG."""
    with rasterio.open(raster_path) as src:
        crs_str = src.crs.to_string() if src.crs else "EPSG:4326"
        b = src.bounds
        native_bbox = [float(b.left), float(b.bottom), float(b.right), float(b.top)]
        try:
            if src.crs and src.crs.to_epsg() != 4326:
                wgs_bbox = list(transform_bounds(src.crs, "EPSG:4326", b.left, b.bottom, b.right, b.top, densify_pts=21))
            else:
                wgs_bbox = native_bbox
        except Exception:
            wgs_bbox = native_bbox

        bands = []
        for idx in range(1, src.count + 1):
            desc = src.descriptions[idx - 1] if src.descriptions and len(src.descriptions) >= idx else None
            bands.append(desc or f"band_{idx}")

        return {
            "crs": crs_str,
            "native_bbox": native_bbox,
            "wgs84_bbox": [float(x) for x in wgs_bbox],
            "width": int(src.width),
            "height": int(src.height),
            "band_count": int(src.count),
            "band_names": bands,
            "dtype": src.dtypes[0] if src.dtypes else "float32",
            "nodata": src.nodata,
            "file_size": raster_path.stat().st_size,
        }


class GeoServerManager:
    """Manages dynamic storage & OGC layer publication in GeoServer via its REST API."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        public_url: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        default_workspace: Optional[str] = None,
    ) -> None:
        self._base_url_override = base_url
        self._public_url_override = public_url
        self._user_override = username
        self._pass_override = password
        self._ws_override = default_workspace
        self._workspace_lock = asyncio.Lock()
        self._style_lock = asyncio.Lock()
        self._claim_lock = asyncio.Lock()
        self._claimed_coverages: set[str] = set()

    @property
    def rest_url(self) -> str:
        return (self._base_url_override or settings.geoserver_rest_url or settings.geoserver_url).rstrip("/")

    @property
    def wms_url(self) -> str:
        return f"{self.public_url}/wms"

    @property
    def internal_wms_url(self) -> str:
        return f"{self.rest_url}/wms"

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            auth=(settings.geoserver_admin_user, settings.geoserver_admin_password),
            timeout=httpx.Timeout(45.0, connect=5.0),
        )

    @staticmethod
    def _safe_name(value: str) -> str:
        safe = re.sub(r"[^A-Za-z0-9_]+", "_", value).strip("_").lower()
        if not safe or not safe[0].isalpha():
            safe = f"layer_{safe}"
        return safe[:48]

    @property
    def base_url(self) -> str:
        return (self._base_url_override or settings.geoserver_url).rstrip("/")

    @property
    def public_url(self) -> str:
        return (self._public_url_override or settings.geoserver_public_url or self.base_url).rstrip("/")

    @property
    def auth(self) -> tuple[str, str]:
        return (
            self._user_override or settings.geoserver_user,
            self._pass_override or settings.geoserver_password,
        )

    @property
    def default_workspace(self) -> str:
        return sanitize_geoserver_identifier(
            self._ws_override or settings.geoserver_workspace,
            prefix="ws",
        )

    def _wms_endpoint(self, workspace: str) -> str:
        return f"{self.public_url}/{workspace}/wms"

    def _wfs_endpoint(self, workspace: str) -> str:
        return f"{self.public_url}/{workspace}/wfs"

    def _wcs_endpoint(self, workspace: str) -> str:
        return f"{self.public_url}/{workspace}/wcs"

    def check_status_sync(self, timeout: float = 5.0) -> Dict[str, Any]:
        """Check live GeoServer reachability, version, and workspaces."""
        try:
            with httpx.Client(auth=self.auth, timeout=timeout) as client:
                ver_resp = client.get(
                    f"{self.base_url}/rest/about/version.json",
                    headers={"Accept": "application/json"},
                )
                if ver_resp.status_code != 200:
                    return {
                        "online": False,
                        "url": self.base_url,
                        "public_url": self.public_url,
                        "status_code": ver_resp.status_code,
                        "error": f"HTTP {ver_resp.status_code}",
                    }

                ws_resp = client.get(
                    f"{self.base_url}/rest/workspaces.json",
                    headers={"Accept": "application/json"},
                )
                workspaces: List[str] = []
                if ws_resp.status_code == 200:
                    ws_root = ws_resp.json().get("workspaces") or {}
                    if isinstance(ws_root, dict):
                        ws_list = ws_root.get("workspace") or []
                        workspaces = [w["name"] for w in ws_list if isinstance(w, dict) and "name" in w]

                layers_resp = client.get(
                    f"{self.base_url}/rest/layers.json",
                    headers={"Accept": "application/json"},
                )
                layer_count = 0
                if layers_resp.status_code == 200:
                    lyr_root = layers_resp.json().get("layers") or {}
                    if isinstance(lyr_root, dict):
                        layer_count = len(lyr_root.get("layer") or [])

                about = ver_resp.json().get("about", {}).get("resource", [])
                gs_version = next(
                    (r.get("Version") for r in about if isinstance(r, dict) and r.get("@name") == "GeoServer"),
                    "2.x",
                )
                return {
                    "online": True,
                    "version": str(gs_version),
                    "url": self.base_url,
                    "public_url": self.public_url,
                    "default_workspace": self.default_workspace,
                    "auto_publish": settings.geoserver_auto_publish,
                    "workspaces": workspaces,
                    "total_layers_in_geoserver": layer_count,
                }
        except Exception as exc:
            return {
                "online": False,
                "url": self.base_url,
                "public_url": self.public_url,
                "default_workspace": self.default_workspace,
                "auto_publish": settings.geoserver_auto_publish,
                "error": str(exc),
            }

    def ensure_workspace_sync(self, client: httpx.Client, workspace: Optional[str] = None) -> str:
        """Ensure target workspace exists in GeoServer."""
        ws = sanitize_geoserver_identifier(workspace or self.default_workspace, prefix="ws")
        check = client.get(
            f"{self.base_url}/rest/workspaces/{ws}.json",
            headers={"Accept": "application/json"},
        )
        if check.status_code == 200:
            return ws

        resp = client.post(
            f"{self.base_url}/rest/workspaces",
            json={"workspace": {"name": ws}},
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        if resp.status_code not in (200, 201, 409):
            raise RuntimeError(f"Failed to create GeoServer workspace '{ws}': HTTP {resp.status_code} {resp.text}")
        return ws

    def publish_raster_sync(
        self,
        raster_path: Path | str,
        db: Optional[Session] = None,
        workspace: Optional[str] = None,
        store_name: Optional[str] = None,
        layer_name: Optional[str] = None,
        title: Optional[str] = None,
        source_provider: Optional[str] = None,
        collection: Optional[str] = None,
        dataset_id: Optional[str] = None,
        asset_id: Optional[str] = None,
        extra_metadata: Optional[Dict[str, Any]] = None,
        timeout: float = 120.0,
    ) -> Dict[str, Any]:
        """Dynamically upload and publish any GeoTIFF/COG raster into GeoServer."""
        r_path = Path(raster_path).resolve()
        if not r_path.exists():
            raise FileNotFoundError(f"Raster file does not exist: {r_path}")

        raster_meta = inspect_raster_metadata(r_path)
        ws_target = sanitize_geoserver_identifier(workspace or self.default_workspace, prefix="ws")

        base_ident = layer_name or dataset_id or r_path.stem
        if collection and not base_ident.lower().startswith(collection.lower()[:12]):
            base_ident = f"{collection}_{base_ident}"
        lyr_ident = sanitize_geoserver_identifier(base_ident, prefix="cov")
        st_ident = sanitize_geoserver_identifier(store_name or lyr_ident, prefix="store")
        qualified = f"{ws_target}:{lyr_ident}"
        display_title = title or f"{collection or 'Raster'} — {dataset_id or r_path.stem}"

        with httpx.Client(auth=self.auth, timeout=timeout) as client:
            ws = self.ensure_workspace_sync(client, ws_target)
            qualified = f"{ws}:{lyr_ident}"

            upload_url = (
                f"{self.base_url}/rest/workspaces/{ws}/coveragestores/{st_ident}/file.geotiff"
                f"?configure=first&coverageName={lyr_ident}"
            )
            with open(r_path, "rb") as f_bytes:
                put_resp = client.put(
                    upload_url,
                    content=f_bytes.read(),
                    headers={"Content-Type": "image/tiff"},
                )
            if put_resp.status_code not in (200, 201):
                raise RuntimeError(
                    f"GeoServer raster publish failed for '{qualified}': HTTP {put_resp.status_code} {put_resp.text}"
                )

            # Update human-readable title & abstract dynamically
            cov_url = f"{self.base_url}/rest/workspaces/{ws}/coveragestores/{st_ident}/coverages/{lyr_ident}.json"
            client.put(
                cov_url,
                json={
                    "coverage": {
                        "name": lyr_ident,
                        "title": display_title,
                        "enabled": True,
                    }
                },
                headers={"Content-Type": "application/json"},
            )

        wms_url = self._wms_endpoint(ws)
        wcs_url = self._wcs_endpoint(ws)
        record_payload = {
            "id": f"gs_ras_{ws}_{lyr_ident}"[:120],
            "workspace": ws,
            "store_name": st_ident,
            "layer_name": lyr_ident,
            "qualified_name": qualified,
            "title": display_title,
            "layer_type": "raster",
            "source_provider": source_provider,
            "collection": collection,
            "dataset_id": dataset_id,
            "asset_id": asset_id,
            "local_path": str(r_path),
            "postgis_table": None,
            "crs": raster_meta["crs"],
            "bbox": raster_meta["wgs84_bbox"],
            "band_names": raster_meta["band_names"],
            "wms_url": wms_url,
            "wfs_url": None,
            "wcs_url": wcs_url,
            "layer_metadata": {
                **raster_meta,
                **(extra_metadata or {}),
            },
        }

        if db is not None:
            self._persist_published_layer(db, record_payload)

        logger.info("Published raster to GeoServer: %s (%s)", qualified, wms_url)
        return record_payload

    def _resolve_postgis_connection_params(self) -> Dict[str, str]:
        """Extract PostgreSQL connection settings dynamically from active DATABASE_URL / settings."""
        db_url = settings.get_database_url
        if db_url.startswith("postgresql"):
            parsed = urlparse(db_url.replace("+psycopg2", ""))
            host = parsed.hostname or settings.postgres_host
            port = parsed.port or settings.postgres_port
            user = parsed.username or settings.postgres_user
            password = parsed.password or settings.postgres_password
            database = (parsed.path or "").lstrip("/") or settings.postgres_db
        else:
            host = settings.postgres_host
            port = settings.postgres_port
            user = settings.postgres_user
            password = settings.postgres_password
            database = settings.postgres_db

        # If GeoHarvest is running on host (localhost:5433) while GeoServer runs in Docker compose,
        # `db:5432` is GeoServer's internal Docker service name when port == 5433.
        gs_is_local_host = "localhost" in self.base_url or "127.0.0.1" in self.base_url
        if host in ("localhost", "127.0.0.1") and int(port) == 5433 and gs_is_local_host:
            host = "db"
            port = 5432

        return {
            "dbtype": "postgis",
            "host": str(host),
            "port": str(port),
            "database": str(database),
            "schema": "public",
            "user": str(user),
            "passwd": str(password),
            "Expose primary keys": "true",
            "validate connections": "true",
        }

    def ensure_postgis_datastore_sync(
        self,
        client: httpx.Client,
        workspace: Optional[str] = None,
        store_name: Optional[str] = None,
    ) -> tuple[str, str]:
        """Ensure PostGIS vector datastore is configured inside GeoServer."""
        ws = self.ensure_workspace_sync(client, workspace)
        st = sanitize_geoserver_identifier(store_name or settings.geoserver_postgis_store, prefix="pg")

        check = client.get(
            f"{self.base_url}/rest/workspaces/{ws}/datastores/{st}.json",
            headers={"Accept": "application/json"},
        )
        conn_params = self._resolve_postgis_connection_params()
        payload = {
            "dataStore": {
                "name": st,
                "type": "PostGIS",
                "enabled": True,
                "connectionParameters": {
                    "entry": [{"@key": k, "$": v} for k, v in conn_params.items()]
                },
            }
        }
        if check.status_code == 200:
            client.put(
                f"{self.base_url}/rest/workspaces/{ws}/datastores/{st}.json",
                json=payload,
                headers={"Content-Type": "application/json"},
            )
            return ws, st

        resp = client.post(
            f"{self.base_url}/rest/workspaces/{ws}/datastores",
            json=payload,
            headers={"Content-Type": "application/json"},
        )
        if resp.status_code not in (200, 201, 409):
            raise RuntimeError(
                f"Failed to register PostGIS datastore '{ws}:{st}' in GeoServer: HTTP {resp.status_code} {resp.text}"
            )
        return ws, st

    def ensure_postgis_spatial_views(self, db: Session) -> List[str]:
        """Create/refresh PostGIS spatial views for core GeoHarvest GeoJSON tables (`datasets`, `projects`)."""
        if db.get_bind().dialect.name != "postgresql":
            return []

        created_views: List[str] = []
        db.execute(text("CREATE EXTENSION IF NOT EXISTS postgis;"))
        db.execute(
            text(
                """
                CREATE OR REPLACE VIEW vw_harvested_dataset_footprints AS
                SELECT
                    id AS dataset_pk,
                    provider_id,
                    collection,
                    dataset_id,
                    title,
                    platform,
                    sensor,
                    acquisition_date,
                    cloud_cover,
                    resolution,
                    native_crs,
                    ST_SetSRID(ST_GeomFromGeoJSON(geometry::text), 4326)::geometry(Geometry, 4326) AS geom
                FROM datasets
                WHERE geometry IS NOT NULL
                  AND json_typeof(geometry) = 'object'
                  AND (geometry->>'type') IS NOT NULL
                  AND (geometry->>'coordinates') IS NOT NULL;
                """
            )
        )
        created_views.append("vw_harvested_dataset_footprints")

        db.execute(
            text(
                """
                CREATE OR REPLACE VIEW vw_project_aois AS
                SELECT
                    id AS project_id,
                    name,
                    description,
                    created_at,
                    ST_SetSRID(
                        ST_GeomFromGeoJSON(
                            CASE
                                WHEN (aoi->>'type') = 'Feature' THEN (aoi->'geometry')::text
                                ELSE aoi::text
                            END
                        ),
                        4326
                    )::geometry(Geometry, 4326) AS geom
                FROM projects
                WHERE aoi IS NOT NULL
                  AND json_typeof(aoi) = 'object'
                  AND (
                    (aoi->>'coordinates') IS NOT NULL
                    OR ((aoi->'geometry')->>'coordinates') IS NOT NULL
                  );
                """
            )
        )
        created_views.append("vw_project_aois")
        db.commit()
        return created_views

    def publish_postgis_table_sync(
        self,
        table_name: str,
        db: Optional[Session] = None,
        workspace: Optional[str] = None,
        store_name: Optional[str] = None,
        layer_name: Optional[str] = None,
        title: Optional[str] = None,
        srs: str = "EPSG:4326",
        timeout: float = 30.0,
    ) -> Dict[str, Any]:
        """Dynamically publish any PostGIS spatial table or view as a GeoServer WFS/WMS FeatureType."""
        lyr = sanitize_geoserver_identifier(layer_name or table_name, prefix="vec")
        disp_title = title or f"PostGIS Vector — {table_name}"

        with httpx.Client(auth=self.auth, timeout=timeout) as client:
            ws, st = self.ensure_postgis_datastore_sync(client, workspace=workspace, store_name=store_name)
            qualified = f"{ws}:{lyr}"

            ft_check = client.get(
                f"{self.base_url}/rest/workspaces/{ws}/datastores/{st}/featuretypes/{lyr}.json",
                headers={"Accept": "application/json"},
            )
            ft_payload = {
                "featureType": {
                    "name": lyr,
                    "nativeName": table_name,
                    "title": disp_title,
                    "srs": srs,
                    "projectionPolicy": "FORCE_DECLARED",
                    "enabled": True,
                    # Default world bounds so even empty newly-created dynamic tables publish cleanly
                    "nativeBoundingBox": {
                        "minx": -180.0, "maxx": 180.0, "miny": -90.0, "maxy": 90.0, "crs": srs
                    },
                    "latLonBoundingBox": {
                        "minx": -180.0, "maxx": 180.0, "miny": -90.0, "maxy": 90.0, "crs": "EPSG:4326"
                    },
                }
            }

            if ft_check.status_code == 200:
                resp = client.put(
                    f"{self.base_url}/rest/workspaces/{ws}/datastores/{st}/featuretypes/{lyr}.json?recalculate=nativebbox,latlonbbox",
                    json=ft_payload,
                    headers={"Content-Type": "application/json"},
                )
            else:
                resp = client.post(
                    f"{self.base_url}/rest/workspaces/{ws}/datastores/{st}/featuretypes",
                    json=ft_payload,
                    headers={"Content-Type": "application/json"},
                )
                if resp.status_code in (200, 201):
                    # Trigger dynamic bbox recalculation if rows already exist
                    client.put(
                        f"{self.base_url}/rest/workspaces/{ws}/datastores/{st}/featuretypes/{lyr}.json?recalculate=nativebbox,latlonbbox",
                        json={"featureType": {"name": lyr, "enabled": True}},
                        headers={"Content-Type": "application/json"},
                    )

            if resp.status_code not in (200, 201):
                raise RuntimeError(
                    f"Failed to publish PostGIS table '{table_name}' as '{qualified}': HTTP {resp.status_code} {resp.text}"
                )

            # Fetch computed bounding box back from GeoServer
            bbox = [-180.0, -90.0, 180.0, 90.0]
            info_resp = client.get(
                f"{self.base_url}/rest/workspaces/{ws}/datastores/{st}/featuretypes/{lyr}.json",
                headers={"Accept": "application/json"},
            )
            if info_resp.status_code == 200:
                llb = info_resp.json().get("featureType", {}).get("latLonBoundingBox") or {}
                if all(k in llb for k in ("minx", "miny", "maxx", "maxy")):
                    bbox = [float(llb["minx"]), float(llb["miny"]), float(llb["maxx"]), float(llb["maxy"])]

        record_payload = {
            "id": f"gs_vec_{ws}_{lyr}"[:120],
            "workspace": ws,
            "store_name": st,
            "layer_name": lyr,
            "qualified_name": qualified,
            "title": disp_title,
            "layer_type": "vector",
            "source_provider": "postgis",
            "collection": table_name,
            "dataset_id": None,
            "asset_id": None,
            "local_path": None,
            "postgis_table": table_name,
            "crs": srs,
            "bbox": bbox,
            "band_names": [],
            "wms_url": self._wms_endpoint(ws),
            "wfs_url": self._wfs_endpoint(ws),
            "wcs_url": None,
            "layer_metadata": {"postgis_table": table_name},
        }
        if db is not None:
            self._persist_published_layer(db, record_payload)
        logger.info("Published PostGIS vector layer to GeoServer: %s", qualified)
        return record_payload

    def sync_all_to_geoserver_sync(
        self,
        db: Session,
        workspace: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Dynamically discover and publish ALL local/catalog rasters and ALL PostGIS spatial tables."""
        status = self.check_status_sync()
        if not status.get("online"):
            raise RuntimeError(f"GeoServer is unreachable at {self.base_url}: {status.get('error')}")

        published_rasters: List[Dict[str, Any]] = []
        published_vectors: List[Dict[str, Any]] = []
        errors: List[Dict[str, str]] = []
        seen_paths: set[str] = set()

        # 1. Sync all cataloged Datasets / Assets with local GeoTIFFs
        assets = db.query(Asset).filter(Asset.local_path.isnot(None)).all()
        for asset in assets:
            p = Path(asset.local_path)
            if not p.exists() or p.suffix.lower() not in (".tif", ".tiff"):
                continue
            resolved = str(p.resolve())
            if resolved in seen_paths or "_tmp_" in p.name or ".staging" in resolved:
                continue
            seen_paths.add(resolved)
            ds = db.query(Dataset).filter(Dataset.id == asset.dataset_id).first()
            try:
                res = self.publish_raster_sync(
                    raster_path=p,
                    db=db,
                    workspace=workspace,
                    layer_name=f"{ds.collection}_{ds.dataset_id}" if ds else p.stem,
                    title=ds.title if (ds and ds.title) else p.stem,
                    source_provider=ds.provider_id if ds else None,
                    collection=ds.collection if ds else None,
                    dataset_id=ds.id if ds else None,
                    asset_id=asset.id,
                )
                published_rasters.append(res)
            except Exception as exc:
                errors.append({"target": resolved, "error": str(exc)})

        # 2. Scan downloads_dir and processed_dir for any uncataloged GeoTIFFs (e.g. GEE / WMS / Processing exports)
        for scan_root in (settings.downloads_dir, settings.processed_dir):
            if not scan_root.exists():
                continue
            for tif_path in scan_root.rglob("*.tif*"):
                if tif_path.suffix.lower() not in (".tif", ".tiff"):
                    continue
                resolved = str(tif_path.resolve())
                if resolved in seen_paths or "_tmp_" in tif_path.name or ".staging" in resolved:
                    continue
                seen_paths.add(resolved)
                rel_parent = tif_path.parent.name if tif_path.parent != scan_root else "raster"
                try:
                    res = self.publish_raster_sync(
                        raster_path=tif_path,
                        db=db,
                        workspace=workspace,
                        layer_name=f"{rel_parent}_{tif_path.stem}",
                        title=f"{rel_parent} / {tif_path.stem}",
                        collection=rel_parent,
                    )
                    published_rasters.append(res)
                except Exception as exc:
                    errors.append({"target": resolved, "error": str(exc)})

        # 3. Dynamically discover and publish ALL spatial tables & views in PostGIS via geometry_columns
        if db.get_bind().dialect.name == "postgresql":
            try:
                self.ensure_postgis_spatial_views(db)
                spatial_rows = db.execute(
                    text(
                        """
                        SELECT DISTINCT f_table_name, srid
                        FROM public.geometry_columns
                        WHERE f_table_schema = 'public'
                          AND f_table_name NOT IN ('raster_columns', 'raster_overviews')
                        ORDER BY f_table_name;
                        """
                    )
                ).fetchall()
                for tbl_name, srid in spatial_rows:
                    epsg_str = f"EPSG:{srid}" if srid and int(srid) > 0 else "EPSG:4326"
                    try:
                        vres = self.publish_postgis_table_sync(
                            table_name=tbl_name,
                            db=db,
                            workspace=workspace,
                            srs=epsg_str,
                        )
                        published_vectors.append(vres)
                    except Exception as exc:
                        errors.append({"target": f"postgis:{tbl_name}", "error": str(exc)})
            except Exception as exc:
                errors.append({"target": "postgis_discovery", "error": str(exc)})

        return {
            "workspace": sanitize_geoserver_identifier(workspace or self.default_workspace, prefix="ws"),
            "published_raster_count": len(published_rasters),
            "published_vector_count": len(published_vectors),
            "published_rasters": published_rasters,
            "published_vectors": published_vectors,
            "errors": errors,
        }

    def try_auto_publish_raster(
        self,
        raster_path: Path | str,
        db: Optional[Session] = None,
        collection: Optional[str] = None,
        dataset_id: Optional[str] = None,
        asset_id: Optional[str] = None,
        source_provider: Optional[str] = None,
        title: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Best-effort automatic GeoServer publish hook that never aborts core harvest/processing jobs."""
        if not settings.geoserver_auto_publish:
            return None
        try:
            st = self.check_status_sync(timeout=2.5)
            if not st.get("online"):
                logger.debug("GeoServer offline during auto-publish (%s); layer can be synced later.", st.get("error"))
                return None
            return self.publish_raster_sync(
                raster_path=raster_path,
                db=db,
                collection=collection,
                dataset_id=dataset_id,
                asset_id=asset_id,
                source_provider=source_provider,
                title=title,
            )
        except Exception as exc:
            logger.warning("Auto-publish to GeoServer skipped for %s: %s", raster_path, exc)
            return None

    def delete_layer_sync(
        self,
        workspace: str,
        layer_name: str,
        db: Optional[Session] = None,
    ) -> bool:
        """Delete a dynamically published layer and its backing coverage store if applicable."""
        ws = sanitize_geoserver_identifier(workspace, prefix="ws")
        lyr = sanitize_geoserver_identifier(layer_name, prefix="lyr")
        qualified = f"{ws}:{lyr}"

        with httpx.Client(auth=self.auth, timeout=20.0) as client:
            client.delete(f"{self.base_url}/rest/layers/{ws}:{lyr}.json?recurse=true")
            client.delete(f"{self.base_url}/rest/workspaces/{ws}/coveragestores/{lyr}.json?recurse=true")

        if db is not None:
            rec = (
                db.query(GeoServerPublishedLayer)
                .filter(GeoServerPublishedLayer.qualified_name == qualified)
                .first()
            )
            if rec:
                db.delete(rec)
                db.commit()
        return True

    def _persist_published_layer(self, db: Session, payload: Dict[str, Any]) -> None:
        existing = (
            db.query(GeoServerPublishedLayer)
            .filter(GeoServerPublishedLayer.qualified_name == payload["qualified_name"])
            .first()
        )
        if existing:
            for k, v in payload.items():
                if k != "id":
                    setattr(existing, k, v)
        else:
            # Guard foreign keys in case dataset_id/asset_id wasn't persisted yet
            safe_payload = dict(payload)
            if safe_payload.get("dataset_id"):
                if not db.query(Dataset).filter(Dataset.id == safe_payload["dataset_id"]).first():
                    safe_payload["dataset_id"] = None
            if safe_payload.get("asset_id"):
                if not db.query(Asset).filter(Asset.id == safe_payload["asset_id"]).first():
                    safe_payload["asset_id"] = None
            db.add(GeoServerPublishedLayer(**safe_payload))

        if payload.get("dataset_id"):
            ds = db.query(Dataset).filter(Dataset.id == payload["dataset_id"]).first()
            if ds:
                meta = dict(ds.dataset_metadata or {})
                meta["geoserver"] = {
                    "qualified_name": payload["qualified_name"],
                    "workspace": payload["workspace"],
                    "wms_url": payload["wms_url"],
                    "wcs_url": payload["wcs_url"],
                }
                ds.dataset_metadata = meta
                flag_modified(ds, "dataset_metadata")

        db.commit()

    def _server_file_path(self, source: Path) -> str:
        source = source.resolve()
        downloads_root = settings.downloads_dir.resolve()
        try:
            relative = source.relative_to(downloads_root)
            return f"{settings.geoserver_downloads_mount.rstrip('/')}/{relative.as_posix()}"
        except ValueError:
            pass

        settings.geoserver_files_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(str(source).encode("utf-8")).hexdigest()[:12]
        target_name = f"{digest}_{source.name}"
        target_dir = _mirror_dir_on_source_mount(source, settings.geoserver_files_dir.resolve())
        target = target_dir / target_name
        source_stat = source.stat()
        target_stat = target.stat() if target.exists() else None
        if target_stat is None or not source.samefile(target):
            temporary = target.with_name(f".{target_name}.{uuid.uuid4().hex}.tmp")
            try:
                try:
                    temporary.hardlink_to(source)
                except OSError as exc:
                    if exc.errno not in {errno.EXDEV, errno.EPERM, errno.ENOTSUP, errno.EMLINK, errno.EACCES, errno.ENOSYS}:
                        raise
                    if (
                        target_stat is not None
                        and target_stat.st_size == source_stat.st_size
                        and target_stat.st_mtime_ns == source_stat.st_mtime_ns
                    ):
                        return f"{settings.geoserver_external_mount.rstrip('/')}/{target_name}"
                    shutil.copy2(source, temporary)
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
        return f"{settings.geoserver_external_mount.rstrip('/')}/{target_name}"

    async def _ensure_workspace(self, client: httpx.AsyncClient) -> None:
        workspace = quote(settings.geoserver_workspace, safe="")
        async with self._workspace_lock:
            list_resp = await client.get(f"{self.rest_url}/rest/workspaces.json")
            if list_resp.status_code == 200:
                try:
                    ws_items = (list_resp.json().get("workspaces") or {}).get("workspace") or []
                except ValueError:
                    ws_items = []
                if isinstance(ws_items, dict):
                    ws_items = [ws_items]
                if any(isinstance(w, dict) and w.get("name") == settings.geoserver_workspace for w in ws_items):
                    return
                created = await client.post(
                    f"{self.rest_url}/rest/workspaces",
                    json={"workspace": {"name": settings.geoserver_workspace}},
                )
                if created.status_code not in (201, 409):
                    created.raise_for_status()
                return

            url = f"{self.rest_url}/rest/workspaces/{workspace}.json"
            response = await client.get(url)
            if response.status_code == 200:
                return
            if response.status_code != 404:
                response.raise_for_status()
            created = await client.post(
                f"{self.rest_url}/rest/workspaces",
                json={"workspace": {"name": settings.geoserver_workspace}},
            )
            if created.status_code not in (201, 409):
                created.raise_for_status()

    async def _list_workspace_coverages(self, client: httpx.AsyncClient, workspace: str) -> set[str]:
        resp = await client.get(f"{self.rest_url}/rest/workspaces/{workspace}/coverages.json")
        if resp.status_code != 200:
            return set()
        try:
            items = (resp.json().get("coverages") or {}).get("coverage") or []
        except ValueError:
            return set()
        if isinstance(items, dict):
            items = [items]
        return {str(item["name"]) for item in items if isinstance(item, dict) and item.get("name")}

    async def _list_workspace_coverage_stores(self, client: httpx.AsyncClient, workspace: str) -> set[str]:
        resp = await client.get(f"{self.rest_url}/rest/workspaces/{workspace}/coveragestores.json")
        if resp.status_code != 200:
            return set()
        try:
            items = (resp.json().get("coverageStores") or {}).get("coverageStore") or []
        except ValueError:
            return set()
        if isinstance(items, dict):
            items = [items]
        return {str(item["name"]) for item in items if isinstance(item, dict) and item.get("name")}

    @staticmethod
    def _needs_geoserver_reprojection(source: Path) -> bool:
        """Detect projections that GeoServer/WMS cannot read or advertise cleanly without EPSG reprojection."""
        try:
            with rasterio.open(source) as src:
                crs = src.crs
                if crs is None:
                    return False
                epsg = crs.to_epsg()
                # Unnamed/custom projections without an EPSG code (e.g. MODIS Sinusoidal)
                # cause GeoServer WMS GetCapabilities to fail with "Value of attribute CRS was set to null".
                if epsg is None:
                    return True
                if epsg in {6931, 6932, 6933, 3410}:
                    return True
                wkt_lower = crs.to_wkt().lower()
                if "cylindrical equal area" in wkt_lower or "cylindrical_equal_area" in wkt_lower:
                    return True
        except Exception:
            return False
        return False

    async def _resolve_store_layer_name(
        self,
        client: httpx.AsyncClient,
        workspace: str,
        store_name: str,
        fallback_name: str,
    ) -> str:
        cov_url = (
            f"{self.rest_url}/rest/workspaces/{workspace}/coveragestores/"
            f"{quote(store_name, safe='')}/coverages.json"
        )
        cov_resp = await client.get(cov_url)
        if cov_resp.status_code != 200:
            return fallback_name
        try:
            payload = cov_resp.json()
        except ValueError:
            return fallback_name
        raw_coverages = (payload.get("coverages") or {}).get("coverage") or []
        if isinstance(raw_coverages, dict):
            raw_coverages = [raw_coverages]
        if isinstance(raw_coverages, list):
            for item in raw_coverages:
                if isinstance(item, dict) and item.get("name"):
                    return str(item["name"])
        return fallback_name

    def _reproject_for_geoserver(self, source: Path) -> str:
        """Create/reuse a WGS-84 (EPSG:4326) GeoTIFF mirror for CRS projections unsupported by GeoTools."""
        source = source.resolve()
        settings.geoserver_files_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(str(source).encode("utf-8")).hexdigest()[:12]
        target_name = f"{digest}_wgs84_{source.name}"
        target = settings.geoserver_files_dir.resolve() / target_name
        source_stat = source.stat()
        if (
            target.exists()
            and target.stat().st_size > 0
            and target.stat().st_mtime_ns >= source_stat.st_mtime_ns
        ):
            return f"{settings.geoserver_external_mount.rstrip('/')}/{target_name}"

        temporary = target.with_name(f".{target_name}.{uuid.uuid4().hex}.tmp")
        try:
            with rasterio.open(source) as src:
                if src.crs is None:
                    raise ValueError(f"Raster has no CRS metadata: {source.name}")
                dst_crs = "EPSG:4326"
                transform, width, height = calculate_default_transform(
                    src.crs, dst_crs, src.width, src.height, *src.bounds
                )
                profile = src.profile.copy()
                for key in ("blockxsize", "blockysize", "tiled"):
                    profile.pop(key, None)
                profile.update(
                    driver="GTiff",
                    crs=dst_crs,
                    transform=transform,
                    width=width,
                    height=height,
                    compress="deflate",
                )
                if width >= 256 and height >= 256:
                    profile.update(tiled=True, blockxsize=256, blockysize=256)
                is_float = any(str(dt).startswith("float") for dt in src.dtypes)
                resampling = Resampling.bilinear if is_float else Resampling.nearest
                with rasterio.open(temporary, "w", **profile) as dst:
                    for band_idx in range(1, src.count + 1):
                        reproject(
                            source=rasterio.band(src, band_idx),
                            destination=rasterio.band(dst, band_idx),
                            src_transform=src.transform,
                            src_crs=src.crs,
                            dst_transform=transform,
                            dst_crs=dst_crs,
                            resampling=resampling,
                        )
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)

        return f"{settings.geoserver_external_mount.rstrip('/')}/{target_name}"

    async def ingest(self, path: Path) -> Dict[str, Any]:
        """Store any completed download in GeoServer-visible storage and publish GeoTIFFs."""
        source = Path(path).expanduser().resolve()
        if not settings.geoserver_enabled:
            return {"enabled": False, "stored": False, "published": False}
        if ".staging" in source.parts:
            return {"enabled": True, "stored": False, "published": False, "skipped": "staging"}
        if not source.is_file():
            raise FileNotFoundError(f"Downloaded file is unavailable: {source}")

        server_path = await asyncio.to_thread(self._server_file_path, source)
        result: Dict[str, Any] = {
            "enabled": True,
            "stored": True,
            "published": False,
            "server_path": server_path,
            "wms_url": self.wms_url,
        }
        if source.suffix.lower() not in {".tif", ".tiff"}:
            return result

        relative_identity = server_path
        digest = hashlib.sha1(relative_identity.encode("utf-8")).hexdigest()[:8]
        store_name = f"gh_{self._safe_name(source.stem)}_{digest}"
        workspace = quote(settings.geoserver_workspace, safe="")
        store_base = (
            f"{self.rest_url}/rest/workspaces/{workspace}/coveragestores/"
            f"{quote(store_name, safe='')}"
        )
        endpoint = f"{store_base}/external.geotiff?configure=all&recalculate=nativebbox,latlonbbox"
        unique_endpoint = (
            f"{store_base}/external.geotiff"
            f"?configure=first&coverageName={quote(store_name, safe='')}&recalculate=nativebbox,latlonbbox"
        )

        async with self._client() as client:
            await self._ensure_workspace(client)
            publish_path = server_path
            if await asyncio.to_thread(self._needs_geoserver_reprojection, source):
                publish_path = await asyncio.to_thread(self._reproject_for_geoserver, source)
                result["server_path"] = publish_path

            # Proactively choose a non-colliding coverage name BEFORE PUT so GeoServer never logs 500s
            default_coverage_name = Path(publish_path).stem
            async with self._claim_lock:
                existing_stores = await self._list_workspace_coverage_stores(client, workspace)
                existing_coverages = await self._list_workspace_coverages(client, workspace)
                if store_name in existing_stores:
                    existing_cov = await self._resolve_store_layer_name(client, workspace, store_name, "")
                    if existing_cov:
                        self._claimed_coverages.add(existing_cov)
                        target_endpoint = (
                            f"{store_base}/external.geotiff"
                            f"?configure=first&coverageName={quote(existing_cov, safe='')}"
                            "&recalculate=nativebbox,latlonbbox"
                        )
                    elif (
                        default_coverage_name in existing_coverages
                        or default_coverage_name in self._claimed_coverages
                    ):
                        self._claimed_coverages.add(store_name)
                        target_endpoint = unique_endpoint
                    else:
                        self._claimed_coverages.add(default_coverage_name)
                        target_endpoint = endpoint
                elif (
                    default_coverage_name in existing_coverages
                    or default_coverage_name in self._claimed_coverages
                ):
                    self._claimed_coverages.add(store_name)
                    target_endpoint = unique_endpoint
                else:
                    self._claimed_coverages.add(default_coverage_name)
                    target_endpoint = endpoint

            response = await client.put(
                target_endpoint,
                content=publish_path.encode("utf-8"),
                headers={"Content-Type": "text/plain"},
            )

            # Fallback 1: Same filename in another folder collides on auto-configured layer name
            if (
                response.status_code not in (200, 201)
                and "Error auto-configuring coverage" in response.text
            ):
                response = await client.put(
                    unique_endpoint,
                    content=publish_path.encode("utf-8"),
                    headers={"Content-Type": "text/plain"},
                )

            # Fallback 2: GeoTools could not read another exotic CRS not in the proactive allowlist
            if (
                response.status_code not in (200, 201)
                and "Could not acquire reader for coverage" in response.text
            ):
                logger.info(
                    "GeoServer could not read native CRS of %s; publishing cached EPSG:4326 mirror",
                    source.name,
                )
                publish_path = await asyncio.to_thread(self._reproject_for_geoserver, source)
                result["server_path"] = publish_path
                await client.delete(f"{store_base}?recurse=true")
                response = await client.put(
                    endpoint,
                    content=publish_path.encode("utf-8"),
                    headers={"Content-Type": "text/plain"},
                )
                if (
                    response.status_code not in (200, 201)
                    and "Error auto-configuring coverage" in response.text
                ):
                    response = await client.put(
                        unique_endpoint,
                        content=publish_path.encode("utf-8"),
                        headers={"Content-Type": "text/plain"},
                    )

            if response.status_code not in (200, 201):
                raise RuntimeError(
                    f"GeoServer could not publish {source.name} "
                    f"(HTTP {response.status_code}): {response.text[:500]}"
                )
            actual_layer_name = await self._resolve_store_layer_name(
                client, workspace, store_name, Path(publish_path).stem
            )

        qualified_name = f"{settings.geoserver_workspace}:{actual_layer_name}"
        result.update({
            "published": True,
            "store": store_name,
            "layer": qualified_name,
            "layer_name": actual_layer_name,
            "wms_url": self.wms_url,
        })
        return result

    @staticmethod
    def _parse_color_ramp(expression: str) -> list[tuple[float, str, float]]:
        value = expression.strip()
        if value.startswith("[") and value.endswith("]"):
            value = value[1:-1]
        pieces = value.split(":")
        if len(pieces) < 4 or len(pieces) % 2:
            raise ValueError("A color ramp must contain value:color pairs")

        stops: list[tuple[float, str, float]] = []
        previous = -math.inf
        for index in range(0, len(pieces), 2):
            try:
                quantity = float(pieces[index])
            except ValueError as exc:
                raise ValueError("Color ramp values must be numeric") from exc
            color = pieces[index + 1].strip().lstrip("#").upper()
            if not math.isfinite(quantity) or quantity <= previous:
                raise ValueError("Color ramp values must be finite and strictly increasing")
            if not re.fullmatch(r"(?:[0-9A-F]{6}|[0-9A-F]{8})", color):
                raise ValueError("Colors must be 6 or 8 hexadecimal digits (RRGGBB[AA])")
            rgb = color[:6]
            opacity = int(color[6:8], 16) / 255 if len(color) == 8 else 1.0
            stops.append((quantity, f"#{rgb}", opacity))
            previous = quantity
        return stops

    @staticmethod
    def _ramp_sld(stops: list[tuple[float, str, float]]) -> str:
        entries = "".join(
            f'<ColorMapEntry color="{color}" quantity="{quantity:g}" opacity="{opacity:.6g}" />'
            for quantity, color, opacity in stops
        )
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<StyledLayerDescriptor version="1.0.0" '
            'xmlns="http://www.opengis.net/sld" '
            'xmlns:ogc="http://www.opengis.net/ogc" '
            'xmlns:xlink="http://www.w3.org/1999/xlink" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xsi:schemaLocation="http://www.opengis.net/sld '
            'http://schemas.opengis.net/sld/1.0.0/StyledLayerDescriptor.xsd">'
            '<NamedLayer><Name>GeoHarvest raster ramp</Name><UserStyle>'
            '<Title>GeoHarvest raster color ramp</Title><FeatureTypeStyle><Rule>'
            f'<RasterSymbolizer><ColorMap type="ramp">{entries}</ColorMap></RasterSymbolizer>'
            '</Rule></FeatureTypeStyle></UserStyle></NamedLayer></StyledLayerDescriptor>'
        )

    async def ensure_color_ramp(self, expression: str) -> str:
        stops = self._parse_color_ramp(expression)
        canonical = ":".join(f"{q:g}:{c}:{o:.6g}" for q, c, o in stops)
        style_name = f"gh_ramp_{hashlib.sha1(canonical.encode('ascii')).hexdigest()[:12]}"
        async with self._style_lock:
            async with self._client() as client:
                style_url = f"{self.rest_url}/rest/styles/{style_name}.json"
                existing = await client.get(style_url)
                if existing.status_code == 200:
                    return style_name
                if existing.status_code != 404:
                    existing.raise_for_status()
                response = await client.post(
                    f"{self.rest_url}/rest/styles?name={quote(style_name, safe='')}",
                    content=self._ramp_sld(stops).encode("utf-8"),
                    headers={"Content-Type": "application/vnd.ogc.sld+xml"},
                )
                if response.status_code == 409:
                    return style_name
                if response.status_code != 201:
                    raise RuntimeError(
                        f"GeoServer could not create the raster style "
                        f"(HTTP {response.status_code}): {response.text[:500]}"
                    )
        return style_name

    async def status(self) -> Dict[str, Any]:
        if not settings.geoserver_enabled:
            return {
                "enabled": False,
                "available": False,
                "wms_url": self.wms_url,
                "version": "1.3.0",
            }
        async with self._client() as client:
            response = await client.get(
                self.internal_wms_url,
                params={"SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetCapabilities"},
            )
            available = response.status_code == 200 and b"WMS_Capabilities" in response.content
            return {
                "enabled": True,
                "available": available,
                "wms_url": self.wms_url,
                "version": "1.3.0",
                "status_code": response.status_code,
            }

    @staticmethod
    def _clean_display_title(raw_title: str, layer_name: str) -> str:
        """Strip internal mirror hash prefix (e.g. 'ed554c59210c_wgs84_') for cleaner UI labels."""
        candidate = (raw_title or layer_name or "").strip()
        cleaned = re.sub(r"^[0-9a-f]{12}_wgs84_", "", candidate)
        return cleaned or candidate

    @staticmethod
    def _parse_wms_capabilities_bboxes(xml_bytes: bytes, workspace: str) -> Dict[str, Dict[str, Any]]:
        """Extract geographic WGS-84 bounding boxes & titles for layers from WMS GetCapabilities."""
        out: Dict[str, Dict[str, Any]] = {}
        try:
            root = ET.fromstring(xml_bytes)
        except ET.ParseError:
            return out

        def _local(tag: str) -> str:
            return tag.rsplit("}", 1)[-1] if "}" in tag else tag

        prefix = f"{workspace}:"
        for elem in root.iter():
            if _local(elem.tag) != "Layer":
                continue
            name_val = ""
            title_val = ""
            bbox_vals: Optional[List[float]] = None
            for child in elem:
                ctag = _local(child.tag)
                if ctag == "Name" and child.text:
                    name_val = child.text.strip()
                elif ctag == "Title" and child.text:
                    title_val = child.text.strip()
                elif ctag == "EX_GeographicBoundingBox":
                    coords: Dict[str, float] = {}
                    for bchild in child:
                        btag = _local(bchild.tag)
                        if btag in (
                            "westBoundLongitude",
                            "southBoundLatitude",
                            "eastBoundLongitude",
                            "northBoundLatitude",
                        ) and bchild.text:
                            try:
                                coords[btag] = float(bchild.text.strip())
                            except ValueError:
                                pass
                    if len(coords) == 4:
                        w = coords["westBoundLongitude"]
                        s = coords["southBoundLatitude"]
                        e = coords["eastBoundLongitude"]
                        n = coords["northBoundLatitude"]
                        if all(math.isfinite(v) for v in (w, s, e, n)) and w < e and s < n:
                            bbox_vals = [w, s, e, n]
            if not name_val:
                continue
            if ":" in name_val:
                if not name_val.startswith(prefix):
                    continue
                short_name = name_val[len(prefix):]
                qualified = name_val
            else:
                short_name = name_val
                qualified = f"{workspace}:{name_val}"
            if bbox_vals is not None:
                out[short_name] = {
                    "qualified_name": qualified,
                    "title": GeoServerManager._clean_display_title(title_val, short_name),
                    "bbox": bbox_vals,
                }
        return out

    async def layers(self) -> Dict[str, Any]:
        if not settings.geoserver_enabled:
            return {"enabled": False, "workspace": settings.geoserver_workspace, "layers": []}
        ws_name = settings.geoserver_workspace
        async with self._client() as client:
            await self._ensure_workspace(client)
            rest_req = client.get(
                f"{self.rest_url}/rest/workspaces/"
                f"{quote(ws_name, safe='')}/layers.json"
            )
            wms_req = client.get(
                self.internal_wms_url,
                params={"SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetCapabilities"},
            )
            response, caps_resp = await asyncio.gather(rest_req, wms_req, return_exceptions=True)
            if isinstance(response, Exception):
                raise response
            response.raise_for_status()
            payload = response.json()

            cap_meta: Dict[str, Dict[str, Any]] = {}
            if not isinstance(caps_resp, Exception) and caps_resp.status_code == 200:
                cap_meta = self._parse_wms_capabilities_bboxes(caps_resp.content, ws_name)

        raw_layers = (payload.get("layers") or {}).get("layer") or []
        if isinstance(raw_layers, dict):
            raw_layers = [raw_layers]

        enriched: List[Dict[str, Any]] = []
        for item in raw_layers:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            short_name = str(item["name"])
            meta = cap_meta.get(short_name, {})
            enriched.append(
                {
                    "name": short_name,
                    "layer_name": short_name,
                    "qualified_name": meta.get("qualified_name") or f"{ws_name}:{short_name}",
                    "title": meta.get("title") or self._clean_display_title(short_name, short_name),
                    "bbox": meta.get("bbox"),
                    "wms_url": self.wms_url,
                    "href": item.get("href"),
                }
            )
        return {
            "enabled": True,
            "workspace": ws_name,
            "wms_url": self.wms_url,
            "layers": enriched,
        }


def _mirror_dir_on_source_mount(source: Path, directory: Path) -> Path:
    """Find the mirror through the same Docker host-home bind mount as the source."""
    home = Path("/host_home")
    if not source.is_relative_to(home):
        return directory
    try:
        mounts = {}
        for line in Path("/proc/self/mountinfo").read_text().splitlines():
            _, _, device, root, mountpoint, *_ = line.split()
            mountpoint = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), mountpoint)
            if mountpoint in {str(home), str(directory)}:
                root = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), root)
                mounts[Path(mountpoint)] = (device, Path(root))
        if home in mounts and directory in mounts:
            home_device, home_root = mounts[home]
            mirror_device, mirror_root = mounts[directory]
            if home_device == mirror_device and mirror_root.is_relative_to(home_root):
                alias = home / mirror_root.relative_to(home_root)
                if alias.samefile(directory):
                    return alias
    except OSError:
        pass
    return directory


geoserver_manager = GeoServerManager()


async def sync_known_downloads() -> None:
    """Publish existing completed downloads after GeoServer starts in Docker Compose."""
    if not settings.geoserver_enabled:
        return

    from backend.app.dependencies.database import SessionLocal
    from backend.app.models.models import Download, DownloadStatus

    for attempt in range(30):
        try:
            health = await geoserver_manager.status()
            if health.get("available"):
                break
        except Exception as exc:
            logger.debug("Waiting for GeoServer startup (%s/30): %s", attempt + 1, exc)
        if attempt < 29:
            await asyncio.sleep(2)
    else:
        logger.warning("GeoServer did not become available; existing downloads were not published")
        return

    db = SessionLocal()
    try:
        paths = {
            Path(item.destination).expanduser().resolve()
            for item in db.query(Download.destination)
            .filter(Download.status == DownloadStatus.COMPLETED)
            .all()
            if item.destination and ".staging" not in Path(item.destination).parts
        }
    finally:
        db.close()

    if settings.downloads_dir.exists():
        paths.update(
            path.resolve()
            for path in settings.downloads_dir.rglob("*")
            if path.is_file()
            and ".staging" not in path.parts
            and path.suffix.lower() in {".tif", ".tiff"}
        )

    semaphore = asyncio.Semaphore(3)

    async def sync_one(path: Path) -> None:
        if not path.is_file():
            return
        async with semaphore:
            try:
                result = await geoserver_manager.ingest(path)
                if result.get("published"):
                    logger.info("Published existing download to GeoServer: %s", result.get("layer"))
            except Exception as exc:
                logger.warning("Could not sync existing download %s to GeoServer: %s", path, exc)

    await asyncio.gather(*(sync_one(path) for path in sorted(paths)))
