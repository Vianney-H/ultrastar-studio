import re
import httpx

LRCLIB_SEARCH_URL = "https://lrclib.net/api/search"
TIMESTAMP_RE = re.compile(r"\[\d+:\d+(?:\.\d+)?\]\s*")


def fetch_reference_lyrics(artist: str, title: str) -> str | None:
    """Fetch official plain lyrics from LRCLIB (free, no API key required)."""
    clean_artist = artist.strip()
    clean_title = title.strip()
    if not clean_title:
        return None

    params: dict[str, str] = {"track_name": clean_title}
    if clean_artist and clean_artist.lower() != "artiste inconnu":
        params["artist_name"] = clean_artist

    try:
        resp = httpx.get(LRCLIB_SEARCH_URL, params=params, timeout=8.0)
        if resp.status_code != 200:
            return None
        items = resp.json()
        if not items and clean_artist:
            resp = httpx.get(
                LRCLIB_SEARCH_URL,
                params={"q": f"{clean_artist} {clean_title}"},
                timeout=8.0,
            )
            items = resp.json() if resp.status_code == 200 else []
        for item in items:
            plain = (item.get("plainLyrics") or "").strip()
            if plain:
                return plain
            synced = (item.get("syncedLyrics") or "").strip()
            if synced:
                return TIMESTAMP_RE.sub("", synced).strip()
    except Exception:
        return None
    return None
