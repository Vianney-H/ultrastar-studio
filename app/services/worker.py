import json
import queue
import re
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

import yt_dlp

from app.config import settings
from app.models import CreateJobRequest, JobRecord, JobStatus
from app.services.cover_lookup import apply_official_cover
from app.services.gemini_review import review_song_lyrics
from app.services.library import (
    _find_song_dir,
    parse_ultrastar_headers,
    promote_staging_to_library,
    sanitize_folder_name,
    update_library_song_metadata,
)
from app.services.lyrics_lookup import fetch_reference_lyrics_bundle
from app.services.media_normalize import normalize_ultrastar_media
from app.services.metadata import clean_youtube_metadata
from app.services.notify import send_gotify
from app.services.processors.registry import get_processor
from app.services.txt_cleanup import align_line_breaks_to_reference
from app.services.youtube import search_youtube_sync

STATUS_FILENAME = "status.json"
HEADER_RE = re.compile(r"^#([A-Z0-9_]+):(.*)$")
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
AUDIO_EXTS = {".mp3", ".ogg", ".wav", ".m4a", ".opus"}
VIDEO_EXTS = {".mp4", ".mkv", ".webm"}


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", value.lower()).strip("-")
    return slug[:48] or "song"


def _collect_relative_files(job_dir: Path) -> list[str]:
    files: list[str] = []
    for item in sorted(job_dir.rglob("*")):
        if not item.is_file():
            continue
        rel = item.relative_to(job_dir)
        if item.name == STATUS_FILENAME or item.name.startswith("."):
            continue
        if any(part.startswith("_") for part in rel.parts):
            continue
        files.append(str(rel))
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


def _upsert_txt_headers(txt_path: Path, updates: dict[str, str]) -> None:
    """Update or insert #KEY:VALUE headers in an UltraStar .txt file."""
    clean_updates = {k.upper(): v for k, v in updates.items() if v}
    if not clean_updates or not txt_path.is_file():
        return
    lines = txt_path.read_text(encoding="utf-8", errors="replace").splitlines()
    out: list[str] = []
    seen: set[str] = set()
    inserted = False
    for line in lines:
        m = HEADER_RE.match(line.strip())
        if m:
            key = m.group(1).upper()
            if key in clean_updates:
                out.append(f"#{key}:{clean_updates[key]}")
                seen.add(key)
                continue
        elif not inserted and line.strip() and not line.strip().startswith("#"):
            for k, v in clean_updates.items():
                if k not in seen:
                    out.append(f"#{k}:{v}")
                    seen.add(k)
            inserted = True
        out.append(line)
    if not inserted:
        for k, v in clean_updates.items():
            if k not in seen:
                out.append(f"#{k}:{v}")
    txt_path.write_text("\n".join(out) + "\n", encoding="utf-8")


def _detect_alignment_mode(job_dir: Path) -> str:
    log_path = job_dir / "process.log"
    if not log_path.is_file():
        return "whisper"
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "whisper"
    if "Forced alignment applied (synced_lrc" in text:
        return "synced_lrc"
    if "Forced alignment applied (plain_fuzzy" in text:
        return "plain_fuzzy"
    return "whisper"


def _find_prefetched_media(job_dir: Path) -> Path | None:
    prefetch_dir = job_dir / "_prefetch"
    if not prefetch_dir.is_dir():
        return None
    for item in sorted(prefetch_dir.iterdir()):
        if not item.is_file():
            continue
        if item.name.endswith((".part", ".ytdl")) or item.name.startswith("."):
            continue
        if item.suffix.lower() in (VIDEO_EXTS | AUDIO_EXTS) and item.stat().st_size > 1024:
            return item
    return None


