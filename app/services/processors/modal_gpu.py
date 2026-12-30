import io
import tarfile
from pathlib import Path

import httpx

from app.config import settings
from app.models import JobStatus
from app.services.processors.base import ProgressCallback, SongProcessor


class ModalGpuProcessor(SongProcessor):
    """Offloads UltraSinger processing to a Modal.com serverless GPU endpoint."""

    name = "modal_gpu"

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
        endpoint = settings.modal_endpoint_url.strip()
        if not endpoint:
            raise ValueError("MODAL_ENDPOINT_URL must be set when PROCESSOR_DRIVER=modal_gpu")

        on_progress(JobStatus.DOWNLOADING, 15, "Envoi vers le GPU cloud (Modal)")
        payload = {
            "youtube_url": youtube_url,
            "whisper_model": settings.whisper_model,
        }
        if settings.modal_auth_token.strip():
            payload["auth_token"] = settings.modal_auth_token.strip()

        on_progress(JobStatus.SEPARATING, 45, "Traitement GPU cloud en cours (Demucs + Whisper + Pitch)")
        with httpx.Client(timeout=900.0) as client:
            resp = client.post(endpoint, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(f"Modal GPU error ({resp.status_code}): {resp.text[:500]}")

        on_progress(JobStatus.PITCHING, 90, "Extraction des fichiers générés")
        base_resolved = output_dir.resolve()
        with tarfile.open(fileobj=io.BytesIO(resp.content), mode="r:gz") as tar:
            for member in tar.getmembers():
                if not member.isfile():
                    continue
                target = (base_resolved / member.name).resolve()
                if base_resolved not in target.parents:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                extracted = tar.extractfile(member)
                if extracted is not None:
                    target.write_bytes(extracted.read())
