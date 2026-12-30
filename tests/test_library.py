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