def _restore_library_media(job: JobRecord, job_dir: Path) -> None:
    """Restore existing audio/video/cover assets from source_library_folder after local regen."""
    if not job.source_library_folder:
        return
    src_lib = settings.library_dir / job.source_library_folder
    if not src_lib.is_dir():
        return

    target_dir = _find_song_dir(job_dir)
    txt_files = sorted(target_dir.glob("*.txt"))
    txt_path = txt_files[0] if txt_files else None

    src_txts = sorted(src_lib.glob("*.txt"))
    src_headers = parse_ultrastar_headers(src_txts[0]) if src_txts else {}

    header_updates: dict[str, str] = {}
    if src_headers.get("VIDEOURL"):
        header_updates["VIDEOURL"] = src_headers["VIDEOURL"]
    elif job.youtube_url.startswith("http"):
        header_updates["VIDEOURL"] = job.youtube_url

    src_files = sorted(f for f in src_lib.iterdir() if f.is_file())
    # Identify assets from source library
    main_audio_name = src_headers.get("MP3")
    if not main_audio_name or not (src_lib / main_audio_name).is_file():
        main_audio_name = next(
            (
                f.name
                for f in src_files
                if f.suffix.lower() in AUDIO_EXTS
                and "[vocals]" not in f.name.lower()
                and "[instrumental]" not in f.name.lower()
                and "[karaoke]" not in f.name.lower()
            ),
            None,
        )
    vocals_name = src_headers.get("VOCALS")
    if not vocals_name or not (src_lib / vocals_name).is_file():
        vocals_name = next(
            (f.name for f in src_files if "[vocals]" in f.name.lower() and f.suffix.lower() in AUDIO_EXTS),
            None,
        )
    inst_name = src_headers.get("INSTRUMENTAL")
    if not inst_name or not (src_lib / inst_name).is_file():
        inst_name = next(
            (
                f.name
                for f in src_files
                if ("[instrumental]" in f.name.lower() or "[karaoke]" in f.name.lower())
                and f.suffix.lower() in AUDIO_EXTS
            ),
            None,
        )
    video_name = src_headers.get("VIDEO")
    if not video_name or not (src_lib / video_name).is_file():
        video_name = next((f.name for f in src_files if f.suffix.lower() in VIDEO_EXTS), None)
    cover_name = src_headers.get("COVER")
    if not cover_name or not (src_lib / cover_name).is_file():
        cover_name = next((f.name for f in src_files if f.suffix.lower() in IMAGE_EXTS), None)

    for key, fname in (
        ("MP3", main_audio_name),
        ("AUDIO", main_audio_name),
        ("VOCALS", vocals_name),
        ("INSTRUMENTAL", inst_name),
        ("VIDEO", video_name),
        ("COVER", cover_name),
    ):
        if not fname:
            continue
        src_file = src_lib / fname
        if src_file.is_file():
            dst_file = target_dir / fname
            if src_file.resolve() != dst_file.resolve():
                shutil.copy2(src_file, dst_file)
            header_updates[key] = fname

    if txt_path and header_updates:
        _upsert_txt_headers(txt_path, header_updates)


