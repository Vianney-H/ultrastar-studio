import httpx

from app.config import settings


def send_gotify(title: str, message: str, priority: int = 5) -> None:
    """Send a push notification via Gotify if configured."""
    url = settings.gotify_url.strip().rstrip("/")
    token = settings.gotify_token.strip()
    if not url or not token:
        return
    try:
        httpx.post(
            f"{url}/message",
            headers={"X-Gotify-Key": token},
            json={"title": title, "message": message, "priority": priority},
            timeout=5.0,
        )
    except Exception:
        pass
