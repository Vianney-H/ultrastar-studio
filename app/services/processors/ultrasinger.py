import re
import subprocess
import sys
from pathlib import Path

from app.config import settings
from app.models import JobStatus
from app.services.processors.base import ProgressCallback, SongProcessor

TQDM_PCT_RE = re.compile(r"\b(\d{1,3})%\|")


class UltraSingerLocalProcessor(SongProcessor):
    """Runs rakuri255/UltraSinger locally as a subprocess."""

    name = "ultrasinger_local"

    def __init__(self) -> None:
        self._stage = JobStatus.DOWNLOADING
        self._last_pct = 10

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

        ultrasinger_args = [
            str(entrypoint),
            "-i",
            youtube_url,
            "-o",
            str(output_dir),
            "--whisper",
            settings.whisper_model,
            "--metadata_source",
            "tags",
        ]
        if settings.force_cpu:
            ultrasinger_args.append("--force_cpu")

        # Disable MKLDNN/oneDNN when running on CPU so virtualized kvm64 CPUs
        # do not crash in F.conv1d with "RuntimeError: could not create a primitive".
        bootstrap = (
            "import runpy, sys, torch; "
            "torch.backends.mkldnn.enabled = False; "
            f"sys.argv = {ultrasinger_args!r}; "
            f"runpy.run_path({str(entrypoint)!r}, run_name='__main__')"
        )
        cmd = [sys.executable, "-c", bootstrap]

        log_path = output_dir / "process.log"
        self._stage = JobStatus.DOWNLOADING
        self._last_pct = 10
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
                if "NNPACK.cpp" in line:
                    continue
                log_file.write(line)
                log_file.flush()
                self._map_log_to_progress(line, on_progress)

            return_code = proc.wait()
            if return_code != 0:
                raise RuntimeError(
                    f"UltraSinger exited with code {return_code}. Check process.log for details."
                )

    def _map_log_to_progress(self, line: str, on_progress: ProgressCallback) -> None:
        lower = line.lower()
        if "demucs" in lower or "separat" in lower:
            if self._stage != JobStatus.SEPARATING:
                self._stage = JobStatus.SEPARATING
                self._last_pct = 35
                on_progress(JobStatus.SEPARATING, 35, "Séparation voix / instrumentale (Demucs)")
            return
        if "whisper" in lower or "transcrib" in lower:
            if self._stage != JobStatus.TRANSCRIBING:
                self._stage = JobStatus.TRANSCRIBING
                self._last_pct = 60
                on_progress(JobStatus.TRANSCRIBING, 60, "Génération des paroles (Whisper)")
            return
        if "crepe" in lower or "pitch" in lower or "midi" in lower:
            if self._stage != JobStatus.PITCHING:
                self._stage = JobStatus.PITCHING
                self._last_pct = 85
                on_progress(JobStatus.PITCHING, 85, "Détection des notes et création du .txt")
            return

        match = TQDM_PCT_RE.search(line)
        if match:
            sub_pct = min(100, max(0, int(match.group(1))))
            if self._stage == JobStatus.SEPARATING:
                mapped = 35 + int(sub_pct * 0.23)
                if mapped > self._last_pct:
                    self._last_pct = mapped
                    on_progress(JobStatus.SEPARATING, mapped, f"Séparation voix / instrumentale ({sub_pct}%)")
            elif self._stage == JobStatus.TRANSCRIBING:
                mapped = 60 + int(sub_pct * 0.23)
                if mapped > self._last_pct:
                    self._last_pct = mapped
                    on_progress(JobStatus.TRANSCRIBING, mapped, f"Génération des paroles ({sub_pct}%)")
