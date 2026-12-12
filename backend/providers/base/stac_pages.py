from urllib.parse import urljoin, urlsplit

import httpx


class CataloguePaginationError(ValueError):
    """A search started successfully but its continuation could not be completed."""


async def search_pages(client: httpx.AsyncClient, url: str, payload: dict, headers: dict) -> list[dict]:
    """Follow a STAC ItemCollection's GET or POST continuations up to the requested limit."""
    limit = payload["limit"]
    initial_body = {**payload, "limit": 100 if limit is None else min(limit, 100)}
    origin = urlsplit(url)
    method, body = "POST", initial_body
    seen_requests = set()
    features = {}
    while True:
        request_key = (method, url, repr(body))
        if request_key in seen_requests:
            raise CataloguePaginationError("Catalogue returned a repeated pagination link")
        seen_requests.add(request_key)
        try:
            response = await client.request(method, url, json=body, headers=headers)
            response.raise_for_status()
            page = response.json()
            page_features = page["features"]
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            if len(seen_requests) == 1:
                raise
            raise CataloguePaginationError("Could not retrieve the next page of scenes. Retry the search.") from exc
        for feature in page_features:
            features.setdefault(feature["id"], feature)
            if len(features) == limit:
                return list(features.values())
        link = next((link for link in page.get("links", []) if link.get("rel") == "next"), None)
        if not link:
            return list(features.values())
        url = urljoin(str(response.url), link["href"])
        target = urlsplit(url)
        if (target.scheme, target.netloc) != (origin.scheme, origin.netloc):
            raise CataloguePaginationError("Catalogue returned a pagination link on a different origin")
        method = link.get("method", "GET").upper()
        if method not in {"GET", "POST"}:
            raise CataloguePaginationError("Unsupported catalogue pagination method")
        body = None
        if method == "POST":
            body = link.get("body", {})
            if link.get("merge"):
                body = {**initial_body, **body}
