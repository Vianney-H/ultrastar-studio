from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    staging_dir: Path = Path("/data/staging")
    library_dir: Path = Path("/data/library")
    config_dir: Path = Path("/config")
    ultrasinger_dir: Path = Path("/opt/ultrasinger")
    processor_driver: str = "ultrasinger_local"
    whisper_model: str = "small"
    force_cpu: bool = True
    port: int = 8080
    gotify_url: str = ""
    gotify_token: str = ""
    modal_endpoint_url: str = ""
    modal_auth_token: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    auto_promote_min_score: int = 0


settings = Settings()
