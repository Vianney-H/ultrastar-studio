from pathlib import Path
from unittest.mock import MagicMock

from app.config import settings
from app.models import CreateJobRequest, JobStatus
from app.services import gemini_review
from app.services.library import list_library_songs, parse_ultrastar_headers, promote_staging_to_library
from app.services.metadata import clean_youtube_metadata
from app.services.txt_cleanup import split_long_phrases
from app.services.worker import JobManager


def test_parse_headers_and_list_library(tmp_path: Path) -> None:
    song_dir = tmp_path / "Artist - Song"
    song_dir.mkdir()
    txt = song_dir / "song.txt"
    txt.write_text(
        "#TITLE:Test Song\n#ARTIST:Test Artist\n#LANGUAGE:French\n#BPM:120\n#MP3:audio.mp3\n: 0 4 60 la\nE\n",
        encoding="utf-8",
    )
    (song_dir / "audio.mp3").write_bytes(b"fake-mp3")

    headers = parse_ultrastar_headers(txt)
    assert headers["TITLE"] == "Test Song"
    assert headers["ARTIST"] == "Test Artist"
    assert headers["BPM"] == "120"

    songs = list_library_songs(tmp_path)
    assert len(songs) == 1
    assert songs[0].title == "Test Song"
    assert songs[0].audio_file == "audio.mp3"


def test_promote_staging_to_library(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    library = tmp_path / "library"
    job_dir = staging / "abc123_test"
    job_dir.mkdir(parents=True)
    (job_dir / "status.json").write_text("{}", encoding="utf-8")
    (job_dir / "process.log").write_text("ok", encoding="utf-8")
    (job_dir / "song.txt").write_text("#TITLE:Demo\n", encoding="utf-8")
    (job_dir / "song.mp3").write_bytes(b"data")
    (job_dir / "cache").mkdir()
    (job_dir / "cache" / "stem.wav").write_bytes(b"temp")

    dest = promote_staging_to_library(job_dir, "Artist - Demo", library)
    assert dest.exists()
    assert (dest / "song.txt").exists()
    assert (dest / "song.mp3").exists()
    assert not (dest / "cache").exists()
    assert not (dest / "status.json").exists()
    assert not job_dir.exists()


def test_job_manager_creates_and_deletes_status(tmp_path: Path) -> None:
    mgr = JobManager(staging_dir=tmp_path)
    job = mgr.create_job(
        CreateJobRequest(
            query="demo song",
            youtube_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            title="Demo Song",
            artist="Demo Artist",
        )
    )
    assert job.status == JobStatus.QUEUED
    jobs = mgr.list_jobs()
    assert len(jobs) == 1
    assert jobs[0].id == job.id
    assert (tmp_path / job.folder_name / "status.json").exists()
    assert mgr.delete_job(job.id) is True
    assert mgr.list_jobs() == []


def test_clean_youtube_metadata() -> None:
    artist, title = clean_youtube_metadata(
        "OrelSan - La Terre est Ronde [VIDÉO OFFICIELLE]", "orelsan"
    )
    assert artist == "OrelSan"
    assert title == "La Terre est Ronde"

    artist2, title2 = clean_youtube_metadata(
        "Pierre Garnier - Ceux qu'on était (Clip officiel)", "Pierre Garnier Officiel"
    )
    assert artist2 == "Pierre Garnier"
    assert title2 == "Ceux qu'on était"


def test_split_long_phrases(tmp_path: Path) -> None:
    txt = tmp_path / "long.txt"
    lines = ["#TITLE:Long\n"]
    for i in range(18):
        lines.append(f": {i * 4} 2 60 {' word' if i > 0 else 'word'}\n")
    lines.append("E\n")
    txt.write_text("".join(lines), encoding="utf-8")

    splits = split_long_phrases(txt, max_notes=10, max_chars=40)
    assert splits >= 1
    content = txt.read_text(encoding="utf-8")
    assert "\n- " in content


def test_split_long_phrases_respects_trailing_space_word_boundaries(tmp_path: Path) -> None:
    txt = tmp_path / "trailing.txt"
    lines = ["#TITLE:Trailing\n"]
    # 12 notes with trailing spaces; notes 5 and 6 form a single two-syllable word "mul" + "ti "
    syllables = ["un ", "deux ", "trois ", "quatre ", "cinq ", "mul", "ti ", "sept ", "huit ", "neuf ", "dix ", "onze "]
    for i, syl in enumerate(syllables):
        lines.append(f": {i * 4} 2 60 {syl}\n")
    lines.append("E\n")
    txt.write_text("".join(lines), encoding="utf-8")

    splits = split_long_phrases(txt, max_notes=8, max_chars=30)
    assert splits >= 1
    out_lines = txt.read_text(encoding="utf-8").splitlines()
    mul_idx = next(i for i, l in enumerate(out_lines) if l.endswith(" mul"))
    assert not out_lines[mul_idx + 1].startswith("- ")


def test_gemini_review_preserves_spaces_and_rebuilds_line_breaks(tmp_path: Path, monkeypatch) -> None:
    song_dir = tmp_path / "Angele - Oui ou Non"
    song_dir.mkdir()
    txt = song_dir / "song.txt"
    txt.write_text(
        "\n".join(
            [
                "#TITLE:Oui ou Non",
                "#ARTIST:Angèle",
                ": 10 2 10 Et ",
                ": 14 2 10 ça ",
                ": 18 2 10 je ",
                "- 20",
                ": 22 2 10 voulais ",
                ": 26 2 10 faire ",
                ": 30 2 10 qui ",
                ": 34 2 10  dediee",
                "- 36",
                ": 40 2 10 je ",
                ": 44 2 10 sais ",
                ": 48 2 10 pas ",
                "E",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(settings, "gemini_api_key", "fake-key")
    monkeypatch.setattr(gemini_review, "fetch_reference_lyrics", lambda a, t: "Et ça\nJe voulais faire qui dédiée\nJe sais pas")

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": (
                                '{"score": 9, "summary": "OK", '
                                '"fixes": [{"i": 5, "t": "qui"}, {"i": 6, "t": "dédiée"}], '
                                '"line_starts": [2, 7]}'
                            )
                        }
                    ]
                }
            }
        ]
    }
    monkeypatch.setattr(gemini_review.httpx, "post", lambda *a, **kw: fake_resp)

    res = gemini_review.review_song_lyrics(song_dir, title="Oui ou Non", artist="Angèle")
    assert res["skipped"] is False
    assert res["fixes_applied"] == 2
    assert res["line_breaks_updated"] is True

    out = txt.read_text(encoding="utf-8").splitlines()
    # Trailing space on 'qui ' and leading space on ' dédiée' preserved
    assert ": 30 2 10 qui " in out
    assert ": 34 2 10  dédiée" in out
    # Old misplaced break '- 20' removed; new break '- 16' placed before 'je ' (index 2)
    assert "- 20" not in out
    assert "- 16" in out
    assert "- 36" in out


