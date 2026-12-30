import re
from typing import Any

import httpx

LRCLIB_SEARCH_URL = "https://lrclib.net/api/search"
TIMESTAMP_RE = re.compile(r"\[(\d+):(\d{2})(?:[.:](\d{1,3}))?\]")

_STOPWORDS: dict[str, set[str]] = {
    "fr": {
        "le", "la", "les", "de", "du", "des", "un", "une", "et", "est", "en",
        "je", "tu", "il", "elle", "nous", "vous", "ils", "elles", "que", "qui",
        "pas", "ne", "se", "ce", "dans", "pour", "sur", "avec", "plus", "tout",
        "mais", "sans", "mon", "ma", "mes", "ton", "ta", "tes", "son", "sa", "ses",
        "suis", "sont", "avoir", "faire", "veux", "sais", "dire", "bien", "rien",
    },
    "en": {
        "the", "and", "to", "of", "in", "is", "it", "you", "that", "for", "on",
        "are", "with", "as", "my", "me", "be", "at", "this", "have", "from", "not",
        "but", "what", "all", "can", "when", "your", "just", "know", "like", "love",
        "don", "was", "were", "will", "there", "been", "never", "want", "got",
    },
    "es": {
        "el", "la", "los", "las", "de", "del", "en", "y", "a", "que", "es", "un",
        "una", "por", "con", "no", "para", "mi", "te", "me", "se", "su", "como",
        "pero", "mas", "más", "todo", "soy", "sin", "esta", "está", "quiero",
    },
    "de": {
        "der", "die", "das", "und", "ist", "ich", "du", "wir", "ihr", "sie", "ein",
        "eine", "nicht", "mit", "von", "zu", "auf", "für", "auch", "wie", "mir",
        "dich", "mich", "bin", "bist", "sind", "aber", "noch", "nur", "wenn",
    },
    "it": {
        "il", "lo", "la", "gli", "le", "di", "del", "della", "che", "non", "per",
        "con", "una", "uno", "sono", "sei", "come", "tutto", "tutti", "più", "mia",
        "mio", "tuo", "tua", "così", "senza", "nel", "nella", "voglio", "amore",
    },
    "pt": {
        "o", "a", "os", "as", "de", "do", "da", "dos", "das", "que", "não", "nao",
        "em", "um", "uma", "para", "com", "por", "eu", "você", "voce", "meu",
        "minha", "seu", "sua", "mais", "como", "tudo", "sem", "quero", "amor",
    },
}


def parse_synced_lrc(synced_raw: str) -> list[dict[str, Any]]:
    """Parse LRC timestamped lyrics into sorted {'time': float, 'text': str} items."""
    entries: list[dict[str, Any]] = []
    for raw_line in (synced_raw or "").splitlines():
        matches = list(TIMESTAMP_RE.finditer(raw_line))
        if not matches:
            continue
        cleaned = TIMESTAMP_RE.sub("", raw_line).strip()
        if not cleaned or cleaned in {"♪", "♫", "..."}:
            continue
        for m in matches:
            minutes = int(m.group(1))
            seconds = int(m.group(2))
            frac_raw = m.group(3)
            if frac_raw is None:
                frac = 0.0
            elif len(frac_raw) == 1:
                frac = int(frac_raw) / 10.0
            elif len(frac_raw) == 2:
                frac = int(frac_raw) / 100.0
            else:
                frac = int(frac_raw) / 1000.0
            ts = round(minutes * 60 + seconds + frac, 3)
            entries.append({"time": ts, "text": cleaned})
    entries.sort(key=lambda item: item["time"])
    return entries


def detect_lyrics_language(text: str) -> str | None:
    """Detect a 2-letter language hint using stopword counts."""
    words = re.findall(r"[a-zà-öø-ÿ]+", (text or "").lower())
    if not words:
        return None
    scores: list[tuple[int, str]] = []
    for lang, sw in _STOPWORDS.items():
        score = sum(1 for w in words if w in sw)
        scores.append((score, lang))
    scores.sort(reverse=True)
    top_score, top_lang = scores[0]
    runner_up = scores[1][0] if len(scores) > 1 else 0
    if top_score >= 4 and top_score >= 2 * max(1, runner_up):
        return top_lang
    return None


def _item_match_rank(item: dict[str, Any], clean_artist: str, clean_title: str) -> tuple[int, int, int]:
    item_artist = (item.get("artistName") or "").strip().lower()
    item_title = (item.get("trackName") or "").strip().lower()
    a_need = clean_artist.lower()
    t_need = clean_title.lower()
    has_synced = 1 if (item.get("syncedLyrics") or "").strip() else 0
    has_plain = 1 if (item.get("plainLyrics") or "").strip() else 0
    title_ok = 1 if (t_need and (t_need in item_title or item_title in t_need)) else 0
    artist_ok = 1 if (not a_need or a_need == "artiste inconnu" or a_need in item_artist or item_artist in a_need) else 0
    return (has_synced if (has_synced and title_ok and artist_ok) else 0, title_ok + artist_ok, has_synced + has_plain)


def fetch_reference_lyrics_bundle(artist: str, title: str) -> dict[str, Any] | None:
    """Fetch official plain + synced lyrics and language hint from LRCLIB."""
    clean_artist = artist.strip()
    clean_title = title.strip()
    if not clean_title:
        return None

    params: dict[str, str] = {"track_name": clean_title}
    if clean_artist and clean_artist.lower() != "artiste inconnu":
        params["artist_name"] = clean_artist

    try:
        resp = httpx.get(LRCLIB_SEARCH_URL, params=params, timeout=8.0)
        if resp.status_code != 200:
            return None
        items = resp.json() or []
        if not items and clean_artist:
            resp = httpx.get(
                LRCLIB_SEARCH_URL,
                params={"q": f"{clean_artist} {clean_title}"},
                timeout=8.0,
            )
            items = resp.json() if resp.status_code == 200 else []
        if not items:
            return None

        ranked = sorted(
            items,
            key=lambda it: _item_match_rank(it, clean_artist, clean_title),
            reverse=True,
        )
        for item in ranked:
            synced_raw = (item.get("syncedLyrics") or "").strip()
            plain_raw = (item.get("plainLyrics") or "").strip()
            synced_lines = parse_synced_lrc(synced_raw) if synced_raw else []
            if plain_raw:
                plain_lyrics = plain_raw
            elif synced_lines:
                plain_lyrics = "\n".join(line["text"] for line in synced_lines)
            else:
                continue
            return {
                "plain_lyrics": plain_lyrics,
                "synced_lines": synced_lines,
                "language_hint": detect_lyrics_language(plain_lyrics),
            }
    except Exception:
        return None
    return None


def fetch_reference_lyrics(artist: str, title: str) -> str | None:
    """Fetch official plain lyrics from LRCLIB (free, no API key required)."""
    bundle = fetch_reference_lyrics_bundle(artist, title)
    return bundle["plain_lyrics"] if bundle else None
