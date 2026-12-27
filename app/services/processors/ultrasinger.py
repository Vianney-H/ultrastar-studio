import subprocess
import sys
from pathlib import Path

from app.config import settings
from app.models import JobStatus
from app.services.processors.base import ProgressCallback, SongProcessor


class UltraSingerLocalProcessor(SongProcessor):
    """Runs rakuri255/UltraSinger locally as a subprocess."""

    name = "ultrasinger_local"

    def process(
        self,
        youtube_url: str,
        output_dir: Path,
        on_progress: ProgressCallback,
    ) -> None:
        entrypoint = settings.ultrasinger_dir / "src" / "UltraSinger.py"
        if not entrypoint.exists():
            entrypoint = settings.ultrasinger_dir / "UltraSinger.py"
        if not entrypoint.exists():
            raise FileNotFoundError(
                f"UltraSinger entrypoint not found under {settings.ultrasinger_dir}"
            )

        cmd = [
            sys.executable,
            str(entrypoint),
            "-i",
            youtube_url,
            "-o",
            str(output_dir),
            "--whisper",
            settings.whisper_model,
        ]
        if settings.force_cpu:
            cmd.append("--force_cpu")

        log_path = output_dir / "process.log"
        on_progress(JobStatus.DOWNLOADING, 10, "Téléchargement depuis YouTube")

        with log_path.open("w", encoding="utf-8") as log_file:
            proc = subprocess.Popen(
                cmd,
                cwd=str(entrypoint.parent),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                log_file.write(line)
                log_file.flush()
                self._map_log_to_progress(line, on_progress)

            return_code = proc.wait()
            if return_code != 0:
                raise RuntimeError(
                    f"UltraSinger exited with code {return_code}. Check process.log for details."
                )

    @staticmethod
    def _map_log_to_progress(line: str, on_progress: ProgressCallback) -> None:
        lower = line.lower()
        if "demucs" in lower or "separat" in lower:
            on_progress(JobStatus.SEPARATING, 35, "Séparation voix / instrumentale (Demucs)")
        elif "whisper" in lower or "transcrib" in lower:
            on_progress(JobStatus.TRANSCRIBING, 60, "Génération des paroles (Whisper)")
        elif "crepe" in lower or "pitch" in lower or "midi" in lower:
            on_progress(JobStatus.PITCHING, 85, "Détection des notes et création du .txt")
