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
