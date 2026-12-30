import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import settings
from app.models import (
    CreateJobRequest,
    JobRecord,
    JobStatus,
    LibrarySong,
    ShiftGapRequest,
    UpdateSettingsRequest,
    UpdateSongMetadataRequest,
    YouTubeSearchResult,
)
from app.services.gemini_review import review_song_lyrics
from app.services.library import (
    delete_library_song,
    list_library_songs,
    parse_ultrastar_headers,
    promote_staging_to_library,
    query_library_page,
    shift_song_gap,
    update_library_song_metadata,
)
from app.services.media_normalize import normalize_ultrastar_media
from app.services.metadata import clean_youtube_metadata
from app.services.notify import send_gotify
from app.services.runtime_settings import (
    get_public_settings,
    load_runtime_settings,
    save_runtime_settings,
)
from app.services.usdb import check_usdb
from app.services.worker import JobManager
from app.services.youtube import search_youtube

STATIC_DIR = Path(__file__).parent / "static"
job_manager = JobManager()


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.staging_dir.mkdir(parents=True, exist_ok=True)
    settings.library_dir.mkdir(parents=True, exist_ok=True)
    settings.config_dir.mkdir(parents=True, exist_ok=True)
    load_runtime_settings()
    job_manager.start()
    asyncio.create_task(asyncio.to_thread(list_library_songs, None, False))
    yield
    job_manager.stop()


app = FastAPI(title="UltraStar Studio", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def no_cache_static(request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/") or request.url.path == "/sw.js":
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def _safe_resolve(base: Path, rel_path: str) -> Path:
    resolved_base = base.resolve()
    target = (resolved_base / rel_path).resolve()
    if resolved_base not in target.parents and target != resolved_base:
        raise HTTPException(status_code=400, detail="Invalid file path")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return target


@app.get("/", response_class=HTMLResponse)
async def index() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "index.html",
        headers={"Cache-Control": "no-cache, must-revalidate"},
    )


@app.get("/sw.js")
async def service_worker() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache, must-revalidate"},
    )


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "driver": settings.processor_driver}


@app.get("/api/settings")
async def api_get_settings() -> dict[str, object]:
    return get_public_settings()


@app.patch("/api/settings")
async def api_update_settings(req: UpdateSettingsRequest) -> dict[str, object]:
    updates = req.model_dump(exclude_none=True)
    save_runtime_settings(updates)
    return get_public_settings()


@app.post("/api/settings/test-gotify")
async def api_test_gotify() -> dict[str, object]:
    ok, detail = await asyncio.to_thread(
        send_gotify,
        "UltraStar Studio — Test",
        "Les notifications Gotify fonctionnent !",
        5,
    )
    return {"ok": ok, "detail": detail}


def _norm_lookup_key(artist: str | None, title: str | None) -> tuple[str, str]:
    import re
    a = re.sub(r"[^\w]+", " ", (artist or "").lower()).strip()
    t = re.sub(r"[^\w]+", " ", (title or "").lower()).strip()
    return a, t


@app.get("/api/search", response_model=list[YouTubeSearchResult])
async def api_search(q: str = Query(..., min_length=1)) -> list[YouTubeSearchResult]:
    try:
        results = await search_youtube(q, max_results=5)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"YouTube search failed: {exc}") from exc

    songs = await asyncio.to_thread(list_library_songs, None, False)
    lib_index: dict[tuple[str, str], str] = {}
    for s in songs:
        key = _norm_lookup_key(s.artist, s.title)
        if key[1]:
            lib_index[key] = s.folder_name
    for item in results:
        c_artist, c_title = clean_youtube_metadata(item.title, item.channel)
        match_folder = lib_index.get(_norm_lookup_key(c_artist, c_title))
        if match_folder:
            item.in_library = True
            item.library_folder = match_folder
    return results


@app.get("/api/usdb/check")
async def api_usdb_check(q: str = Query(..., min_length=1)) -> dict[str, object]:
    return await check_usdb(q)


@app.get("/api/jobs", response_model=list[JobRecord])
async def api_list_jobs() -> list[JobRecord]:
    return job_manager.list_jobs()


@app.post("/api/jobs", response_model=JobRecord, status_code=201)
async def api_create_job(req: CreateJobRequest) -> JobRecord:
    return job_manager.create_job(req)


@app.post("/api/jobs/promote-ready")
async def api_promote_all_ready() -> dict[str, object]:
    promoted: list[str] = []
    for job in job_manager.list_jobs():
        if job.status != JobStatus.READY:
            continue
        found = job_manager.get_job(job.id)
        if not found:
            continue
        _, job_dir = found
        target_name = job_manager.get_target_library_name(job)
        dest = promote_staging_to_library(
            job_dir, target_name, overwrite=bool(job.source_library_folder)
        )
        try:
            update_library_song_metadata(dest, title=job.title, artist=job.artist)
        except FileNotFoundError:
            pass
        promoted.append(dest.name)
    return {"status": "promoted", "count": len(promoted), "folders": promoted}


