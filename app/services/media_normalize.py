import re
import subprocess
from pathlib import Path

from app.services.library import _find_song_dir, invalidate_library_cache
from app.services.txt_cleanup import split_long_phrases

HEADER_RE = re.compile(r"^#([A-Z0-9_]+):(.*)$")


def _probe_video_codec(video_path: Path) -> str:
    res = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(video_path),
        ],
        capture_output=True,
        text=True,
    )
    return res.stdout.strip().lower()


def _convert_to_mp3(src: Path) -> Path:
    dst = src.with_suffix(".mp3")
    if dst == src:
        return dst
    res = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src),
            "-vn",
            "-codec:a",
            "libmp3lame",
            "-q:a",
            "2",
            str(dst),
        ],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg MP3 conversion failed: {res.stderr[-400:]}")
    src.unlink(missing_ok=True)
    return dst


def _convert_to_h264_mp4(src: Path) -> Path:
    tmp_dst = src.with_name(f"{src.stem}_h264.mp4")
    final_dst = src.with_suffix(".mp4")
    res = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-an",
            str(tmp_dst),
        ],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        tmp_dst.unlink(missing_ok=True)
        raise RuntimeError(f"FFmpeg H.264 conversion failed: {res.stderr[-400:]}")
    src.unlink(missing_ok=True)
    tmp_dst.replace(final_dst)
    return final_dst


def normalize_ultrastar_media(song_dir: Path) -> dict[str, object]:
    """Convert non-MP3 audio to .mp3 and non-H.264 video to H.264 .mp4, updating .txt headers."""
    target_dir = _find_song_dir(song_dir)
    audio_converted: list[str] = []
    video_converted: list[str] = []
    replacements: dict[str, str] = {}

    for item in sorted(target_dir.iterdir()):
        if not item.is_file():
            continue
        ext = item.suffix.lower()
        if ext in {".opus", ".ogg", ".webm", ".m4a", ".wav"}:
            # Skip .webm if it has a video stream
            if ext == ".webm" and _probe_video_codec(item):
                dst_v = _convert_to_h264_mp4(item)
                replacements[item.name] = dst_v.name
                video_converted.append(dst_v.name)
            else:
                dst_a = _convert_to_mp3(item)
                replacements[item.name] = dst_a.name
                audio_converted.append(dst_a.name)
        elif ext in {".mp4", ".mkv"}:
            codec = _probe_video_codec(item)
            if codec and codec != "h264":
                dst_v = _convert_to_h264_mp4(item)
                replacements[item.name] = dst_v.name
                video_converted.append(dst_v.name)

    main_mp3 = next(
        (
            f.name
            for f in sorted(target_dir.iterdir())
            if f.is_file()
            and f.suffix.lower() == ".mp3"
            and "[vocals]" not in f.name.lower()
            and "[instrumental]" not in f.name.lower()
            and "[karaoke]" not in f.name.lower()
        ),
        None,
    )

    for txt_path in target_dir.glob("*.txt"):
        lines = txt_path.read_text(encoding="utf-8", errors="replace").splitlines()
        out: list[str] = []
        has_mp3 = False
        audio_header_val: str | None = None
        for line in lines:
            m = HEADER_RE.match(line.strip())
            if m:
                key = m.group(1).upper()
                val = m.group(2).strip()
                if key == "VERSION":
                    # UltraStar Deluxe 2020 rejects #VERSION:1.2.0
                    continue
                if key in {"MP3", "AUDIO", "VOCALS", "INSTRUMENTAL", "VIDEO"} and val in replacements:
                    val = replacements[val]
                    out.append(f"#{key}:{val}")
                    if key == "MP3":
                        has_mp3 = True
                    elif key == "AUDIO":
                        audio_header_val = val
                    continue
                if key == "MP3":
                    has_mp3 = True
                elif key == "AUDIO":
                    audio_header_val = val
            out.append(line)

        if not has_mp3:
            mp3_target = audio_header_val or main_mp3
            if mp3_target:
                out.insert(0, f"#MP3:{mp3_target}")

        txt_path.write_text("\n".join(out) + "\n", encoding="utf-8")

    splits_added = 0
    for txt_path in target_dir.glob("*.txt"):
        splits_added += split_long_phrases(txt_path)

    invalidate_library_cache()
    return {
        "audio_converted": audio_converted,
        "video_converted": video_converted,
        "phrase_splits_added": splits_added,
    }
