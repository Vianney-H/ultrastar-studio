from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field


class JobStatus(str, Enum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    SEPARATING = "separating"
    TRANSCRIBING = "transcribing"
    PITCHING = "pitching"
    REVIEWING = "reviewing"
    READY = "ready"
    FAILED = "failed"


class YouTubeSearchResult(BaseModel):
    id: str
    title: str
    channel: Optional[str] = None
    duration_seconds: Optional[int] = None
    thumbnail: Optional[str] = None
    url: str
    in_library: bool = False
    library_folder: Optional[str] = None


class CreateJobRequest(BaseModel):
    query: str = Field(..., min_length=1, description="Original song query")
    youtube_url: str = Field(..., min_length=5, description="Selected YouTube URL")
    title: Optional[str] = None
    artist: Optional[str] = None
    source_library_folder: Optional[str] = None
    local_input_path: Optional[str] = None
    disable_separation: bool = False


class JobRecord(BaseModel):
    id: str
    folder_name: str
    query: str
    youtube_url: str
    title: str
    artist: Optional[str] = None
    source_library_folder: Optional[str] = None
    local_input_path: Optional[str] = None
    disable_separation: bool = False
    review_score: Optional[int] = None
    review_summary: Optional[str] = None
    used_reference_lyrics: bool = False
    alignment_mode: Optional[str] = None
    status: JobStatus = JobStatus.QUEUED
    progress: int = 0
    step_label: str = "En attente dans la file"
    driver: str = "ultrasinger_local"
    error: Optional[str] = None
    last_log_line: Optional[str] = None
    files: list[str] = Field(default_factory=list)
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    started_at: Optional[str] = None
    updated_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class LibrarySong(BaseModel):
    folder_name: str
    title: str
    artist: str
    language: Optional[str] = None
    bpm: Optional[str] = None
    year: Optional[str] = None
    genre: Optional[str] = None
    gap: Optional[str] = None
    comment: Optional[str] = None
    ai_generated: bool = False
    review_score: Optional[int] = None
    used_reference_lyrics: Optional[bool] = None
    issues: list[str] = Field(default_factory=list)
    txt_file: Optional[str] = None
    audio_file: Optional[str] = None
    video_file: Optional[str] = None
    cover_file: Optional[str] = None
    files: list[str] = Field(default_factory=list)


class UpdateSongMetadataRequest(BaseModel):
    title: Optional[str] = None
    artist: Optional[str] = None
    language: Optional[str] = None


class ShiftGapRequest(BaseModel):
    delta_ms: int = Field(..., ge=-60000, le=60000)


class UpdateSettingsRequest(BaseModel):
    processor_driver: Optional[str] = None
    whisper_model: Optional[str] = None
    force_cpu: Optional[bool] = None
    gotify_url: Optional[str] = None
    gotify_token: Optional[str] = None
    modal_endpoint_url: Optional[str] = None
    modal_auth_token: Optional[str] = None
    gemini_api_key: Optional[str] = None
    auto_promote_min_score: Optional[int] = Field(default=None, ge=0, le=10)
