import json
import re
import time
from pathlib import Path
from typing import Any

import httpx

from app.config import settings
from app.services.lyrics_lookup import fetch_reference_lyrics
from app.services.txt_cleanup import split_long_phrases

NOTE_LINE_RE = re.compile(r"^([:*FRG]\s+(-?\d+)\s+(\d+)\s+-?\d+\s)(.*)$")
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


def _fix_missing_spaces_from_reference(lines: list[str], ref_lyrics: str | None) -> int:
    """Insert missing spaces between adjacent words when reference lyrics confirm they are separate words."""
    if not ref_lyrics:
        return 0
    ref_norm = re.sub(r"\s+", " ", ref_lyrics.lower())
    fixed = 0
    prev_word: str | None = None
    prev_ended_space = True

    for idx, line in enumerate(lines):
        if line.lstrip().startswith("-"):
            prev_word = None
            prev_ended_space = True
            continue
        m = NOTE_LINE_RE.match(line)
        if not m:
            continue
        text = m.group(4)
        stripped = text.strip()
        if not stripped or stripped == "~":
            if text.endswith(" "):
                prev_ended_space = True
            prev_word = None
            continue

        if prev_word and not prev_ended_space and not text.startswith(" "):
            cur_word = stripped.lower()
            joined = f"{prev_word}{cur_word}"
            spaced = f"{prev_word} {cur_word}"
            if spaced in ref_norm and joined not in ref_norm:
                lines[idx] = f"{m.group(1)} {text}"
                text = f" {text}"
                fixed += 1

        prev_word = stripped.lower()
        prev_ended_space = text.endswith(" ")

    return fixed


