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
    ) -> None:
        """Generate an UltraStar song package inside output_dir."""
