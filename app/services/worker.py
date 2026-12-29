import queue
import re
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.config import settings
from app.models import CreateJobRequest, JobRecord, JobStatus
from app.services.gemini_review import review_song_lyrics
from app.services.library import sanitize_folder_name
from app.services.media_normalize import normalize_ultrastar_media
from app.services.metadata import clean_youtube_metadata
from app.services.notify import send_gotify
from app.services.processors.registry import get_processor
from app.services.youtube import search_youtube_sync

STATUS_FILENAME = "status.json"


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", value.lower()).strip("-")
    return slug[:48] or "song"


def _collect_relative_files(job_dir: Path) -> list[str]:
    files: list[str] = []
    for item in sorted(job_dir.rglob("*")):
        if item.is_file() and item.name != STATUS_FILENAME:
            files.append(str(item.relative_to(job_dir)))
    return files


def _read_last_log_line(job_dir: Path) -> str | None:
    log_path = job_dir / "process.log"
    if not log_path.is_file():
        return None
    try:
        with log_path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 2048))
            chunk = f.read().decode("utf-8", errors="replace")
        for line in reversed(chunk.replace("\r", "\n").splitlines()):
            cleaned = line.strip()
            if cleaned and "NNPACK.cpp" not in cleaned:
                return cleaned[:160]
    except OSError:
        return None
    return None


