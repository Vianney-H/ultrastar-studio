import asyncio
from typing import Any
import yt_dlp

from app.models import YouTubeSearchResult


def _search_sync(query: str, max_results: int = 5) -> list[YouTubeSearchResult]:
    """Run yt-dlp metadata search synchronously without downloading media."""
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": True,
    }
    is_url = query.startswith("http://") or query.startswith("https://")
    target = query if is_url else f"ytsearch{max_results}:{query}"

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(target, download=False)

    entries = [info] if is_url else (info.get("entries") or [])
    results: list[YouTubeSearchResult] = []
    for entry in entries:
        if not entry:
            continue
        vid_id = entry.get("id") or ""
        url = entry.get("webpage_url") or entry.get("url") or f"https://www.youtube.com/watch?v={vid_id}"
        if not url.startswith("http"):
            url = f"https://www.youtube.com/watch?v={vid_id}"
        thumb = entry.get("thumbnail")
        if not thumb and entry.get("thumbnails"):
            thumb = entry["thumbnails"][-1].get("url")
        duration = entry.get("duration")
        results.append(
            YouTubeSearchResult(
                id=vid_id,
                title=entry.get("title") or "Sans titre",
                channel=entry.get("uploader") or entry.get("channel"),
                duration_seconds=int(duration) if duration is not None else None,
                thumbnail=thumb,
                url=url,
            )
        )
    return results


async def search_youtube(query: str, max_results: int = 5) -> list[YouTubeSearchResult]:
    """Search YouTube asynchronously using a worker thread."""
    return await asyncio.to_thread(_search_sync, query, max_results)


def search_youtube_sync(query: str, max_results: int = 5) -> list[YouTubeSearchResult]:
    """Search YouTube synchronously for worker threads."""
    return _search_sync(query, max_results)
