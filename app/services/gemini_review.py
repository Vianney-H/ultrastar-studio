import json
import re
import time
from pathlib import Path
from typing import Any

import httpx

from app.config import settings
from app.services.lyrics_lookup import fetch_reference_lyrics

NOTE_LINE_RE = re.compile(r"^([:*FRG]\s+-?\d+\s+\d+\s+-?\d+\s)(.*)$")
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


def _find_txt_file(folder: Path) -> Path | None:
    txts = list(folder.glob("*.txt"))
    if txts:
        return txts[0]
    for child in sorted(folder.iterdir()):
        if child.is_dir():
            sub = list(child.glob("*.txt"))
            if sub:
                return sub[0]
    return None


def review_song_lyrics(folder: Path, title: str = "", artist: str = "") -> dict[str, Any]:
    """Use Gemini API (if configured) to review and fix obvious transcription typos in an UltraStar .txt."""
    api_key = settings.gemini_api_key.strip()
    if not api_key:
        return {"skipped": True, "reason": "GEMINI_API_KEY non configurée"}

    txt_path = _find_txt_file(folder)
    if not txt_path:
        raise FileNotFoundError("Aucun fichier .txt trouvé")

    lines = txt_path.read_text(encoding="utf-8", errors="replace").splitlines()
    indexed_notes: list[tuple[int, str, str]] = []
    for idx, line in enumerate(lines):
        m = NOTE_LINE_RE.match(line)
        if m:
            indexed_notes.append((idx, m.group(1), m.group(2)))

    if not indexed_notes:
        return {"skipped": True, "reason": "Aucune note trouvée dans le .txt"}

    # Limit payload size for safety on very long tracks
    sample = [{"i": pos, "t": text} for pos, (_, _, text) in enumerate(indexed_notes[:600])]
    ref_lyrics = fetch_reference_lyrics(artist, title)
    ref_block = (
        f"\nOfficial reference lyrics (use these to fix misheard words/typos):\n{ref_lyrics[:4000]}\n"
        if ref_lyrics
        else ""
    )
    prompt = (
        f"You are reviewing an UltraStar karaoke .txt file for '{artist} - {title}'.\n"
        f"{ref_block}"
        "Each item in `notes` has an index `i` and syllable/word text `t` (note: leading spaces in `t` mark word boundaries in UltraStar and MUST be preserved).\n"
        "1) Rate overall lyric transcription quality from 1 to 10.\n"
        "2) Provide a short 1-sentence summary in French.\n"
        "3) List obvious spelling/transcription/proper-noun fixes in `fixes` as {\"i\": int, \"t\": str} (keep the exact same leading/trailing whitespace as the original `t`).\n"
        "Return strict JSON: {\"score\": int, \"summary\": str, \"fixes\": [{\"i\": int, \"t\": str}]}.\n\n"
        f"notes={json.dumps(sample, ensure_ascii=False)}"
    )

    gemini_url = f"{GEMINI_API_BASE}/{settings.gemini_model}:generateContent"
    parsed: dict[str, Any] | None = None
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            resp = httpx.post(
                gemini_url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
                },
                timeout=60.0,
            )
            if resp.status_code in {429, 500, 502, 503, 504}:
                last_err = RuntimeError(f"Gemini API HTTP {resp.status_code}: {resp.text[:300]}")
                time.sleep(2 * (attempt + 1))
                continue
            if resp.status_code >= 400:
                raise RuntimeError(f"Gemini API HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            raw_text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
            if raw_text.startswith("```"):
                raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.DOTALL).strip()
            parsed = json.loads(raw_text)
            break
        except (httpx.TimeoutException, json.JSONDecodeError, KeyError, IndexError) as exc:
            last_err = exc
            time.sleep(2 * (attempt + 1))
    if parsed is None:
        raise RuntimeError(f"Gemini review failed: {last_err}")

    applied = 0
    for fix in parsed.get("fixes") or []:
        pos = fix.get("i")
        new_text = fix.get("t")
        if isinstance(pos, int) and isinstance(new_text, str) and 0 <= pos < len(indexed_notes):
            line_idx, prefix, _ = indexed_notes[pos]
            lines[line_idx] = f"{prefix}{new_text}"
            applied += 1

    if applied > 0:
        txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    result = {
        "skipped": False,
        "score": parsed.get("score"),
        "summary": parsed.get("summary", ""),
        "fixes_applied": applied,
        "used_reference_lyrics": bool(ref_lyrics),
    }
    (folder / "review.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result
