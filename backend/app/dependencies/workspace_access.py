"""Separate the single trusted GeoHarvest workspace from its published map views."""
import base64
import binascii
import hmac
import os
from pathlib import Path
import re
import secrets
from tempfile import NamedTemporaryFile

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from backend.app.dependencies.config import settings


_PUBLIC_API = re.compile(
    r"/api/thematic-maps/shared/[a-zA-Z0-9_-]+"
    r"(?:/point|/tiles/[a-zA-Z0-9_-]+/\d+/\d+/\d+\.png|/export/[a-zA-Z0-9_-]+\.tif)?"
)


_PUBLIC_WORKBENCH = re.compile(
    r"/api/workbench/shared/[a-zA-Z0-9_-]+"
    r"(?:/tables/[a-zA-Z0-9_-]+|/layers/[a-zA-Z0-9_-]+/(?:point|export\.tif|tiles/\d+/\d+/\d+\.png))?"
)


def password_file() -> Path:
    return settings.data_dir / "credentials" / "workspace-password"


def editor_password() -> str:
    configured = settings.editor_password
    if configured:
        return configured.get_secret_value()
    path = password_file()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, mode="w") as pending:
            pending.write(secrets.token_urlsafe(32))
            pending.flush()
            try:
                os.link(pending.name, path)
            except FileExistsError:
                pass
    return path.read_text().strip()


class WorkspaceAccess:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        path = scope["path"]
        if scope.get("method") in ("GET", "HEAD") and (
            path == "/api/health" or _PUBLIC_API.fullmatch(path) or _PUBLIC_WORKBENCH.fullmatch(path)
            or re.fullmatch(r"/maps/[a-zA-Z0-9_-]+/?", path)
            or re.fullmatch(r"/assets/[\w.-]+", path)
        ):
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        try:
            scheme, encoded = headers.get("authorization", "").split(" ", 1)
            raw = base64.b64decode(encoded, validate=True)
            expected = editor_password()
            authorized = bool(expected) and scheme.lower() == "basic" and hmac.compare_digest(
                raw, ("workspace:" + expected).encode()
            )
        except (ValueError, binascii.Error):
            authorized = False
        # A browser must not use cached workspace credentials from another origin.
        origin = headers.get("origin")
        scheme = {"ws": "http", "wss": "https"}.get(scope["scheme"], scope["scheme"])
        same_origin = not origin or origin == f"{scheme}://{headers.get('host')}"
        if authorized and same_origin:
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})
        response = JSONResponse(
            {"detail": "Workspace editor sign-in required."}, status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="GeoHarvest workspace", charset="UTF-8"', "Cache-Control": "no-store"},
        )
        await response(scope, receive, send)
