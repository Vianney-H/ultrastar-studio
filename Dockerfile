FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    git \
    curl \
    libsndfile1 \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/ultrastar-studio

# Install uv and UltraSinger (CPU build by default from pyproject.toml)
# Pin numpy<2.1 so wheels do not require x86-64-v2 on virtualized kvm64 CPUs
RUN pip install --no-cache-dir uv && \
    git clone --depth 1 https://github.com/rakuri255/UltraSinger.git /opt/ultrasinger && \
    uv pip install --system -e /opt/ultrasinger && \
    uv pip install --system "numpy<2.1"

COPY requirements.txt .
RUN uv pip install --system -r requirements.txt

COPY app/ ./app/

ENV STAGING_DIR=/data/staging \
    LIBRARY_DIR=/data/library \
    CONFIG_DIR=/config \
    ULTRASINGER_DIR=/opt/ultrasinger \
    PROCESSOR_DRIVER=ultrasinger_local \
    PORT=8080

VOLUME ["/data/staging", "/data/library", "/config"]

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8080/api/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
