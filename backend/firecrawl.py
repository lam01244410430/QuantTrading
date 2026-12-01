import httpx
from fastapi import HTTPException

from .settings import Settings

SCRAPE_URL = "https://api.firecrawl.dev/v1/scrape"


async def scrape(client: httpx.AsyncClient, url: str) -> dict[str, str | None]:
    api_key = Settings.from_env().firecrawl_api_key
    if not api_key:
        raise HTTPException(503, detail="firecrawl_unavailable")
    try:
        response = await client.post(
            SCRAPE_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            json={"url": url, "formats": ["markdown"], "onlyMainContent": True},
            timeout=60.0,
        )
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, detail="scrape_failed") from None
    if not isinstance(payload, dict) or payload.get("success") is not True:
        raise HTTPException(502, detail="scrape_failed")
    data = payload.get("data")
    markdown = data.get("markdown") if isinstance(data, dict) else None
    if not isinstance(markdown, str) or not markdown.strip():
        raise HTTPException(422, detail="empty_content")
    metadata = data.get("metadata")
    title = metadata.get("title") if isinstance(metadata, dict) else None
    return {"title": title if isinstance(title, str) else None, "markdown": markdown}
