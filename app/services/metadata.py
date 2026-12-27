import re

NOISE_PATTERNS = [
    r"[\(\[][^)\]]*(?:clip\s*officiel|vid[ée]o\s*officielle|official\s*(?:music\s*)?video|official\s*audio|lyric(?:s)?\s*(?:video)?|paroles|visualizer|audio\s*officiel|version\s*symphonique|hd|4k|hq|explicit)[^)\]]*[\)\]]",
    r"\s+-\s*Topic$",
]


def clean_youtube_metadata(
    raw_title: str, raw_channel: str | None = None
) -> tuple[str, str]:
    """Normalize a YouTube title and channel into clean (artist, title)."""
    cleaned = raw_title.strip()
    for pat in NOISE_PATTERNS:
        cleaned = re.sub(pat, "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -–—")

    artist = (raw_channel or "").strip()
    artist = re.sub(r"\s+-\s*Topic$", "", artist, flags=re.IGNORECASE)
    artist = re.sub(r"\b(officiel|official|vevo)\b", "", artist, flags=re.IGNORECASE)
    artist = artist.lstrip("@").strip(" -–—")

    for sep in (" - ", " – ", " — ", " : "):
        if sep in cleaned:
            left, right = cleaned.split(sep, 1)
            left = left.strip()
            right = right.strip()
            if left and right:
                artist = left.lstrip("@")
                cleaned = right
                break

    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    artist = re.sub(r"\s+", " ", artist).strip() or "Artiste inconnu"
    return artist, cleaned or raw_title.strip()
