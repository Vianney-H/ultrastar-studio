"""Optional Modal.com serverless GPU worker for UltraStar Studio.

Deploy once with:
    pip install modal
    modal setup
    modal deploy modal_worker.py

Then set PROCESSOR_DRIVER=modal_gpu and MODAL_ENDPOINT_URL=<printed-url>
in your UltraStar Studio environment.
"""

import io
import os
import subprocess
import tarfile
import tempfile
from pathlib import Path

import modal

app = modal.App("ultrastar-studio-gpu")

image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("ffmpeg", "git", "curl", "libsndfile1", "build-essential")
    .pip_install("uv", "fastapi[standard]")
    .run_commands(
        "git clone --depth 1 https://github.com/rakuri255/UltraSinger.git /opt/ultrasinger",
        "uv pip install --system -e /opt/ultrasinger",
    )
)


@app.function(image=image, gpu="T4", timeout=900)
@modal.fastapi_endpoint(method="POST")
def generate(payload: dict):
    from fastapi import HTTPException, Response

    expected_token = os.environ.get("MODAL_AUTH_TOKEN", "").strip()
    if expected_token and payload.get("auth_token") != expected_token:
        raise HTTPException(status_code=401, detail="Unauthorized")

    youtube_url = payload.get("youtube_url")
    whisper_model = payload.get("whisper_model", "small")
    if not youtube_url:
        raise HTTPException(status_code=400, detail="youtube_url is required")

    with tempfile.TemporaryDirectory() as tmp:
        out_dir = Path(tmp) / "output"
        out_dir.mkdir(parents=True, exist_ok=True)
        entrypoint = Path("/opt/ultrasinger/src/UltraSinger.py")
        cmd = [
            "python3",
            str(entrypoint),
            "-i",
            youtube_url,
            "-o",
            str(out_dir),
            "--whisper",
            whisper_model,
            "--metadata_source",
            "tags",
        ]
        res = subprocess.run(cmd, cwd=str(entrypoint.parent), capture_output=True, text=True)
        if res.returncode != 0:
            raise HTTPException(
                status_code=500,
                detail=f"UltraSinger failed ({res.returncode}): {res.stderr[-1000:]}",
            )

        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for item in out_dir.rglob("*"):
                if item.is_file() and "cache" not in item.parts:
                    tar.add(item, arcname=str(item.relative_to(out_dir)))
        return Response(content=buf.getvalue(), media_type="application/gzip")
