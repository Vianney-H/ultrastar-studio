from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable

from app.models import JobStatus

ProgressCallback = Callable[[JobStatus, int, str], None]


class SongProcessor(ABC):
    """Base interface for local or remote UltraStar song generation drivers."""

    name: str = "base"

    @abstractmethod
    def process(
        self,
        youtube_url: str,
        output_dir: Path,
        on_progress: ProgressCallback,
        title: str = "",
        artist: str = "",
        local_input_path: Path | None = None,
        disable_separation: bool = False,
        language_hint: str | None = None,
        ref_json_path: Path | None = None,
    ) -> None:
        """Generate an UltraStar song package inside output_dir."""