def test_gemini_review_adds_missing_space_and_removes_extra_words(tmp_path: Path, monkeypatch) -> None:
    song_dir = tmp_path / "Angele - Oui ou Non"
    song_dir.mkdir()
    txt = song_dir / "song.txt"
    txt.write_text(
        "\n".join(
            [
                "#TITLE:Oui ou Non",
                "#ARTIST:Angèle",
                ": 10 2 10 faire ",
                ": 14 2 10 de ",
                ": 18 2 10  de ",
                ": 22 2 10  stories",
                ": 26 2 10  feras",
                ": 30 2 10 marcher ",
                "E",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(settings, "gemini_api_key", "fake-key")
    monkeypatch.setattr(gemini_review, "fetch_reference_lyrics", lambda a, t: "faire des stories\nferas marcher")

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": (
                                '{"score": 9, "summary": "OK", '
                                '"fixes": [{"i": 2, "t": ""}, {"i": 5, "t": " marcher "}], '
                                '"line_starts": [4]}'
                            )
                        }
                    ]
                }
            }
        ]
    }
    monkeypatch.setattr(gemini_review.httpx, "post", lambda *a, **kw: fake_resp)

    res = gemini_review.review_song_lyrics(song_dir, title="Oui ou Non", artist="Angèle")
    assert res["skipped"] is False
    assert res["fixes_applied"] == 2

    out = txt.read_text(encoding="utf-8").splitlines()
    # Duplicate ' de ' removed
    assert not any("18 2 10" in l for l in out)
    # Missing space before 'marcher ' added
    assert ": 30 2 10  marcher " in out


