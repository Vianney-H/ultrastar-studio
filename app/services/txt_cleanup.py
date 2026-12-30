import difflib
import re
from pathlib import Path

NOTE_RE = re.compile(r"^([:*FRG])\s+(-?\d+)\s+(\d+)\s+(-?\d+)\s(.*)$")

_DANGLING_WORDS = {
    "je", "tu", "il", "elle", "on", "nous", "vous", "ils", "elles",
    "le", "la", "les", "un", "une", "de", "du", "des", "à", "au", "aux",
    "en", "et", "ou", "qui", "que", "ce", "ça", "ne", "se", "me", "te",
    "mon", "ma", "mes", "ton", "ta", "tes", "son", "sa", "ses",
    "the", "a", "an", "to", "of", "in", "and", "or", "i", "you", "he", "she", "we", "they",
}


def split_long_phrases(
    txt_path: Path,
    max_notes: int = 12,
    max_chars: int = 55,
) -> int:
    """Insert '-' phrase breaks into overly long UltraStar lines at natural word/time gaps."""
    lines = txt_path.read_text(encoding="utf-8", errors="replace").splitlines()
    out: list[str] = []
    phrase_buf: list[tuple[str, int, int, str]] = []
    splits_added = 0

    def flush_phrase() -> None:
        nonlocal splits_added
        if not phrase_buf:
            return

        # Recursively split chunks that exceed max_notes or max_chars
        stack = [list(phrase_buf)]
        while stack:
            chunk = stack.pop(0)
            total_chars = sum(len(n[3]) for n in chunk)
            if len(chunk) <= max_notes and total_chars <= max_chars:
                for item in chunk:
                    out.append(item[0])
                continue

            # Pick best split index near the middle (strictly preferring word boundaries & largest beat gap)
            mid = len(chunk) // 2
            best_idx = mid
            best_score = -10**9
            for idx in range(max(1, mid - 5), min(len(chunk), mid + 6)):
                prev_end = chunk[idx - 1][1] + chunk[idx - 1][2]
                cur_start = chunk[idx][1]
                gap = max(0, cur_start - prev_end)
                prev_text = chunk[idx - 1][3]
                cur_text = chunk[idx][3]
                at_word_boundary = (cur_text.startswith(" ") or prev_text.endswith(" ")) and cur_text.strip() != "~"
                is_word_boundary = 1000 if at_word_boundary else -1000
                dangling_penalty = -150 if prev_text.strip().lower() in _DANGLING_WORDS else 0
                dist_penalty = abs(idx - mid) * 5
                score = is_word_boundary + gap + dangling_penalty - dist_penalty
                if score > best_score:
                    best_score = score
                    best_idx = idx

            left = chunk[:best_idx]
            right = chunk[best_idx:]
            split_beat = left[-1][1] + left[-1][2]
            splits_added += 1

            # Emit left, then break, then process right
            stack.insert(0, right)
            if len(left) <= max_notes and sum(len(n[3]) for n in left) <= max_chars:
                for item in left:
                    out.append(item[0])
                out.append(f"- {split_beat}")
            else:
                # Defer break after left by wrapping
                for item in left:
                    out.append(item[0])
                out.append(f"- {split_beat}")

        phrase_buf.clear()

    for line in lines:
        m = NOTE_RE.match(line)
        if m:
            start = int(m.group(2))
            dur = int(m.group(3))
            text = m.group(5)
            phrase_buf.append((line, start, dur, text))
        else:
            flush_phrase()
            out.append(line)
    flush_phrase()

    if splits_added > 0:
        txt_path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return splits_added


def _norm_token(text: str) -> str:
    return re.sub(r"[^\w]", "", (text or "").lower())