@app.post("/api/jobs/{job_id}/promote")
async def api_promote_job(job_id: str, folder_name: str | None = None) -> dict[str, str]:
    found = job_manager.get_job(job_id)
    if not found:
        raise HTTPException(status_code=404, detail="Job not found")
    job, job_dir = found
    if job.status != JobStatus.READY:
        raise HTTPException(
            status_code=409,
            detail=f"Job is not ready yet (current status: {job.status.value})",
        )
    target_name = folder_name or job_manager.get_target_library_name(job)
    dest = promote_staging_to_library(
        job_dir, target_name, overwrite=bool(job.source_library_folder)
    )
    try:
        update_library_song_metadata(dest, title=job.title, artist=job.artist)
    except FileNotFoundError:
        pass
    return {"status": "promoted", "library_folder": dest.name}


@app.delete("/api/jobs/{job_id}")
async def api_delete_job(job_id: str) -> dict[str, str]:
    if not job_manager.delete_job(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    return {"status": "deleted"}


@app.post("/api/jobs/{job_id}/retry", response_model=JobRecord)
async def api_retry_job(job_id: str) -> JobRecord:
    job = job_manager.retry_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.post("/api/jobs/{job_id}/force-start", response_model=JobRecord)
async def api_force_start_job(job_id: str) -> JobRecord:
    try:
        job = job_manager.force_start_job(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.post("/api/jobs/{job_id}/shift-gap")
async def api_shift_job_gap(job_id: str, req: ShiftGapRequest) -> dict[str, int]:
    found = job_manager.get_job(job_id)
    if not found:
        raise HTTPException(status_code=404, detail="Job not found")
    _, job_dir = found
    try:
        new_gap = await asyncio.to_thread(shift_song_gap, job_dir, req.delta_ms)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"gap": new_gap}


@app.post("/api/jobs/{job_id}/review")
async def api_review_job(job_id: str) -> dict[str, object]:
    found = job_manager.get_job(job_id)
    if not found:
        raise HTTPException(status_code=404, detail="Job not found")
    job, job_dir = found
    try:
        return await asyncio.to_thread(review_song_lyrics, job_dir, job.title, job.artist or "")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/jobs/{job_id}/files/{file_path:path}")
async def api_job_file(job_id: str, file_path: str) -> FileResponse:
    found = job_manager.get_job(job_id)
    if not found:
        raise HTTPException(status_code=404, detail="Job not found")
    _, job_dir = found
    target = _safe_resolve(job_dir, file_path)
    return FileResponse(target)


@app.get("/api/library", response_model=list[LibrarySong])
async def api_list_library(refresh: bool = False) -> list[LibrarySong]:
    return await asyncio.to_thread(list_library_songs, None, refresh)


@app.get("/api/library/page")
async def api_list_library_page(
    q: str = "",
    offset: int = Query(0, ge=0),
    limit: int = Query(48, ge=1, le=200),
    issues_only: bool = False,
    ai_only: bool = False,
    low_score_only: bool = False,
    refresh: bool = False,
) -> dict[str, object]:
    return await asyncio.to_thread(
        query_library_page, q, offset, limit, issues_only, ai_only, low_score_only, refresh
    )


@app.get("/api/library/{folder_name}/files/{file_path:path}")
async def api_library_file(folder_name: str, file_path: str) -> FileResponse:
    song_dir = _safe_resolve_dir(settings.library_dir, folder_name)
    target = _safe_resolve(song_dir, file_path)
    return FileResponse(target)


@app.patch("/api/library/{folder_name}")
async def api_update_library_song(
    folder_name: str, req: UpdateSongMetadataRequest
) -> dict[str, str]:
    song_dir = _safe_resolve_dir(settings.library_dir, folder_name)
    try:
        await asyncio.to_thread(
            update_library_song_metadata, song_dir, req.title, req.artist, req.language
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"status": "updated"}


@app.delete("/api/library/{folder_name}")
async def api_delete_library_song(folder_name: str) -> dict[str, str]:
    song_dir = _safe_resolve_dir(settings.library_dir, folder_name)
    await asyncio.to_thread(delete_library_song, song_dir)
    return {"status": "deleted"}


class UpdateRawTxtRequest(BaseModel):
    content: str


@app.post("/api/library/{folder_name}/shift-gap")
async def api_shift_library_gap(folder_name: str, req: ShiftGapRequest) -> dict[str, int]:
    song_dir = _safe_resolve_dir(settings.library_dir, folder_name)
    try:
        new_gap = await asyncio.to_thread(shift_song_gap, song_dir, req.delta_ms)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"gap": new_gap}


