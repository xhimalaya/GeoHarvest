"""Dynamic Multi-Source Ecosystem Registration & Inspection Router (`/api/sources`)."""

from typing import Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.dependencies.database import get_db
from backend.app.models.models import Provider
from backend.core.sources.base import Capabilities, ConnectionTestResult, Source
from backend.core.sources.connectors.http import HttpConnector
from backend.core.sources.datasets.raster import RasterDatasetAdapter
from backend.core.sources.discovery.stac import StacDiscoveryAdapter
from backend.core.sources.registry import source_registry
from backend.core.sources.transfer.http import HttpTransferAdapter

router = APIRouter(prefix="/api/sources", tags=["sources"])


class RegisterDynamicSourceRequest(BaseModel):
    source_id: str = Field(..., min_length=2, max_length=80)
    name: str
    endpoint_url: str
    protocol_type: str = Field(default="stac", description="stac, wms, wcs, or http")
    default_collection: str = "sentinel-2-l2a"
    collections: List[str] = Field(default_factory=list)
    supports_authentication: bool = False


def _sync_db_providers_into_registry(db: Session) -> None:
    """Dynamically hydrate any user-registered sources from the Provider DB table."""
    rows = db.query(Provider).filter(Provider.enabled.is_(True)).all()
    for row in rows:
        if source_registry.get(row.provider_id) is not None:
            continue
        cfg = dict(row.configuration or {})
        ep_url = cfg.get("endpoint_url")
        if not ep_url:
            continue
        colls = list(cfg.get("collections") or [])
        default_coll = cfg.get("default_collection") or (colls[0] if colls else "custom")
        source_registry.register(
            Source(
                source_id=row.provider_id,
                name=row.name,
                connector=HttpConnector(ep_url),
                discovery=StacDiscoveryAdapter(ep_url, default_collection=default_coll),
                dataset=RasterDatasetAdapter(),
                transfer=HttpTransferAdapter(),
                capabilities=Capabilities(
                    supports_spatial_filter=True,
                    supports_temporal_filter=True,
                    supports_range_request=True,
                    supports_authentication=bool(row.authenticated),
                    protocols=[cfg.get("protocol_type", row.type or "https")],
                    collections=colls,
                ),
            )
        )


@router.get("")
async def list_sources(db: Session = Depends(get_db)):
    _sync_db_providers_into_registry(db)
    sources = source_registry.list_sources()
    return [
        {
            "id": s.source_id,
            "name": s.name,
            "capabilities": s.capabilities.model_dump(),
        }
        for s in sources
    ]


@router.post("")
async def register_dynamic_source(
    req: RegisterDynamicSourceRequest,
    db: Session = Depends(get_db),
) -> Dict[str, object]:
    """Dynamically register a new external STAC / OGC / HTTP data source at runtime."""
    if not req.endpoint_url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="endpoint_url must start with http:// or https://")

    colls = req.collections or [req.default_collection]
    src = Source(
        source_id=req.source_id,
        name=req.name,
        connector=HttpConnector(req.endpoint_url),
        discovery=StacDiscoveryAdapter(req.endpoint_url, default_collection=req.default_collection),
        dataset=RasterDatasetAdapter(),
        transfer=HttpTransferAdapter(),
        capabilities=Capabilities(
            supports_spatial_filter=True,
            supports_temporal_filter=True,
            supports_range_request=True,
            supports_authentication=req.supports_authentication,
            protocols=[req.protocol_type],
            collections=colls,
        ),
    )
    source_registry.register(src)

    existing = db.query(Provider).filter(Provider.provider_id == req.source_id).first()
    cfg = {
        "endpoint_url": req.endpoint_url,
        "protocol_type": req.protocol_type,
        "default_collection": req.default_collection,
        "collections": colls,
    }
    if existing:
        existing.name = req.name
        existing.type = req.protocol_type
        existing.enabled = True
        existing.configuration = cfg
    else:
        db.add(
            Provider(
                id=f"prov_{req.source_id}",
                provider_id=req.source_id,
                name=req.name,
                type=req.protocol_type,
                enabled=True,
                authenticated=not req.supports_authentication,
                configuration=cfg,
            )
        )
    db.commit()
    return {
        "status": "registered",
        "id": src.source_id,
        "name": src.name,
        "capabilities": src.capabilities.model_dump(),
    }


@router.delete("/{source_id}")
async def delete_dynamic_source(source_id: str, db: Session = Depends(get_db)) -> Dict[str, object]:
    row = db.query(Provider).filter(Provider.provider_id == source_id).first()
    if row:
        row.enabled = False
        db.commit()
    source_registry._sources.pop(source_id, None)
    return {"deleted": True, "source_id": source_id}


@router.post("/{source_id}/test", response_model=ConnectionTestResult)
async def test_source(source_id: str, db: Session = Depends(get_db)):
    _sync_db_providers_into_registry(db)
    return await source_registry.test_source_connection(source_id)
