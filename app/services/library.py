import json
import re
import shutil
import time
from pathlib import Path

from app.config import settings
from app.models import LibrarySong

HEADER_PATTERN = re.compile(r"^#([A-Z0-9_]+):(.*)$")
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

_library_cache: dict[str, object] = {
    "path": None,
    "ts": 0.0,
    "songs": [],
}
CACHE_TTL_SECONDS = 3600.0


def invalidate_library_cache() -> None:
    _library_cache["ts"] = 0.0


def query_library_page(
    q: str = "",
    offset: int = 0,
    limit: int = 48,
    issues_only: bool = False,
    ai_only: bool = False,
    low_score_only: bool = False,
    force_refresh: bool = False,
) -> dict[str, object]:
    """Return a filtered, paginated slice of the cached UltraStar library."""
    songs = list_library_songs(force_refresh=force_refresh)
    needle = q.strip().lower()
    filtered = songs
    if issues_only:
        filtered = [s for s in filtered if s.issues]
    if ai_only:
        filtered = [s for s in filtered if s.ai_generated]
    if low_score_only:
        filtered = [
            s
            for s in filtered
            if s.ai_generated and s.review_score is not None and s.review_score < 8
        ]
    if needle:
        filtered = [
            s
            for s in filtered
            if needle in f"{s.artist} {s.title} {s.language or ''} {'ia' if s.ai_generated else ''}".lower()
        ]
    total = len(filtered)
    issues_count = sum(1 for s in songs if s.issues)
    ai_count = sum(1 for s in songs if s.ai_generated)
    low_score_count = sum(
        1 for s in songs if s.ai_generated and s.review_score is not None and s.review_score < 8
    )
    slice_items = filtered[offset : offset + limit]
    return {
        "total_all": len(songs),
        "issues_count": issues_count,
        "ai_count": ai_count,
        "low_score_count": low_score_count,
        "total": total,
        "offset": offset,
        "items": slice_items,
    }


def sanitize_folder_name(name: str) -> str:
    """Make a filesystem-safe folder name."""
    cleaned = re.sub(r'[<>:"/\\|?*]+', "", name).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:100] or "Untitled Song"


def parse_ultrastar_headers(txt_path: Path) -> dict[str, str]:
    """Parse #KEY:VALUE headers from an UltraStar .txt file."""
    headers: dict[str, str] = {}
    try:
        with txt_path.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                stripped = line.strip()
                if not stripped.startswith("#"):
                    if stripped:
                        break
                    continue
                match = HEADER_PATTERN.match(stripped)
                if match:
                    headers[match.group(1).upper()] = match.group(2).strip()
    except OSError:
        pass
    return headers


def _find_song_dir(root: Path) -> Path:
    """UltraSinger sometimes nests output in a subfolder; locate the folder containing .txt."""
    if any(root.glob("*.txt")):
        return root
    for child in sorted(root.iterdir()):
        if child.is_dir() and not child.name.startswith(("_", ".")) and any(child.glob("*.txt")):
            return child
    return root


def _pick_cover_file(entry: Path, files: list[str], headers: dict[str, str]) -> str | None:
    cover = headers.get("COVER")
    if cover and (entry / cover).is_file():
        return cover
    for pattern in ("[co]", "cover", "folder"):
        for f in files:
            p = Path(f)
            if p.suffix.lower() in IMAGE_EXTS and pattern in p.stem.lower():
                return f
    return next((f for f in files if Path(f).suffix.lower() in IMAGE_EXTS), None)


