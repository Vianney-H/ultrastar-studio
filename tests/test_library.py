from pathlib import Path

from app.models import CreateJobRequest, JobStatus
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
