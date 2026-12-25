"""Tests for FastAPI endpoints."""

from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from backend.sources.base import SourceAccessReport


def test_health_endpoint(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["db_mode"] == "sqlite_dev"
    assert data["db_ok"] is True


def test_status_endpoint(client: TestClient) -> None:
    resp = client.get("/api/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["database"]["mode"] == "sqlite_dev"
    assert data["sarvam"]["configured"] is False
    assert len(data["registered_sources"]) == 7
    assert len(data["registered_tools"]) == 16


def test_sources_endpoint(client: TestClient) -> None:
    resp = client.get("/api/sources")
    assert resp.status_code == 200
    data = resp.json()
    assert data["count"] == 7
    keys = {s["key"] for s in data["sources"]}
    assert keys == {"google", "reddit", "github", "youtube", "linkedin", "google_scholar", "kaggle"}


def test_browser_status_and_setup_mocked(client: TestClient) -> None:
    resp = client.get("/api/browser/status")
    assert resp.status_code == 200
    assert resp.json()["profile"]["max_concurrent_tabs"] == 3

    with patch(
        "backend.browser.manager.BrowserManager.launch_setup_session",
        new=AsyncMock(return_value={"status": "setup_browser_open", "headless": False, "opened_urls": []}),
    ):
        setup_resp = client.post("/api/browser/setup", json={})
        assert setup_resp.status_code == 200
        assert setup_resp.json()["status"] == "setup_browser_open"


def test_browser_check_persists_status(client: TestClient) -> None:
    mock_reports = [
        SourceAccessReport(
            source_key="github",
            name="GitHub",
            base_url="https://github.com",
            requires_auth=False,
            status="authenticated",
            is_authenticated=True,
            detail="Signed in",
        )
    ]
    with patch(
        "backend.sources.registry.SourceRegistry.check_all",
        new=AsyncMock(return_value=mock_reports),
    ):
        resp = client.post("/api/browser/check", json={"sources": ["github"]})
        assert resp.status_code == 200
        assert resp.json()["checked_count"] == 1

    status_resp = client.get("/api/browser/status")
    assert status_resp.status_code == 200
    sources = status_resp.json()["sources"]
    assert len(sources) == 1
    assert sources[0]["source_key"] == "github"
    assert sources[0]["is_authenticated"] is True


def test_browser_check_rejects_unknown_source(client: TestClient) -> None:
    resp = client.post("/api/browser/check", json={"sources": ["nonexistent"]})
    assert resp.status_code == 400


def test_research_sessions_crud(client: TestClient) -> None:
    create_resp = client.post(
        "/api/research/sessions",
        json={
            "title": "Evaluate Vector Databases",
            "problem_statement": "Compare pgvector vs Qdrant for 16GB RAM local/cloud hybrid.",
        },
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["title"] == "Evaluate Vector Databases"
    assert created["status"] == "created"

    list_resp = client.get("/api/research/sessions")
    assert list_resp.status_code == 200
    items = list_resp.json()
    assert len(items) == 1
    assert items[0]["id"] == created["id"]