class JobManager:
    """Manages queued/active/completed jobs inside STAGING_DIR with external status.json files."""

    def __init__(self, staging_dir: Path | None = None) -> None:
        self._custom_staging_dir: Path | None = staging_dir
        if self._custom_staging_dir is not None:
            self._custom_staging_dir.mkdir(parents=True, exist_ok=True)
        self._queue: queue.Queue[str] = queue.Queue()
        self._prefetch_queue: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        self._active_ids: set[str] = set()
        self._prefetch_events: dict[str, threading.Event] = {}
        self._worker_thread: threading.Thread | None = None
        self._prefetch_thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    @property
    def staging_dir(self) -> Path:
        return self._custom_staging_dir or settings.staging_dir

    def start(self) -> None:
        """Start background worker + prefetcher threads and re-enqueue unfinished jobs."""
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        for job in self.list_jobs():
            if job.status in {
                JobStatus.QUEUED,
                JobStatus.DOWNLOADING,
                JobStatus.SEPARATING,
                JobStatus.TRANSCRIBING,
                JobStatus.PITCHING,
                JobStatus.REVIEWING,
            }:
                self._update_status(
                    job.id,
                    JobStatus.QUEUED,
                    0,
                    "Ré-enfilé après redémarrage",
                )
                self._queue.put(job.id)
                if job.youtube_url.startswith("http") and not job.local_input_path:
                    self._prefetch_queue.put(job.id)

        if self._worker_thread is None or not self._worker_thread.is_alive():
            self._stop_event.clear()
            self._worker_thread = threading.Thread(
                target=self._run_loop, name="ultrastar-worker", daemon=True
            )
            self._worker_thread.start()
        if self._prefetch_thread is None or not self._prefetch_thread.is_alive():
            self._prefetch_thread = threading.Thread(
                target=self._prefetch_loop, name="ultrastar-prefetch", daemon=True
            )
            self._prefetch_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._queue.put("")
        self._prefetch_queue.put("")

    def create_job(
        self,
        req: CreateJobRequest,
        local_source_file: Path | None = None,
    ) -> JobRecord:
        job_id = uuid.uuid4().hex[:8]
        clean_artist, clean_title = clean_youtube_metadata(
            req.title or req.query, req.artist
        )
        folder_name = f"{job_id}_{_slugify(f'{clean_artist}-{clean_title}')}"
        job_dir = self.staging_dir / folder_name
        job_dir.mkdir(parents=True, exist_ok=True)

        local_input_path = req.local_input_path
        if local_source_file is not None and local_source_file.is_file():
            local_dir = job_dir / "_local_input"
            local_dir.mkdir(parents=True, exist_ok=True)
            safe_base = sanitize_folder_name(f"{clean_artist} - {clean_title}".strip(" -"))
            dst = local_dir / f"{safe_base}{local_source_file.suffix}"
            shutil.copy2(local_source_file, dst)
            local_input_path = str(dst)

        job = JobRecord(
            id=job_id,
            folder_name=folder_name,
            query=req.query,
            youtube_url=req.youtube_url,
            title=clean_title,
            artist=clean_artist,
            driver=settings.processor_driver,
            source_library_folder=req.source_library_folder,
            local_input_path=local_input_path,
            disable_separation=req.disable_separation,
        )
        self._write_job(job_dir, job)
        self._queue.put(job_id)
        if (
            self._prefetch_thread is not None
            and self._prefetch_thread.is_alive()
            and job.youtube_url.startswith("http")
            and not job.local_input_path
        ):
            self._prefetch_queue.put(job_id)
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
        if not self.staging_dir.is_dir():
            return None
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
        if (
            self._prefetch_thread is not None
            and self._prefetch_thread.is_alive()
            and job.youtube_url.startswith("http")
            and not job.local_input_path
        ):
            self._prefetch_queue.put(job_id)
        return job

    def delete_job(self, job_id: str) -> bool:
        found = self.get_job(job_id)
        if not found:
            return False
        _, job_dir = found
        shutil.rmtree(job_dir, ignore_errors=True)
        return True

    def get_target_library_name(self, job: JobRecord) -> str:
        if job.source_library_folder:
            return sanitize_folder_name(job.source_library_folder)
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

    def _update_job_fields(self, job_id: str, **fields) -> None:
        with self._lock:
            found = self.get_job(job_id)
            if not found:
                return
            job, job_dir = found
            for k, v in fields.items():
                if hasattr(job, k):
                    setattr(job, k, v)
            self._write_job(job_dir, job)

    def _prefetch_loop(self) -> None:
        while not self._stop_event.is_set():
            job_id = self._prefetch_queue.get()
            if not job_id or self._stop_event.is_set():
                continue
            with self._lock:
                if job_id in self._active_ids:
                    continue
                found = self.get_job(job_id)
                if not found:
                    continue
                job, job_dir = found
                if job.status != JobStatus.QUEUED or job.local_input_path:
                    continue
                if not job.youtube_url.startswith("http"):
                    continue
                if _find_prefetched_media(job_dir) is not None:
                    continue
                ev = threading.Event()
                self._prefetch_events[job_id] = ev

            prefetch_dir = job_dir / "_prefetch"
            try:
                prefetch_dir.mkdir(parents=True, exist_ok=True)
                safe_name = sanitize_folder_name(f"{job.artist or ''} - {job.title}".strip(" -"))
                ydl_opts = {
                    "format": "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
                    "merge_output_format": "mp4",
                    "quiet": True,
                    "no_warnings": True,
                    "outtmpl": str(prefetch_dir / f"{safe_name}.%(ext)s"),
                }
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    ydl.download([job.youtube_url])
            except Exception:
                if prefetch_dir.is_dir():
                    for item in prefetch_dir.iterdir():
                        if item.name.endswith((".part", ".ytdl")):
                            item.unlink(missing_ok=True)
            finally:
                with self._lock:
                    self._prefetch_events.pop(job_id, None)
                ev.set()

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
            with self._lock:
                ev = self._prefetch_events.get(job_id)
            if ev is not None:
                self._update_status(
                    job_id,
                    JobStatus.DOWNLOADING,
                    8,
                    "Finalisation du pré-téléchargement YouTube",
                )
                ev.wait(timeout=120)

            found = self.get_job(job_id)
            if not found:
                return
            job, job_dir = found

            local_input: Path | None = None
            if job.local_input_path and Path(job.local_input_path).is_file():
                local_input = Path(job.local_input_path)
            else:
                local_input = _find_prefetched_media(job_dir)

            ref_bundle = fetch_reference_lyrics_bundle(job.artist or "", job.title)
            ref_json_path: Path | None = None
            language_hint: str | None = None
            if ref_bundle:
                ref_json_path = job_dir / ".reference_lyrics.json"
                ref_json_path.write_text(
                    json.dumps(ref_bundle, ensure_ascii=False), encoding="utf-8"
                )
                language_hint = ref_bundle.get("language_hint")

            try:
                processor = get_processor(job.driver)
                try:
                    processor.process(
                        youtube_url=job.youtube_url,
                        output_dir=job_dir,
                        on_progress=lambda st, pct, lbl: self._update_status(
                            job_id, st, pct, lbl
                        ),
                        title=job.title,
                        artist=job.artist or "",
                        local_input_path=local_input,
                        disable_separation=job.disable_separation,
                        language_hint=language_hint,
                        ref_json_path=ref_json_path,
                    )
                except Exception as first_exc:
                    if local_input is not None or not self._try_age_fallback(
                        job, job_dir, processor, first_exc, language_hint, ref_json_path
                    ):
                        raise

                # Clean temporary download/input staging dirs
                shutil.rmtree(job_dir / "_prefetch", ignore_errors=True)
                shutil.rmtree(job_dir / "_local_input", ignore_errors=True)

                alignment_mode = _detect_alignment_mode(job_dir)
                target_dir = _find_song_dir(job_dir)

                if job.source_library_folder:
                    _restore_library_media(job, job_dir)
                else:
                    if job.youtube_url.startswith("http"):
                        for txt_path in target_dir.glob("*.txt"):
                            headers = parse_ultrastar_headers(txt_path)
                            if not headers.get("VIDEOURL"):
                                _upsert_txt_headers(txt_path, {"VIDEOURL": job.youtube_url})

                self._update_status(
                    job_id,
                    JobStatus.PITCHING,
                    92,
                    "Conversion MP3 / H.264 (compatibilité UltraStar 2020)",
                )
                normalize_ultrastar_media(job_dir)

                if not job.source_library_folder:
                    apply_official_cover(job_dir, job.artist or "", job.title)

                if ref_bundle and ref_bundle.get("plain_lyrics"):
                    for txt_path in target_dir.glob("*.txt"):
                        align_line_breaks_to_reference(txt_path, str(ref_bundle["plain_lyrics"]))

                review_score: int | None = None
                review_summary: str | None = None
                used_ref = bool(ref_bundle)
                review_path = job_dir / "review.json"
                if settings.gemini_api_key.strip():
                    self._update_status(
                        job_id,
                        JobStatus.REVIEWING,
                        95,
                        "Revue IA des paroles (Gemini)",
                    )
                    try:
                        review_res = review_song_lyrics(job_dir, job.title, job.artist or "")
                        if not review_res.get("skipped"):
                            raw_score = review_res.get("score")
                            if isinstance(raw_score, (int, float)):
                                review_score = int(round(raw_score))
                            review_summary = str(review_res.get("summary") or "")
                            used_ref = bool(review_res.get("used_reference_lyrics")) or used_ref
                            review_res["alignment_mode"] = alignment_mode
                            review_path.write_text(
                                json.dumps(review_res, indent=2, ensure_ascii=False),
                                encoding="utf-8",
                            )
                    except Exception:
                        pass

                if not review_path.is_file():
                    review_path.write_text(
                        json.dumps(
                            {
                                "skipped": True,
                                "score": review_score,
                                "summary": review_summary or "",
                                "fixes_applied": 0,
                                "used_reference_lyrics": used_ref,
                                "alignment_mode": alignment_mode,
                            },
                            indent=2,
                            ensure_ascii=False,
                        ),
                        encoding="utf-8",
                    )

                self._update_job_fields(
                    job_id,
                    alignment_mode=alignment_mode,
                    review_score=review_score,
                    review_summary=review_summary,
                    used_reference_lyrics=used_ref,
                )

                # Optional auto-promote for high-confidence LRCLIB-backed tracks
                if (
                    settings.auto_promote_min_score > 0
                    and used_ref
                    and review_score is not None
                    and review_score >= settings.auto_promote_min_score
                ):
                    target_name = self.get_target_library_name(job)
                    dest = promote_staging_to_library(
                        job_dir,
                        target_name,
                        overwrite=bool(job.source_library_folder),
                    )
                    try:
                        update_library_song_metadata(dest, title=job.title, artist=job.artist)
                    except FileNotFoundError:
                        pass
                    send_gotify(
                        "UltraStar Studio — Ajouté auto",
                        f"« {job.title} » (score IA {review_score}/10) a été ajouté automatiquement à la bibliothèque.",
                    )
                    return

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
        self,
        job: JobRecord,
        job_dir: Path,
        processor,
        exc: Exception,
        language_hint: str | None = None,
        ref_json_path: Path | None = None,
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
            title=job.title,
            artist=job.artist or "",
            language_hint=language_hint,
            ref_json_path=ref_json_path,
        )
        return True