def test_deterministic_missing_space_and_no_dangling_pronoun_split(tmp_path: Path) -> None:
    lines = [
        "#TITLE:Demo",
        ": 10 2 10  feras",
        ": 14 2 10 marcher ",
        ": 18 2 10  mul",
        ": 22 2 10 ti ",
    ]
    fixed = gemini_review._fix_missing_spaces_from_reference(lines, "Demain tu me feras marcher\nmulti")
    assert fixed == 1
    assert lines[2] == ": 14 2 10  marcher "
    assert lines[4] == ": 22 2 10 ti "

    txt = tmp_path / "dangling.txt"
    words = ["voulais ", "faire ", "des ", "stories ", "qui ", "t'étaient ", "dédiées ", "je ", "sais ", "pas ", "te ", "dire ", "pourquoi "]
    txt.write_text(
        "#TITLE:Dangling\n"
        + "".join(f": {i * 4} 2 10 {w}\n" for i, w in enumerate(words))
        + "E\n",
        encoding="utf-8",
    )
    split_long_phrases(txt, max_notes=9, max_chars=45)
    out = txt.read_text(encoding="utf-8").splitlines()
    je_idx = next(i for i, l in enumerate(out) if l.endswith(" je "))
    # Must NOT place '-' right after 'je '
    assert not out[je_idx + 1].startswith("- ")


def test_lyrics_lookup_bundle_and_language_detection(monkeypatch) -> None:
    from app.services import lyrics_lookup

    lrc = "[00:14.50] Ma journée est passée\n[00:18.00][00:45.20] C'est oui ou bien c'est non\n[00:22.00] Je ne sais pas\n"
    parsed = lyrics_lookup.parse_synced_lrc(lrc)
    assert len(parsed) == 4
    assert parsed[0] == {"time": 14.5, "text": "Ma journée est passée"}
    assert parsed[1]["time"] == 18.0
    assert parsed[3]["time"] == 45.2

    assert lyrics_lookup.detect_lyrics_language("Je ne sais pas mais tout est dans la vie pour nous avec toi") == "fr"
    assert lyrics_lookup.detect_lyrics_language("You know that I have the love for you and all my life") == "en"

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = [
        {"artistName": "Angèle", "trackName": "Oui ou Non", "plainLyrics": "just plain", "syncedLyrics": ""},
        {"artistName": "Angèle", "trackName": "Oui ou Non", "plainLyrics": "Ma journée est passée\nJe ne sais pas dire pourquoi", "syncedLyrics": lrc},
    ]
    monkeypatch.setattr(lyrics_lookup.httpx, "get", lambda *a, **kw: fake_resp)
    bundle = lyrics_lookup.fetch_reference_lyrics_bundle("Angèle", "Oui ou Non")
    assert bundle is not None
    assert len(bundle["synced_lines"]) == 4
    assert bundle["language_hint"] == "fr"


def test_lrclib_align_synced_offset_and_plain_fuzzy() -> None:
    from app.services.processors import lrclib_align

    synced = [
        {"time": 10.0, "text": "Ma journée est passée à une vitesse"},
        {"time": 14.0, "text": "Pas mis le nez dehors et pas lavée"},
        {"time": 18.0, "text": "Ah ça je déteste batterie faible"},
    ]
    # Simulate a +14.5s YouTube video intro offset
    whisper_segs = [
        {"start": 24.5, "end": 28.0, "text": "Ma journée est passée à une vitesse"},
        {"start": 28.5, "end": 32.0, "text": "Pas mis nez dehors et pas lavée"},
        {"start": 32.5, "end": 36.0, "text": "Ah ça je déteste batterie faible"},
    ]
    offset = lrclib_align.compute_synced_offset(whisper_segs, synced)
    assert offset == 14.5

    forced, mode = lrclib_align.build_forced_segments(whisper_segs, {"synced_lines": synced}, 120.0)
    assert mode == "synced_lrc"
    assert len(forced) == 3
    assert abs(forced[0]["start"] - 24.35) < 0.05

    # Reject mismatched LRC with high MAD
    bad_whisper = [
        {"start": 5.0, "end": 9.0, "text": "Ma journée est passée à une vitesse"},
        {"start": 28.5, "end": 32.0, "text": "Pas mis nez dehors et pas lavée"},
        {"start": 50.0, "end": 54.0, "text": "Ah ça je déteste batterie faible"},
    ]
    assert lrclib_align.compute_synced_offset(bad_whisper, synced) is None

    # Fallback to plain_fuzzy text replacement
    plain_bundle = {"plain_lyrics": "Ma journée est passée\nPas mis le nez dehors\nJe sais pas dire pourquoi", "synced_lines": []}
    fuzzy_segs = [{"start": 1.0, "end": 4.0, "text": "Ma journee est passee"}]
    patched, mode2 = lrclib_align.build_forced_segments(fuzzy_segs, plain_bundle, 60.0)
    assert mode2 == "plain_fuzzy"
    assert patched[0]["text"] == "Ma journée est passée"