@app.put("/api/library/{folder_name}/txt")
async def api_update_library_txt(folder_name: str, req: UpdateRawTxtRequest) -> dict[str, str]:
    song_dir = _safe_resolve_dir(settings.library_dir, folder_name)
    txt_files = list(song_dir.glob("*.txt"))
    if not txt_files:
        for child in sorted(song_dir.iterdir()):
            if child.is_dir():
                sub = list(child.glob("*.txt"))
                if sub:
                    txt_files = sub
                    break
    if not txt_files:
        raise HTTPException(status_code=404, detail="Fichier .txt introuvable")
    content = req.content.replace("\r\n", "\n")
    if not content.endswith("\n"):
        content += "\n"
    await asyncio.to_thread(txt_files[0].write_text, content, "utf-8")
    headers = await asyncio.to_thread(parse_ultrastar_headers, txt_files[0])
    return {"status": "saved", "gap": headers.get("GAP", "0")}


@app.post("/api/library/{folder_name}/review")
async def api_review_library_song(folder_name: str) -> dict[str, object]:
    song_dir = _safe_resolve_dir(settings.library_dir, folder_name)
    txt_files = list(song_dir.glob("*.txt"))
    headers = parse_ultrastar_headers(txt_files[0]) if txt_files else {}
    title = headers.get("TITLE") or folder_name
    artist = headers.get("ARTIST") or ""
    try:
        return await asyncio.to_thread(review_song_lyrics, song_dir, title, artist)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/library/{folder_name}/normalize-media")
async def api_normalize_library_song(folder_name: str) -> dict[str, object]:
    song_dir = _safe_resolve_dir(settings.library_dir, folder_name)
    try:
        return await asyncio.to_thread(normalize_ultrastar_media, song_dir)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/library/{folder_name}/regenerate", response_model=JobRecord, status_code=201)
async def api_regenerate_library_song(folder_name: str) -> JobRecord:
    song_dir = _safe_resolve_dir(settings.library_dir, folder_name)
    txt_files = list(song_dir.glob("*.txt"))
    headers = parse_ultrastar_headers(txt_files[0]) if txt_files else {}
    title = headers.get("TITLE") or folder_name
    artist = headers.get("ARTIST") or ""
    video_url = (headers.get("VIDEOURL") or "").strip()

    audio_exts = {".mp3", ".ogg", ".wav", ".m4a", ".opus"}
    song_files = sorted(f for f in song_dir.iterdir() if f.is_file())
    vocals_path: Path | None = None
    v_hdr = (headers.get("VOCALS") or "").strip()
    if v_hdr and (song_dir / v_hdr).is_file():
        vocals_path = song_dir / v_hdr
    else:
        vocals_path = next(
            (f for f in song_files if "[vocals]" in f.name.lower() and f.suffix.lower() in audio_exts),
            None,
        )

    main_audio_path: Path | None = None
    a_hdr = (headers.get("MP3") or headers.get("AUDIO") or "").strip()
    if a_hdr and (song_dir / a_hdr).is_file():
        main_audio_path = song_dir / a_hdr
    else:
        main_audio_path = next(
            (
                f
                for f in song_files
                if f.suffix.lower() in audio_exts
                and "[vocals]" not in f.name.lower()
                and "[instrumental]" not in f.name.lower()
                and "[karaoke]" not in f.name.lower()
            ),
            None,
        )

    local_src = vocals_path or main_audio_path
    if local_src is not None:
        return job_manager.create_job(
            CreateJobRequest(
                query=f"{artist} - {title}".strip(" -"),
                youtube_url=video_url or f"local://{song_dir.name}",
                title=title,
                artist=artist or None,
                source_library_folder=song_dir.name,
                disable_separation=bool(vocals_path),
            ),
            local_source_file=local_src,
        )

    if not video_url:
        query = f"{artist} - {title}".strip(" -")
        results = await search_youtube(query, max_results=1)
        if not results:
            raise HTTPException(status_code=404, detail="Aucune vidéo YouTube trouvée pour régénérer")
        video_url = results[0].url

    return job_manager.create_job(
        CreateJobRequest(
            query=f"{artist} - {title}".strip(" -"),
            youtube_url=video_url,
            title=title,
            artist=artist or None,
            source_library_folder=song_dir.name,
        )
    )


def _safe_resolve_dir(base: Path, name: str) -> Path:
    resolved_base = base.resolve()
    target = (resolved_base / name).resolve()
    if resolved_base not in target.parents:
        raise HTTPException(status_code=400, detail="Invalid folder name")
    if not target.is_dir():
        raise HTTPException(status_code=404, detail="Song folder not found")
    return target