def list_library_songs(
    library_dir: Path | None = None,
    force_refresh: bool = False,
) -> list[LibrarySong]:
    """Scan the UltraStar library directory with an in-memory TTL cache."""
    base = library_dir or settings.library_dir
    now = time.monotonic()
    if (
        not force_refresh
        and library_dir is None
        and _library_cache["path"] == base
        and (now - float(_library_cache["ts"])) < CACHE_TTL_SECONDS
    ):
        return list(_library_cache["songs"])  # type: ignore[arg-type]

    base.mkdir(parents=True, exist_ok=True)
    songs: list[LibrarySong] = []

    for entry in sorted(base.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir():
            continue
        files = sorted(f.name for f in entry.iterdir() if f.is_file())
        txt_files = [f for f in entry.iterdir() if f.is_file() and f.suffix.lower() == ".txt"]
        headers = parse_ultrastar_headers(txt_files[0]) if txt_files else {}

        audio_file = headers.get("MP3")
        if not audio_file or not (entry / audio_file).exists():
            audio_file = next(
                (f for f in files if Path(f).suffix.lower() in {".mp3", ".ogg", ".wav", ".m4a"}),
                None,
            )

        video_file = headers.get("VIDEO")
        if not video_file or not (entry / video_file).exists():
            video_file = next(
                (f for f in files if Path(f).suffix.lower() in {".mp4", ".webm", ".mkv"}),
                None,
            )

        cover_file = _pick_cover_file(entry, files, headers)
        comment = headers.get("COMMENT")
        creator = headers.get("CREATOR") or ""
        ai_marker = f"{comment or ''} {creator}".lower()
        ai_generated = any(
            k in ai_marker for k in ("ultrastar studio", "ultrasinger", "généré par ia", "ai generated")
        )

        issues: list[str] = []
        if not txt_files:
            issues.append("missing_txt")
        if headers.get("MP3") and not (entry / headers["MP3"]).exists():
            issues.append("broken_mp3_ref")
        if not audio_file:
            issues.append("missing_audio")
        if headers.get("VIDEO") and not (entry / headers["VIDEO"]).exists():
            issues.append("broken_video_ref")
        if not cover_file:
            issues.append("missing_cover")

        review_score: int | None = None
        used_reference_lyrics: bool | None = None
        review_path = entry / "review.json"
        if review_path.is_file():
            try:
                rev = json.loads(review_path.read_text(encoding="utf-8"))
                if isinstance(rev, dict):
                    raw_score = rev.get("score")
                    if isinstance(raw_score, (int, float)):
                        review_score = int(round(raw_score))
                    if "used_reference_lyrics" in rev:
                        used_reference_lyrics = bool(rev.get("used_reference_lyrics"))
            except (OSError, ValueError):
                pass

        songs.append(
            LibrarySong(
                folder_name=entry.name,
                title=headers.get("TITLE") or entry.name,
                artist=headers.get("ARTIST") or "Artiste inconnu",
                language=headers.get("LANGUAGE"),
                bpm=headers.get("BPM"),
                year=headers.get("YEAR"),
                genre=headers.get("GENRE"),
                gap=headers.get("GAP"),
                comment=comment,
                ai_generated=ai_generated,
                review_score=review_score,
                used_reference_lyrics=used_reference_lyrics,
                issues=issues,
                txt_file=txt_files[0].name if txt_files else None,
                audio_file=audio_file,
                video_file=video_file,
                cover_file=cover_file,
                files=files,
            )
        )

    if library_dir is None:
        _library_cache["path"] = base
        _library_cache["ts"] = time.monotonic()
        _library_cache["songs"] = songs
    return songs


def promote_staging_to_library(
    staging_folder: Path,
    target_name: str,
    library_dir: Path | None = None,
    overwrite: bool = False,
) -> Path:
    """Move a completed song package from staging into the main UltraStar library."""
    base = library_dir or settings.library_dir
    base.mkdir(parents=True, exist_ok=True)

    source_dir = _find_song_dir(staging_folder)
    safe_name = sanitize_folder_name(target_name)
    dest = base / safe_name
    if not overwrite:
        counter = 2
        while dest.exists():
            dest = base / f"{safe_name} ({counter})"
            counter += 1

    dest.mkdir(parents=True, exist_ok=True)
    skip_names = {"status.json", "process.log", "cache", "_prefetch", "_local_input", ".reference_lyrics.json"}
    for item in source_dir.iterdir():
        if item.name in skip_names:
            continue
        shutil.move(str(item), str(dest / item.name))

    # Preserve review.json if it lives at staging_folder root while song files were nested
    root_review = staging_folder / "review.json"
    if source_dir != staging_folder and root_review.is_file():
        shutil.move(str(root_review), str(dest / "review.json"))

    for txt_file in dest.glob("*.txt"):
        _ensure_ai_tag(txt_file)

    shutil.rmtree(staging_folder, ignore_errors=True)
    invalidate_library_cache()
    return dest


def _ensure_ai_tag(txt_path: Path) -> None:
    """Tag generated UltraStar .txt files with #COMMENT / #CREATOR headers."""
    try:
        lines = txt_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return

    has_comment = any(l.upper().startswith("#COMMENT:") for l in lines)
    has_creator = any(l.upper().startswith("#CREATOR:") for l in lines)
    new_lines: list[str] = []
    inserted = False

    for line in lines:
        if not inserted and line.strip() and not line.strip().startswith("#"):
            if not has_comment:
                new_lines.append("#COMMENT:Généré par IA (UltraStar Studio)")
                has_comment = True
            if not has_creator:
                new_lines.append("#CREATOR:UltraStar Studio (IA)")
                has_creator = True
            inserted = True
        if line.upper().startswith("#COMMENT:") and "ia" not in line.lower():
            line = f"{line} | Généré par IA (UltraStar Studio)"
        new_lines.append(line)

    if not inserted:
        if not has_comment:
            new_lines.append("#COMMENT:Généré par IA (UltraStar Studio)")
        if not has_creator:
            new_lines.append("#CREATOR:UltraStar Studio (IA)")

    txt_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def update_library_song_metadata(
    song_dir: Path,
    title: str | None = None,
    artist: str | None = None,
    language: str | None = None,
) -> None:
    """Update #TITLE, #ARTIST, and #LANGUAGE headers in the song's .txt file."""
    txt_files = [f for f in song_dir.iterdir() if f.is_file() and f.suffix.lower() == ".txt"]
    if not txt_files:
        raise FileNotFoundError("Aucun fichier .txt trouvé dans ce dossier")

    updates: dict[str, str] = {}
    if title is not None and title.strip():
        updates["TITLE"] = title.strip()
    if artist is not None and artist.strip():
        updates["ARTIST"] = artist.strip()
    if language is not None:
        updates["LANGUAGE"] = language.strip()

    if not updates:
        return

    txt_path = txt_files[0]
    lines = txt_path.read_text(encoding="utf-8", errors="replace").splitlines()
    seen: set[str] = set()
    out: list[str] = []
    inserted = False

    for line in lines:
        m = HEADER_PATTERN.match(line.strip())
        if m:
            key = m.group(1).upper()
            if key in updates:
                out.append(f"#{key}:{updates[key]}")
                seen.add(key)
                continue
        elif not inserted and line.strip() and not line.strip().startswith("#"):
            for k, v in updates.items():
                if k not in seen and v:
                    out.append(f"#{k}:{v}")
                    seen.add(k)
            inserted = True
        out.append(line)

    if not inserted:
        for k, v in updates.items():
            if k not in seen and v:
                out.append(f"#{k}:{v}")

    txt_path.write_text("\n".join(out) + "\n", encoding="utf-8")
    invalidate_library_cache()


def delete_library_song(song_dir: Path) -> None:
    """Delete a song folder from the library and invalidate cache."""
    shutil.rmtree(song_dir)
    invalidate_library_cache()


def shift_song_gap(song_dir: Path, delta_ms: int) -> int:
    """Shift #GAP in the song's .txt file by delta_ms and return the new GAP value."""
    target_dir = _find_song_dir(song_dir)
    txt_files = [f for f in target_dir.iterdir() if f.is_file() and f.suffix.lower() == ".txt"]
    if not txt_files:
        raise FileNotFoundError("Aucun fichier .txt trouvé dans ce dossier")

    txt_path = txt_files[0]
    lines = txt_path.read_text(encoding="utf-8", errors="replace").splitlines()
    current_gap = 0
    out: list[str] = []
    found_gap = False
    inserted = False

    for line in lines:
        m = HEADER_PATTERN.match(line.strip())
        if m and m.group(1).upper() == "GAP":
            try:
                current_gap = int(float(m.group(2).strip().replace(",", ".")))
            except ValueError:
                current_gap = 0
            new_gap = max(0, current_gap + delta_ms)
            out.append(f"#GAP:{new_gap}")
            found_gap = True
            continue
        if not found_gap and not inserted and line.strip() and not line.strip().startswith("#"):
            new_gap = max(0, delta_ms)
            out.append(f"#GAP:{new_gap}")
            found_gap = True
            inserted = True
        out.append(line)

    if not found_gap:
        new_gap = max(0, delta_ms)
        out.insert(0, f"#GAP:{new_gap}")

    txt_path.write_text("\n".join(out) + "\n", encoding="utf-8")
    invalidate_library_cache()
    return new_gap