def test_align_line_breaks_to_reference(tmp_path: Path) -> None:
    from app.services.txt_cleanup import align_line_breaks_to_reference

    txt = tmp_path / "ref_breaks.txt"
    txt.write_text(
        "\n".join(
            [
                "#TITLE:Demo",
                ": 0 4 10 Ma ",
                ": 4 4 10 jour",
                ": 8 4 10 née ",
                ": 12 4 10 ~ ",
                ": 16 4 10 Pas ",
                "- 20",
                ": 20 4 10 mis ",
                ": 24 4 10 le ",
                ": 28 4 10 nez ",
                ": 32 4 10 dehors ",
                ": 36 4 10 Je ",
                ": 40 4 10 sais ",
                ": 44 4 10 pas ",
                "E",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    ref = "Ma journée\nPas mis le nez dehors\nJe sais pas"
    breaks = align_line_breaks_to_reference(txt, ref)
    assert breaks == 2
    out = txt.read_text(encoding="utf-8").splitlines()
    # Old misplaced break '- 20' removed; break after '~ ' (beat 16) and after 'dehors ' (beat 36)
    assert "- 20" not in out
    assert "- 16" in out
    assert "- 36" in out
    # Must NOT split inside 'jour' + 'née '
    jour_idx = next(i for i, l in enumerate(out) if l.endswith(" jour"))
    assert not out[jour_idx + 1].startswith("- ")


def test_cover_lookup_similarity_filter(tmp_path: Path, monkeypatch) -> None:
    from app.services import cover_lookup

    fake_img = b"\xff\xd8\xff\xe0" + b"0" * 3000

    def fake_get(url, *args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        if "api.deezer.com" in url:
            resp.json.return_value = {
                "data": [
                    {
                        "artist": {"name": "Mylène Farmer"},
                        "title": "Désenchantée",
                        "album": {"cover_xl": "https://cdn.example/bad.jpg"},
                    },
                    {
                        "artist": {"name": "Amir"},
                        "title": "J'ai cherché",
                        "album": {"cover_xl": "https://cdn.example/good.jpg"},
                    },
                ]
            }
        elif "good.jpg" in url:
            resp.content = fake_img
        else:
            resp.content = b""
            resp.json.return_value = {"results": []}
        return resp

    monkeypatch.setattr(cover_lookup.httpx, "get", fake_get)
    song_dir = tmp_path / "Amir - J'ai cherché"
    song_dir.mkdir()
    txt = song_dir / "Amir - J'ai cherché.txt"
    txt.write_text("#TITLE:J'ai cherché\n#ARTIST:Amir\n: 0 4 10 La \nE\n", encoding="utf-8")

    cover_name = cover_lookup.apply_official_cover(song_dir, "Amir", "J'ai cherché")
    assert cover_name == "Amir - J'ai cherché [CO].jpg"
    assert (song_dir / cover_name).read_bytes() == fake_img
    assert f"#COVER:{cover_name}" in txt.read_text(encoding="utf-8")


def test_media_normalize_strips_version_1_2_0_and_ensures_mp3_header(tmp_path: Path) -> None:
    from app.services.media_normalize import normalize_ultrastar_media

    song_dir = tmp_path / "Artist - Compat"
    song_dir.mkdir()
    (song_dir / "song.mp3").write_bytes(b"fake-mp3")
    txt = song_dir / "song.txt"
    txt.write_text("#VERSION:1.2.0\n#TITLE:Compat\n#AUDIO:song.mp3\n: 0 4 10 la \nE\n", encoding="utf-8")

    normalize_ultrastar_media(song_dir)
    content = txt.read_text(encoding="utf-8")
    assert "#VERSION:" not in content
    assert "#MP3:song.mp3" in content


def test_local_regeneration_and_overwrite_promotion_preserves_review_score(tmp_path: Path, monkeypatch) -> None:
    import json
    from fastapi.testclient import TestClient
    from app import main as app_main
    from app.services.library import query_library_page

    staging = tmp_path / "staging"
    library = tmp_path / "library"
    config = tmp_path / "config"
    song_dir = library / "Amir - J'ai cherché"
    song_dir.mkdir(parents=True)
    (song_dir / "song.txt").write_text("#TITLE:J'ai cherché\n#ARTIST:Amir\n#MP3:song.mp3\n#VOCALS:song [Vocals].mp3\n#COMMENT:Généré par IA (UltraStar Studio)\n: 0 4 10 la \nE\n", encoding="utf-8")
    (song_dir / "song.mp3").write_bytes(b"full-mix")
    (song_dir / "song [Vocals].mp3").write_bytes(b"vocals-only")

    monkeypatch.setattr(settings, "staging_dir", staging)
    monkeypatch.setattr(settings, "library_dir", library)
    monkeypatch.setattr(settings, "config_dir", config)

    local_mgr = JobManager(staging_dir=staging)
    monkeypatch.setattr(app_main, "job_manager", local_mgr)
    monkeypatch.setattr(app_main, "search_youtube", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("YouTube should not be called")))

    with TestClient(app_main.app) as client:
        local_mgr.stop()
        r = client.post("/api/library/Amir%20-%20J%27ai%20cherch%C3%A9/regenerate")
        assert r.status_code == 201
        job = r.json()
        assert job["source_library_folder"] == "Amir - J'ai cherché"
        assert job["disable_separation"] is True
        assert job["local_input_path"] is not None
        assert Path(job["local_input_path"]).is_file()

    # Overwrite promotion must update folder in-place and preserve review.json
    job_dir = staging / job["folder_name"]
    (job_dir / "song.txt").write_text("#TITLE:J'ai cherché\n#ARTIST:Amir\n#MP3:song.mp3\n#COMMENT:Généré par IA (UltraStar Studio)\n: 0 4 10 new \nE\n", encoding="utf-8")
    (job_dir / "review.json").write_text(json.dumps({"score": 6, "used_reference_lyrics": True}), encoding="utf-8")

    dest = promote_staging_to_library(job_dir, "Amir - J'ai cherché", library_dir=library, overwrite=True)
    assert dest.name == "Amir - J'ai cherché"
    assert not (library / "Amir - J'ai cherché (2)").exists()
    assert (dest / "review.json").is_file()

    monkeypatch.setattr(settings, "library_dir", library)
    page = query_library_page(low_score_only=True, force_refresh=True)
    assert page["low_score_count"] == 1
    assert page["total"] == 1
    assert page["items"][0].review_score == 6


def test_search_marks_existing_library_duplicates(tmp_path: Path, monkeypatch) -> None:
    from fastapi.testclient import TestClient
    from app import main as app_main
    from app.models import YouTubeSearchResult

    library = tmp_path / "library"
    song_dir = library / "OrelSan - La Terre est Ronde"
    song_dir.mkdir(parents=True)
    (song_dir / "song.txt").write_text("#TITLE:La Terre est Ronde\n#ARTIST:OrelSan\n: 0 4 10 la \nE\n", encoding="utf-8")

    monkeypatch.setattr(settings, "staging_dir", tmp_path / "staging")
    monkeypatch.setattr(settings, "library_dir", library)
    monkeypatch.setattr(settings, "config_dir", tmp_path / "config")

    async def fake_search(q: str, max_results: int = 5):
        return [
            YouTubeSearchResult(id="1", title="OrelSan - La Terre est Ronde [Clip officiel]", channel="OrelSan", url="https://youtube.com/watch?v=1"),
            YouTubeSearchResult(id="2", title="Angèle - Balance ton quoi", channel="Angèle", url="https://youtube.com/watch?v=2"),
        ]

    monkeypatch.setattr(app_main, "search_youtube", fake_search)

    with TestClient(app_main.app) as client:
        r = client.get("/api/search?q=orelsan")
        assert r.status_code == 200
        data = r.json()
        assert data[0]["in_library"] is True
        assert data[0]["library_folder"] == "OrelSan - La Terre est Ronde"
        assert data[1]["in_library"] is False