def _apply_line_starts(lines: list[str], raw_starts: Any, reviewed_count: int) -> bool:
    """Rebuild UltraStar '-' phrase breaks in the reviewed span using valid word-boundary starts."""
    if not isinstance(raw_starts, list) or reviewed_count < 2:
        return False

    note_positions: list[tuple[int, int, int, str]] = []
    had_break_before: set[int] = set()
    saw_break = False
    for idx, line in enumerate(lines):
        if line.lstrip().startswith("-"):
            saw_break = True
            continue
        m = NOTE_LINE_RE.match(line)
        if m:
            if saw_break:
                had_break_before.add(len(note_positions))
            saw_break = False
            note_positions.append((idx, int(m.group(2)), int(m.group(3)), m.group(4)))

    limit = min(reviewed_count, len(note_positions))
    if limit < 2:
        return False

    valid_starts: set[int] = set()
    for pos in raw_starts:
        if not isinstance(pos, int) or not (0 < pos < limit):
            continue
        prev_text = note_positions[pos - 1][3]
        cur_text = note_positions[pos][3]
        if cur_text.strip() == "~":
            continue
        if cur_text.startswith(" ") or prev_text.endswith(" ") or prev_text.strip() == "~" or pos in had_break_before:
            valid_starts.add(pos)

    if len(valid_starts) < 2:
        return False

    first_idx = note_positions[0][0]
    last_idx = note_positions[limit - 1][0]
    line_to_note_idx = {line_idx: n_idx for n_idx, (line_idx, _, _, _) in enumerate(note_positions)}

    rebuilt: list[str] = []
    for idx, line in enumerate(lines):
        if first_idx <= idx <= last_idx:
            if line.lstrip().startswith("-"):
                continue
            n_idx = line_to_note_idx.get(idx)
            if n_idx is not None and n_idx in valid_starts:
                prev_start, prev_dur = note_positions[n_idx - 1][1], note_positions[n_idx - 1][2]
                rebuilt.append(f"- {prev_start + prev_dur}")
        rebuilt.append(line)

    lines[:] = rebuilt
    return True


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
            indexed_notes.append((idx, m.group(1), m.group(4)))

    if not indexed_notes:
        return {"skipped": True, "reason": "Aucune note trouvée dans le .txt"}

    ref_lyrics = fetch_reference_lyrics(artist, title)
    ref_block = (
        f"\nOfficial reference lyrics (use these to fix misheard words/typos):\n{ref_lyrics[:4000]}\n"
        if ref_lyrics
        else ""
    )

    gemini_url = f"{GEMINI_API_BASE}/{settings.gemini_model}:generateContent"
    chunk_size = 500
    all_fixes: list[dict[str, Any]] = []
    all_line_starts: list[int] = []
    scores: list[int] = []
    summary = ""

    for chunk_offset in range(0, len(indexed_notes), chunk_size):
        chunk = indexed_notes[chunk_offset : chunk_offset + chunk_size]
        sample = [{"i": chunk_offset + pos, "t": text} for pos, (_, _, text) in enumerate(chunk)]
        part_info = (
            f" (notes {chunk_offset}..{chunk_offset + len(chunk) - 1} of {len(indexed_notes)})"
            if len(indexed_notes) > chunk_size
            else ""
        )
        prompt = (
            f"You are reviewing an UltraStar karaoke .txt file for '{artist} - {title}'{part_info}.\n"
            f"{ref_block}"
            "Each item in `notes` has an index `i` and syllable/word text `t` (note: leading or trailing spaces in `t` mark word boundaries in UltraStar and MUST be preserved).\n"
            "1) Rate the FINAL post-fix lyric quality from 1 to 10 (assuming your fixes and line_starts below are applied; give 9-10 if lyrics match the official reference cleanly, lower if passages are missing or garbled).\n"
            "2) Provide a short 1-sentence summary in French.\n"
            "3) List fixes in `fixes` as {\"i\": int, \"t\": str}:\n"
            "   - Fix spelling/transcription/proper-noun errors (keep original leading/trailing whitespace).\n"
            "   - Fix MISSING SPACES between separate words: if `notes[i].t` has no trailing space AND `notes[i+1].t` has no leading space and they are distinct words (not syllables of one word), add a leading space to `notes[i+1].t` (e.g. {\"i\": i+1, \"t\": \" marcher \"}).\n"
            "   - Remove EXTRA/DUPLICATE/HALLUCINATED words not in the official lyrics (e.g. repeated 'de de', stray filler words) by setting {\"i\": int, \"t\": \"\"}.\n"
            "4) List `line_starts`: sorted note indices `i` (> 0) for EVERY new karaoke line so phrases match the official lyric lines / natural grammatical boundaries (never split mid-word, never leave a subject pronoun like 'je'/'tu' dangling at the end of a line, keep each line concise ~4-12 words).\n"
            "Return strict JSON: {\"score\": int, \"summary\": str, \"fixes\": [{\"i\": int, \"t\": str}], \"line_starts\": [int]}.\n\n"
            f"notes={json.dumps(sample, ensure_ascii=False)}"
        )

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

        chunk_score = parsed.get("score")
        if isinstance(chunk_score, (int, float)):
            scores.append(int(round(chunk_score)))
        if not summary and parsed.get("summary"):
            summary = str(parsed.get("summary"))
        all_fixes.extend(parsed.get("fixes") or [])
        all_line_starts.extend(parsed.get("line_starts") or [])

    applied = 0
    removed_positions: set[int] = set()
    for fix in all_fixes:
        pos = fix.get("i")
        new_text = fix.get("t")
        if isinstance(pos, int) and isinstance(new_text, str) and 0 <= pos < len(indexed_notes):
            line_idx, prefix, orig_text = indexed_notes[pos]
            if new_text.strip() == "":
                lines[line_idx] = prefix
                removed_positions.add(pos)
                applied += 1
                continue
            if orig_text.startswith(" ") and not new_text.startswith(" "):
                new_text = " " + new_text
            if orig_text.endswith(" ") and not new_text.endswith(" "):
                new_text = new_text + " "
            lines[line_idx] = f"{prefix}{new_text}"
            applied += 1

    breaks_updated = _apply_line_starts(lines, sorted(set(all_line_starts)), len(indexed_notes))

    if removed_positions:
        cleaned_lines: list[str] = []
        pending_space = False
        for line in lines:
            m = NOTE_LINE_RE.match(line)
            if m and m.group(4) == "":
                pending_space = True
                continue
            if m and pending_space:
                txt_part = m.group(4)
                if not txt_part.startswith(" "):
                    line = f"{m.group(1)} {txt_part}"
                pending_space = False
            elif not m and line.lstrip().startswith("-"):
                pending_space = False
            cleaned_lines.append(line)
        lines[:] = cleaned_lines

    space_fixes = _fix_missing_spaces_from_reference(lines, ref_lyrics)
    applied += space_fixes

    if applied > 0 or breaks_updated:
        txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if breaks_updated:
            split_long_phrases(txt_path, max_notes=16, max_chars=75)
        else:
            split_long_phrases(txt_path)

    final_score = int(round(sum(scores) / len(scores))) if scores else None
    result: dict[str, Any] = {
        "skipped": False,
        "score": final_score,
        "summary": summary,
        "fixes_applied": applied,
        "line_breaks_updated": breaks_updated,
        "used_reference_lyrics": bool(ref_lyrics),
    }
    review_path = folder / "review.json"
    if review_path.is_file():
        try:
            existing = json.loads(review_path.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and existing.get("alignment_mode"):
                result["alignment_mode"] = existing["alignment_mode"]
        except Exception:
            pass
    review_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result
