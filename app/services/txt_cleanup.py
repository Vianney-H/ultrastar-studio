import re
from pathlib import Path

NOTE_RE = re.compile(r"^([:*FRG])\s+(-?\d+)\s+(\d+)\s+(-?\d+)\s(.*)$")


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

            # Pick best split index near the middle (preferring word boundaries & largest beat gap)
            mid = len(chunk) // 2
            best_idx = mid
            best_score = -10**9
            for idx in range(max(2, mid - 4), min(len(chunk) - 1, mid + 5)):
                prev_end = chunk[idx - 1][1] + chunk[idx - 1][2]
                cur_start = chunk[idx][1]
                gap = max(0, cur_start - prev_end)
                is_word_boundary = 100 if chunk[idx][3].startswith(" ") else 0
                dist_penalty = abs(idx - mid) * 5
                score = is_word_boundary + gap - dist_penalty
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
