import difflib
import re
from pathlib import Path

import httpx

from app.services.library import _find_song_dir, sanitize_folder_name

DEEZER_SEARCH_URL = "https://api.deezer.com/search"
ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
HEADER_RE = re.compile(r"^#([A-Z0-9_]+):(.*)$")


def _norm(value: str) -> str:
    cleaned = re.sub(r"[^\w\s]", " ", (value or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _similar(a: str, b: str) -> float:
    na = _norm(a)
    nb = _norm(b)
    if not na or not nb:
        return 0.0
    if len(na) >= 4 and na in nb:
        return max(0.85, difflib.SequenceMatcher(None, na, nb).ratio())
    if len(nb) >= 4 and nb in na:
        return max(0.85, difflib.SequenceMatcher(None, na, nb).ratio())
    return difflib.SequenceMatcher(None, na, nb).ratio()


def fetch_square_cover(artist: str, title: str) -> bytes | None:
    """Fetch an official HD square album cover via Deezer or iTunes Search API."""
    clean_artist = artist.strip()
    clean_title = title.strip()
    if not clean_title:
        return None
    has_artist = bool(clean_artist and clean_artist.lower() != "artiste inconnu")

    # Source 1: Deezer public API
    try:
        query = f'artist:"{clean_artist}" track:"{clean_title}"' if has_artist else clean_title
        resp = httpx.get(DEEZER_SEARCH_URL, params={"q": query, "limit": "5"}, timeout=6.0)
        if resp.status_code == 200:
            for item in (resp.json().get("data") or []):
                cand_artist = (item.get("artist") or {}).get("name") or ""
                cand_title = item.get("title") or ""
                if has_artist and _similar(clean_artist, cand_artist) < 0.55:
                    continue
                if _similar(clean_title, cand_title) < 0.55:
                    continue
                album = item.get("album") or {}
                img_url = album.get("cover_xl") or album.get("cover_big")
                if not img_url:
                    continue
                img_resp = httpx.get(img_url, timeout=6.0)
                if img_resp.status_code == 200 and len(img_resp.content) > 2048:
                    return img_resp.content
    except Exception:
        pass

    # Source 2: iTunes Search API
    try:
        term = f"{clean_artist} {clean_title}".strip() if has_artist else clean_title
        resp = httpx.get(
            ITUNES_SEARCH_URL,
            params={"term": term, "entity": "song", "limit": "5"},
            timeout=6.0,
        )
        if resp.status_code == 200:
            for item in (resp.json().get("results") or []):
                cand_artist = item.get("artistName") or ""
                cand_title = item.get("trackName") or ""
                if has_artist and _similar(clean_artist, cand_artist) < 0.55:
                    continue
                if _similar(clean_title, cand_title) < 0.55:
                    continue
                art_url = (item.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")
                if not art_url:
                    continue
                img_resp = httpx.get(art_url, timeout=6.0)
                if img_resp.status_code == 200 and len(img_resp.content) > 2048:
                    return img_resp.content
    except Exception:
        pass

    return None


def apply_official_cover(song_dir: Path, artist: str, title: str) -> str | None:
    """Download and save an official square cover in song_dir and update #COVER in its .txt."""
    img_bytes = fetch_square_cover(artist, title)
    if not img_bytes:
        return None

    target_dir = _find_song_dir(song_dir)
    txt_files = sorted(target_dir.glob("*.txt"))
    txt_path = txt_files[0] if txt_files else None
    basename = txt_path.stem if txt_path else sanitize_folder_name(f"{artist} - {title}".strip(" -"))
    cover_name = f"{basename} [CO].jpg"
    (target_dir / cover_name).write_bytes(img_bytes)

    if txt_path:
        lines = txt_path.read_text(encoding="utf-8", errors="replace").splitlines()
        out: list[str] = []
        updated = False
        inserted = False
        for line in lines:
            m = HEADER_RE.match(line.strip())
            if m and m.group(1).upper() == "COVER":
                out.append(f"#COVER:{cover_name}")
                updated = True
                continue
            if not updated and not inserted and line.strip() and not line.strip().startswith("#"):
                out.append(f"#COVER:{cover_name}")
                updated = True
                inserted = True
            out.append(line)
        if not updated:
            out.insert(0, f"#COVER:{cover_name}")
        txt_path.write_text("\n".join(out) + "\n", encoding="utf-8")

    return cover_name
