import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "static"


def test_index_has_no_es_module_scripts() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert 'type="module"' not in html
    assert "karaoke.js" in html
    assert "app.js" in html


def test_karaoke_js_is_iife_scoped() -> None:
    karaoke_js = (STATIC_DIR / "karaoke.js").read_text(encoding="utf-8").strip()
    assert "(() => {" in karaoke_js
    assert karaoke_js.endswith("})();")


def test_all_js_get_element_by_id_exist() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    combined = html + "\n" + app_js
    defined_ids = set(re.findall(r'id=["\']([^"\']+)["\']', combined))
    referenced_ids = set(re.findall(r'document\.getElementById\(["\']([^"\']+)["\']\)', app_js))
    missing = sorted(referenced_ids - defined_ids)
    assert missing == [], f"Missing DOM IDs referenced in app.js: {missing}"


def test_static_no_store_headers_and_endpoints(tmp_path: Path, monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "staging_dir", tmp_path / "staging")
    monkeypatch.setattr(settings, "library_dir", tmp_path / "library")
    monkeypatch.setattr(settings, "config_dir", tmp_path / "config")

    with TestClient(app) as client:
        for path in ("/", "/sw.js", "/static/app.js", "/static/karaoke.js"):
            resp = client.get(path)
            assert resp.status_code == 200, f"{path} failed"
            assert "no-store" in resp.headers.get("cache-control", "").lower(), f"{path} missing no-store"

        assert client.get("/api/health").status_code == 200
        assert client.get("/api/settings").status_code == 200
        assert client.get("/api/jobs").status_code == 200
        page = client.get("/api/library/page")
        assert page.status_code == 200
        assert page.json()["total_all"] == 0


def test_job_manager_respects_dynamic_settings_without_root_data(tmp_path: Path, monkeypatch) -> None:
    from app.config import settings
    from app.services.worker import JobManager

    mgr = JobManager()
    dynamic_staging = tmp_path / "dynamic-staging"
    monkeypatch.setattr(settings, "staging_dir", dynamic_staging)
    assert mgr.staging_dir == dynamic_staging
    assert mgr.get_job("missing") is None
