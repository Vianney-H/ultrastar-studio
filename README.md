# UltraStar Studio

Self-hosted, containerized web application to search songs on YouTube, automatically generate UltraStar karaoke files (lyrics, timestamps, pitch notes, audio/video, cover art) using [`rakuri255/UltraSinger`](https://github.com/rakuri255/UltraSinger), review ongoing jobs in an external staging folder, and organize your UltraStar library.

## Features

- **YouTube Search & Duplicate Check**: Search by song name (`Artist - Title`) or paste a direct YouTube URL, with automatic duplicate detection against your existing library and a quick lookup link on `usdb.animux.de`.
- **External Staging Folder (`/data/staging`)**: Every queued or active job has its own folder with `status.json` and `process.log` visible outside the container.
- **Mobile-First PWA UI**: Bottom navigation bar on mobile, desktop segmented tabs, synthetic job list with live progress & ETA, detail modal (logs, `.txt` preview, audio/video player, target folder rename, force-start, retry), and installable as a PWA.
- **Library Management (`/data/library`)**: Fast cached & paginated library browser with cover thumbnails, AI-generated badge (`#COMMENT` / `#CREATOR` tags), audio playback, metadata editing (`#TITLE`, `#ARTIST`, `#LANGUAGE`), and deletion.
- **Optional Notifications & Cloud GPU**: Gotify push notifications on completion/failure, and an optional serverless NVIDIA T4 GPU driver via [Modal.com](https://modal.com) (`modal_worker.py`).

---

## Quick Start (Docker Compose)

Create a `docker-compose.yml` file (or copy [`compose.yaml`](compose.yaml)):

```yaml
services:
  ultrastar-studio:
    image: ghcr.io/vianney-h/ultrastar-studio:main
    container_name: ultrastar-studio
    restart: unless-stopped
    ports:
      - "8080:8080"
    environment:
      STAGING_DIR: /data/staging
      LIBRARY_DIR: /data/library
      CONFIG_DIR: /config
      PROCESSOR_DRIVER: ultrasinger_local
      WHISPER_MODEL: small
      FORCE_CPU: "true"
      # Optional: Gotify push notifications
      # GOTIFY_URL: http://your-gotify-host:8185
      # GOTIFY_TOKEN: your-app-token
    volumes:
      - ./data/staging:/data/staging
      - ./data/library:/data/library
      - ./data/config:/config
    healthcheck:
      test: ["CMD", "curl", "-fsS", "http://127.0.0.1:8080/api/health"]
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 15s
```

Start the container:

```bash
mkdir -p data/staging data/library data/config
docker compose up -d
```

Open `http://localhost:8080` in your browser (or install it as a PWA when served over HTTPS).

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `STAGING_DIR` | `/data/staging` | Directory for ongoing jobs and `status.json` files |
| `LIBRARY_DIR` | `/data/library` | Path to your UltraStar song library |
| `CONFIG_DIR` | `/config` | Directory for persistent `settings.json` |
| `PROCESSOR_DRIVER` | `ultrasinger_local` | Processing driver (`ultrasinger_local` or `modal_gpu`) |
| `WHISPER_MODEL` | `small` | Whisper model size (`tiny`, `base`, `small`, `medium`, `large`) |
| `FORCE_CPU` | `true` | Run PyTorch/UltraSinger on CPU (`false` for CUDA GPU) |
| `GOTIFY_URL` | `""` | Optional Gotify server URL for job completion alerts |
| `GOTIFY_TOKEN` | `""` | Optional Gotify application token |
| `MODAL_ENDPOINT_URL` | `""` | Endpoint URL when `PROCESSOR_DRIVER=modal_gpu` |
| `MODAL_AUTH_TOKEN` | `""` | Optional shared token for the Modal endpoint |

---

## Offloading to Cloud GPU (Modal.com)

If your server has no GPU and CPU processing is too slow, you can offload generation to a serverless NVIDIA T4 GPU on Modal.com:

```bash
pip install modal
modal setup
modal deploy modal_worker.py
```

Then set `PROCESSOR_DRIVER=modal_gpu` and `MODAL_ENDPOINT_URL=<your-modal-endpoint-url>` in your `docker-compose.yml`.

---

## Local Development & Tests

Build and run from source:

```bash
cp .env.example .env
docker compose -f compose.yaml -f docker-compose.dev.yml up --build
```

Run unit tests:

```bash
pip install -r requirements.txt
pytest -v
```

---

## Disclaimer

This project is intended for **personal, self-hosted use**. You are responsible for complying with copyright laws and third-party terms of service in your jurisdiction. Do not expose this service publicly without proper access controls.
