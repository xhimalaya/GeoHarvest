"""Dynamic GeoServer REST Manager — Raster Coverages & PostGIS Vector Stores.

Automatically stores and publishes harvested rasters (GeoTIFF / COG from any STAC,
Earth Engine, WMS, CDSE, NASA, ISRO, or meteorological source) and PostGIS spatial
tables/views into GeoServer without hardcoding workspaces, layers, CRS, or bounds.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import httpx
import rasterio
from rasterio.warp import transform_bounds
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


geoserver_manager = GeoServerManager()