class JobManager:
    """Manages queued/active/completed jobs inside STAGING_DIR with external status.json files."""

    def __init__(self, staging_dir: Path | None = None) -> None:
        self.staging_dir = staging_dir or settings.staging_dir
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        self._queue: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        self._active_ids: set[str] = set()
        self._worker_thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    def start(self) -> None:
        """Start background worker thread and re-enqueue unfinished jobs."""
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        for job in self.list_jobs():
            if job.status in {
                JobStatus.QUEUED,
                JobStatus.DOWNLOADING,
                JobStatus.SEPARATING,
                JobStatus.TRANSCRIBING,
                JobStatus.PITCHING,
            }:
                self._update_status(
                    job.id,
                    JobStatus.QUEUED,
                    0,
                    "Ré-enfilé après redémarrage",
                )
                self._queue.put(job.id)

        if self._worker_thread is None or not self._worker_thread.is_alive():
            self._stop_event.clear()
            self._worker_thread = threading.Thread(
                target=self._run_loop, name="ultrastar-worker", daemon=True
            )
            self._worker_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._queue.put("")

    def create_job(self, req: CreateJobRequest) -> JobRecord:
        job_id = uuid.uuid4().hex[:8]
        clean_artist, clean_title = clean_youtube_metadata(
            req.title or req.query, req.artist
        )
        folder_name = f"{job_id}_{_slugify(f'{clean_artist}-{clean_title}')}"
        job_dir = self.staging_dir / folder_name
        job_dir.mkdir(parents=True, exist_ok=True)

        job = JobRecord(
            id=job_id,
            folder_name=folder_name,
            query=req.query,
            youtube_url=req.youtube_url,
            title=clean_title,
            artist=clean_artist,
            driver=settings.processor_driver,
        )
        self._write_job(job_dir, job)
        self._queue.put(job_id)
        return job

    def list_jobs(self) -> list[JobRecord]:
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        jobs: list[JobRecord] = []
        for entry in sorted(self.staging_dir.iterdir(), reverse=True):
            if not entry.is_dir():
                continue
            status_path = entry / STATUS_FILENAME
            if not status_path.exists():
                continue
            try:
                job = JobRecord.model_validate_json(status_path.read_text(encoding="utf-8"))
                job.files = _collect_relative_files(entry)
                job.last_log_line = _read_last_log_line(entry)
                jobs.append(job)
            except Exception:
                continue
        jobs.sort(key=lambda j: j.created_at, reverse=True)
        return jobs

    def get_job(self, job_id: str) -> tuple[JobRecord, Path] | None:
        for entry in self.staging_dir.iterdir():
            if not entry.is_dir():
                continue
            status_path = entry / STATUS_FILENAME
            if not status_path.exists():
                continue
            try:
                job = JobRecord.model_validate_json(status_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if job.id == job_id:
                job.files = _collect_relative_files(entry)
                job.last_log_line = _read_last_log_line(entry)
                return job, entry
        return None

    def retry_job(self, job_id: str) -> JobRecord | None:
        with self._lock:
            found = self.get_job(job_id)
            if not found:
                return None
            job, job_dir = found
            job.status = JobStatus.QUEUED
            job.progress = 0
            job.step_label = "Relancé dans la file d'attente"
            job.error = None
            job.started_at = None
            self._write_job(job_dir, job)
        self._queue.put(job_id)
        return job

    def delete_job(self, job_id: str) -> bool:
        found = self.get_job(job_id)
        if not found:
            return False
        _, job_dir = found
        shutil.rmtree(job_dir, ignore_errors=True)
        return True

    def get_target_library_name(self, job: JobRecord) -> str:
        if job.artist and job.title:
            return sanitize_folder_name(f"{job.artist} - {job.title}")
        return sanitize_folder_name(job.title)

    def force_start_job(self, job_id: str) -> JobRecord | None:
        """Start a queued job immediately in a parallel worker thread."""
        with self._lock:
            found = self.get_job(job_id)
            if not found:
                return None
            job, job_dir = found
            if job.status != JobStatus.QUEUED or job_id in self._active_ids:
                raise ValueError(f"Job is not queued (status: {job.status.value})")
            self._active_ids.add(job_id)
            job.status = JobStatus.DOWNLOADING
            job.progress = 5
            job.step_label = "Démarrage forcé"
            job.started_at = datetime.now(timezone.utc).isoformat()
            self._write_job(job_dir, job)
        threading.Thread(
            target=self._process_job,
            args=(job_id,),
            name=f"ultrastar-force-{job_id}",
            daemon=True,
        ).start()
        return job

    def _write_job(self, job_dir: Path, job: JobRecord) -> None:
        job.updated_at = datetime.now(timezone.utc).isoformat()
        job.files = _collect_relative_files(job_dir)
        tmp_path = job_dir / f".{STATUS_FILENAME}.tmp"
        tmp_path.write_text(job.model_dump_json(indent=2), encoding="utf-8")
        tmp_path.replace(job_dir / STATUS_FILENAME)

    def _update_status(
        self,
        job_id: str,
        status: JobStatus,
        progress: int,
        step_label: str,
        error: str | None = None,
    ) -> None:
        with self._lock:
            found = self.get_job(job_id)
            if not found:
                return
            job, job_dir = found
            job.status = status
            job.progress = progress
            job.step_label = step_label
            job.error = error
            self._write_job(job_dir, job)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            job_id = self._queue.get()
            if not job_id or self._stop_event.is_set():
                continue
            with self._lock:
                if job_id in self._active_ids:
                    continue
                found = self.get_job(job_id)
                if not found:
                    continue
                job, job_dir = found
                if job.status != JobStatus.QUEUED:
                    continue
                self._active_ids.add(job_id)
                job.started_at = datetime.now(timezone.utc).isoformat()
                self._write_job(job_dir, job)
            self._process_job(job_id)

    def _process_job(self, job_id: str) -> None:
        try:
            found = self.get_job(job_id)
            if not found:
                return
            job, job_dir = found
            try:
                processor = get_processor(job.driver)
                try:
                    processor.process(
                        youtube_url=job.youtube_url,
                        output_dir=job_dir,
                        on_progress=lambda st, pct, lbl: self._update_status(
                            job_id, st, pct, lbl
                        ),
                    )
                except Exception as first_exc:
                    if not self._try_age_fallback(job, job_dir, processor, first_exc):
                        raise
                self._update_status(
                    job_id,
                    JobStatus.PITCHING,
                    92,
                    "Conversion MP3 / H.264 (compatibilité UltraStar)",
                )
                normalize_ultrastar_media(job_dir)
                if settings.gemini_api_key.strip():
                    self._update_status(
                        job_id,
                        JobStatus.REVIEWING,
                        95,
                        "Revue IA des paroles (Gemini)",
                    )
                    try:
                        review_song_lyrics(job_dir, job.title, job.artist or "")
                    except Exception:
                        pass
                self._update_status(
                    job_id,
                    JobStatus.READY,
                    100,
                    "Prêt à être déplacé dans la bibliothèque",
                )
                send_gotify(
                    "UltraStar Studio — Prêt",
                    f"La chanson « {job.title} » est prête à être déplacée dans la bibliothèque.",
                )
            except Exception as exc:
                self._update_status(
                    job_id,
                    JobStatus.FAILED,
                    job.progress,
                    "Échec du traitement",
                    error=str(exc),
                )
                send_gotify(
                    "UltraStar Studio — Échec",
                    f"Erreur sur « {job.title} » : {exc}",
                    priority=7,
                )
        finally:
            with self._lock:
                self._active_ids.discard(job_id)

    def _try_age_fallback(
        self, job: JobRecord, job_dir: Path, processor, exc: Exception
    ) -> bool:
        """If YouTube failed with an age gate, retry once on an audio/alternate upload."""
        log_path = job_dir / "process.log"
        if not log_path.is_file():
            return False
        log_tail = log_path.read_text(encoding="utf-8", errors="replace")[-4000:].lower()
        if "confirm your age" not in log_tail and "age" not in str(exc).lower():
            return False

        query = f"{job.artist or ''} {job.title} audio".strip()
        candidates = search_youtube_sync(query, max_results=5)
        alt = next((c for c in candidates if c.url != job.youtube_url), None)
        if not alt:
            return False

        with self._lock:
            job.youtube_url = alt.url
            job.step_label = "Restriction d'âge — essai sur version audio"
            self._write_job(job_dir, job)

        processor.process(
            youtube_url=alt.url,
            output_dir=job_dir,
            on_progress=lambda st, pct, lbl: self._update_status(job.id, st, pct, lbl),
        )
        return True
