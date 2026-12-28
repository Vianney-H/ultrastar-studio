import httpx

from app.config import settings


def send_gotify(title: str, message: str, priority: int = 5) -> tuple[bool, str]:
    """Send a push notification via Gotify if configured."""
    url = settings.gotify_url.strip().rstrip("/")
    token = settings.gotify_token.strip()
    if not url or not token:
        return False, "GOTIFY_URL ou GOTIFY_TOKEN non configuré"
    try:
        resp = httpx.post(
            f"{url}/message",
            headers={"X-Gotify-Key": token},
            json={"title": title, "message": message, "priority": priority},
            timeout=5.0,
        )
        if resp.status_code >= 400:
            return False, f"HTTP {resp.status_code}: {resp.text[:200]}"
        return True, "Notification envoyée"
    except Exception as exc:
        return False, str(exc)
