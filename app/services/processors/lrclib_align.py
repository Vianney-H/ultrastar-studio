"""Upstream WhisperX forced alignment hook driven by LRCLIB reference lyrics.

Kept strictly stdlib-only at import time so it can be imported safely inside
both unit tests and the UltraSinger subprocess without pulling in FastAPI/torch.
"""
import difflib
import json
import re
import statistics
from pathlib import Path
from typing import Any


def _norm_words(text: str) -> str:
    cleaned = re.sub(r"['’\-]", " ", (text or "").lower())
    cleaned = re.sub(r"[^\w\s]", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def compute_synced_offset(
    whisper_segments: list[dict[str, Any]],
    synced_lines: list[dict[str, Any]],
) -> float | None:
    """Estimate median time delta (whisper_start - lrc_time) using fuzzy anchor pairs."""
    if not whisper_segments or not synced_lines:
        return None

    lrc_normed = [(_norm_words(str(item.get("text", ""))), float(item["time"])) for item in synced_lines if item.get("text")]
    lrc_normed = [(txt, t) for txt, t in lrc_normed if txt]
    if len(lrc_normed) < 3:
        return None

    deltas: list[float] = []
    for seg in whisper_segments:
        if "start" not in seg:
            continue
        w_norm = _norm_words(str(seg.get("text", "")))
        if len(w_norm.split()) < 3:
            continue
        best_ratio = 0.0
        best_lrc_time: float | None = None
        for lrc_txt, lrc_time in lrc_normed:
            ratio = difflib.SequenceMatcher(None, w_norm, lrc_txt).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_lrc_time = lrc_time
        if best_ratio >= 0.58 and best_lrc_time is not None:
            deltas.append(float(seg["start"]) - best_lrc_time)

    if len(deltas) < 3:
        return None
    med = statistics.median(deltas)
    mad = statistics.median(abs(d - med) for d in deltas)
    return round(med, 3) if mad <= 3.5 else None


def build_forced_segments(
    whisper_segments: list[dict[str, Any]],
    ref_bundle: dict[str, Any],
    audio_duration: float,
) -> tuple[list[dict[str, Any]], str]:
    """Return forced-alignment segments and strategy name ('synced_lrc', 'plain_fuzzy', or 'none')."""
    synced_lines = ref_bundle.get("synced_lines") or []
    if len(synced_lines) >= 3:
        delta = compute_synced_offset(whisper_segments, synced_lines)
        if delta is not None:
            forced: list[dict[str, Any]] = []
            for k, line in enumerate(synced_lines):
                text = str(line.get("text") or "").strip()
                if not text:
                    continue
                start = round(max(0.0, float(line["time"]) + delta - 0.15), 3)
                if start >= audio_duration - 0.25:
                    continue
                if k + 1 < len(synced_lines):
                    next_t = float(synced_lines[k + 1]["time"]) + delta + 0.05
                else:
                    next_t = start + 6.0
                end = round(min(audio_duration, max(start + 0.25, next_t)), 3)
                forced.append({"start": start, "end": end, "text": text})
            if len(forced) >= 3:
                return forced, "synced_lrc"

    plain_lyrics = str(ref_bundle.get("plain_lyrics") or "")
    ref_lines = [line.strip() for line in plain_lyrics.splitlines() if line.strip()]
    if not ref_lines or not whisper_segments:
        return whisper_segments, "none"

    patched: list[dict[str, Any]] = []
    cursor = 0
    replaced = 0
    for seg in whisper_segments:
        seg_copy = dict(seg)
        seg_text = str(seg_copy.get("text") or "").strip()
        if "start" not in seg_copy or "end" not in seg_copy or not seg_text:
            patched.append(seg_copy)
            continue

        seg_norm = _norm_words(seg_text)
        seg_word_count = max(1, len(seg_norm.split()))
        best_ratio = 0.0
        best_cand: str | None = None
        best_end_cursor = cursor

        lo = max(0, cursor - 2)
        hi = min(len(ref_lines), cursor + 10)
        for idx in range(lo, hi):
            for span in (1, 2):
                if idx + span > len(ref_lines):
                    continue
                cand = " ".join(ref_lines[idx : idx + span])
                cand_norm = _norm_words(cand)
                if not cand_norm:
                    continue
                wc_ratio = len(cand_norm.split()) / seg_word_count
                if not (0.6 <= wc_ratio <= 1.65):
                    continue
                ratio = difflib.SequenceMatcher(None, seg_norm, cand_norm).ratio()
                if ratio > best_ratio:
                    best_ratio = ratio
                    best_cand = cand
                    best_end_cursor = idx + span

        if best_ratio >= 0.58 and best_cand is not None:
            seg_copy["text"] = best_cand
            cursor = best_end_cursor
            replaced += 1
        patched.append(seg_copy)

    if replaced >= 1:
        return patched, "plain_fuzzy"
    return whisper_segments, "none"


def install_whisper_module_hook(ref_json_path: str) -> None:
    """Patch UltraSinger's whisperx.align to use LRCLIB forced alignment when reliable."""
    path = Path(ref_json_path)
    if not path.is_file():
        return
    try:
        ref_bundle = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(ref_bundle, dict):
            return
    except Exception:
        return

    # CRITICAL: Import UltraSinger's Whisper module directly so its PyTorch 2.6
    # torch.load(..., weights_only=False) patch runs in its native order.
    import modules.Speech_Recognition.Whisper as us_whisper

    orig_align = us_whisper.whisperx.align

    def _aligned_wrapper(transcript, model, align_model_metadata, audio, device, *args, **kwargs):
        try:
            audio_duration = float(len(audio)) / 16000.0 if audio is not None else 600.0
            forced_segs, mode = build_forced_segments(list(transcript), ref_bundle, audio_duration)
            if mode != "none":
                res = orig_align(forced_segs, model, align_model_metadata, audio, device, *args, **kwargs)
                all_words = [
                    w
                    for seg in (res.get("segments") or [])
                    for w in (seg.get("words") or [])
                ]
                total_words = len(all_words)
                aligned_words = sum(1 for w in all_words if "start" in w and "end" in w)
                if aligned_words >= max(3, int(0.6 * max(1, total_words))):
                    print(
                        f"[UltraStar Studio] Forced alignment applied ({mode}: {aligned_words}/{total_words} words)",
                        flush=True,
                    )
                    return res
                print(
                    f"[UltraStar Studio] Forced alignment coverage too low ({aligned_words}/{total_words}), falling back to Whisper",
                    flush=True,
                )
        except Exception as exc:
            print(f"[UltraStar Studio] Forced alignment hook failed, falling back to Whisper: {exc}", flush=True)
        return orig_align(transcript, model, align_model_metadata, audio, device, *args, **kwargs)

    us_whisper.whisperx.align = _aligned_wrapper
