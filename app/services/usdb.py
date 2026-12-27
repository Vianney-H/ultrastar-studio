import re
import urllib.parse
import httpx

USDB_LIST_URL = "https://usdb.animux.de/index.php?link=list"
SONG_LINK_RE = re.compile(
    r'href=["\'](?:\./)?index\.php\?link=detail&(?:amp;)?id=(\d+)["\'][^>]*>([^<]+)<',
    re.IGNORECASE,
)


async def check_usdb(query: str) -> dict[str, object]:
    """Query USDB public listing for matching songs and return a direct search URL."""
    cleaned = re.sub(r"https?://\S+", "", query).strip()
    search_url = f"https://usdb.animux.de/index.php?link=list&interpret={urllib.parse.quote(cleaned)}"
    if not cleaned:
        return {"query": "", "search_url": USDB_LIST_URL, "matches": []}

    matches: list[dict[str, str]] = []
    try:
        async with httpx.AsyncClient(timeout=5.0, follow_redirects=True) as client:
            resp = await client.post(
                USDB_LIST_URL,
                data={"interpret": cleaned, "title": "", "limit": "10"},
            )
            if resp.status_code == 200 and "login" not in str(resp.url).lower():
                seen: set[str] = set()
                for song_id, label in SONG_LINK_RE.findall(resp.text):
                    if song_id in seen:
                        continue
                    seen.add(song_id)
                    matches.append(
                        {
                            "id": song_id,
                            "label": label.strip(),
                            "url": f"https://usdb.animux.de/index.php?link=detail&id={song_id}",
                        }
                    )
                    if len(matches) >= 5:
                        break
    except Exception:
        pass

    return {"query": cleaned, "search_url": search_url, "matches": matches}