def align_line_breaks_to_reference(txt_path: Path, plain_lyrics: str) -> int:
    """Deterministically realign UltraStar '-' phrase breaks to official reference line endings."""
    ref_lines = [l.strip() for l in (plain_lyrics or "").splitlines() if l.strip()]
    if len(ref_lines) < 2:
        return 0

    ref_words: list[str] = []
    line_end_word_indices: set[int] = set()
    for line_idx, ref_line in enumerate(ref_lines):
        tokens = [_norm_token(tok) for tok in re.split(r"[\s'’\-]+", ref_line)]
        tokens = [t for t in tokens if t]
        if not tokens:
            continue
        ref_words.extend(tokens)
        if line_idx < len(ref_lines) - 1:
            line_end_word_indices.add(len(ref_words) - 1)

    # Ensure final word of entire song is not marked as a line break
    if ref_words:
        line_end_word_indices.discard(len(ref_words) - 1)
    if not line_end_word_indices:
        return 0

    lines = txt_path.read_text(encoding="utf-8", errors="replace").splitlines()
    # Build word units grouping multi-syllable notes and continuation '~' notes
    word_units: list[dict[str, object]] = []
    prev_ended_space = True
    for idx, line in enumerate(lines):
        if line.lstrip().startswith("-"):
            prev_ended_space = True
            continue
        m = NOTE_RE.match(line)
        if not m:
            continue
        start_beat = int(m.group(2))
        dur = int(m.group(3))
        end_beat = start_beat + dur
        text = m.group(5)
        stripped = text.strip()
        is_continuation = stripped == "~" or (not prev_ended_space and not text.startswith(" "))

        if not word_units or not is_continuation:
            if stripped == "~":
                if word_units:
                    word_units[-1]["last_line_idx"] = idx
                    word_units[-1]["end_beat"] = end_beat
                prev_ended_space = text.endswith(" ")
                continue
            word_units.append(
                {
                    "first_line_idx": idx,
                    "last_line_idx": idx,
                    "end_beat": end_beat,
                    "raw": stripped,
                }
            )
        else:
            word_units[-1]["last_line_idx"] = idx
            word_units[-1]["end_beat"] = end_beat
            if stripped != "~":
                word_units[-1]["raw"] = f"{word_units[-1]['raw']}{stripped}"
        prev_ended_space = text.endswith(" ")

    if len(word_units) < 3:
        return 0

    # Expand hyphen/apostrophe words so matching aligns cleanly with tokenized ref_words
    flat_note_words: list[str] = []
    flat_to_unit: list[int] = []
    for u_idx, unit in enumerate(word_units):
        parts = [_norm_token(p) for p in re.split(r"[\s'’\-]+", str(unit["raw"]))]
        parts = [p for p in parts if p]
        for part in parts:
            flat_note_words.append(part)
            flat_to_unit.append(u_idx)

    if len(flat_note_words) < 3:
        return 0

    matcher = difflib.SequenceMatcher(None, flat_note_words, ref_words, autojunk=False)
    ref_to_unit: dict[int, int] = {}
    for block in matcher.get_matching_blocks():
        for offset in range(block.size):
            ref_to_unit[block.b + offset] = flat_to_unit[block.a + offset]

    if not ref_to_unit:
        return 0

    break_before_line_idx: dict[int, int] = {}
    matched_units = sorted(set(ref_to_unit.values()))
    for ref_idx in sorted(line_end_word_indices):
        unit_idx = ref_to_unit.get(ref_idx)
        if unit_idx is None or unit_idx + 1 >= len(word_units):
            continue
        next_first_line = int(word_units[unit_idx + 1]["first_line_idx"])
        cur_end_beat = int(word_units[unit_idx]["end_beat"])
        if next_first_line not in break_before_line_idx:
            break_before_line_idx[next_first_line] = cur_end_beat

    if len(break_before_line_idx) < 2:
        return 0

    range_start = int(word_units[matched_units[0]]["first_line_idx"])
    range_end = int(word_units[matched_units[-1]]["last_line_idx"])

    rebuilt: list[str] = []
    for idx, line in enumerate(lines):
        if range_start <= idx <= range_end:
            if line.lstrip().startswith("-"):
                continue
            if idx in break_before_line_idx:
                rebuilt.append(f"- {break_before_line_idx[idx]}")
        rebuilt.append(line)

    txt_path.write_text("\n".join(rebuilt) + "\n", encoding="utf-8")
    split_long_phrases(txt_path, max_notes=16, max_chars=75)
    return len(break_before_line_idx)
