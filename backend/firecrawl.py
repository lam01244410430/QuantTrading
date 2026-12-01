import asyncio
import math

import httpx
from fastapi import HTTPException

from .settings import Settings

SCRAPE_URL = "https://api.firecrawl.dev/v1/scrape"
RETRY_DELAYS = (2, 4, 8)


def _retry_delay(retry_after: str | None, fallback: int) -> float:
    try:
        seconds = float(retry_after) if retry_after is not None else None
    except ValueError:
        seconds = None
    if seconds is not None and math.isfinite(seconds):
        return min(max(seconds, 0.0), 30.0)
    return float(fallback)


async def scrape(client: httpx.AsyncClient, url: str) -> dict[str, str | None]:
    api_key = Settings.from_env().firecrawl_api_key
    if not api_key:
        raise HTTPException(503, detail="firecrawl_unavailable")
    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            response = await client.post(
                SCRAPE_URL,
                headers={"Authorization": f"Bearer {api_key}"},
                json={"url": url, "formats": ["markdown"], "onlyMainContent": True},
                timeout=60.0,
            )
        except httpx.HTTPError:
            raise HTTPException(502, detail="scrape_failed") from None
        if response.status_code == 403:
            raise HTTPException(502, detail="source_blocked")
        if response.status_code == 429 or 500 <= response.status_code < 600:
            if attempt == len(RETRY_DELAYS):
                raise HTTPException(502, detail="scrape_failed")
            await asyncio.sleep(
                _retry_delay(response.headers.get("Retry-After"), RETRY_DELAYS[attempt]),
            )
            continue
        try:
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError):
            raise HTTPException(502, detail="scrape_failed") from None
        break
    if not isinstance(payload, dict) or payload.get("success") is not True:
        raise HTTPException(502, detail="scrape_failed")
    data = payload.get("data")
    markdown = data.get("markdown") if isinstance(data, dict) else None
    if not isinstance(markdown, str) or not markdown.strip():
        raise HTTPException(422, detail="empty_content")
    metadata = data.get("metadata")
    title = metadata.get("title") if isinstance(metadata, dict) else None
    return {"title": title if isinstance(title, str) else None, "markdown": markdown}
