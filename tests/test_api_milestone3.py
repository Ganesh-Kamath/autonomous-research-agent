"""Tests for Milestone 3 frontend serving, global list endpoints, safe settings, and JSON/CSV exports."""

from fastapi.testclient import TestClient


def test_frontend_and_static_assets_served(client: TestClient) -> None:
    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert "Autonomous Research" in root_resp.text

    css_resp = client.get("/static/css/design-system.css")
    assert css_resp.status_code == 200
    assert "--bg-canvas" in css_resp.text

    js_resp = client.get("/static/js/app.js")
    assert js_resp.status_code == 200
    assert "renderOverview" in js_resp.text


def test_safe_settings_never_exposes_secrets(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("SARVAM_API_KEY", "super_secret_value_12345")
    monkeypatch.setenv("SARVAM_MODEL", "demo-model")
    from backend.config import get_settings
    get_settings.cache_clear()

    resp = client.get("/api/settings")
    assert resp.status_code == 200
    data = resp.json()
    assert "sarvam" in data
    assert "api_key" not in data["sarvam"]
    assert "super_secret_value_12345" not in str(data)
    assert data["browser"]["max_concurrent_tabs"] == 3
    assert data["research_limits"]["max_iterations"] == 8


def test_session_detail_global_reports_handoffs_and_exports(client: TestClient) -> None:
    create_resp = client.post(
        "/api/research/sessions",
        json={
            "title": "Milestone 3 Integration Check",
            "problem_statement": "Verify full-stack integration for reports and handoffs.",
        },
    )
    assert create_resp.status_code == 201
    sid = create_resp.json()["id"]

    detail_resp = client.get(f"/api/research/sessions/{sid}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["title"] == "Milestone 3 Integration Check"

    rep_resp = client.post(f"/api/research/sessions/{sid}/reports")
    assert rep_resp.status_code == 201
    rid = rep_resp.json()["id"]

    reports_list = client.get("/api/reports")
    assert reports_list.status_code == 200
    assert reports_list.json()["count"] == 1

    json_exp = client.get(f"/api/research/sessions/{sid}/reports/{rid}/export?format=json")
    assert json_exp.status_code == 200
    assert "attachment" in json_exp.headers.get("content-disposition", "")
    assert json_exp.json()["id"] == rid

    csv_exp = client.get(f"/api/research/sessions/{sid}/reports/{rid}/export?format=csv")
    assert csv_exp.status_code == 200
    assert "Platform,Title,URL" in csv_exp.text

    ho_resp = client.post(f"/api/research/sessions/{sid}/handoffs", json={})
    assert ho_resp.status_code == 201

    handoffs_list = client.get("/api/handoffs")
    assert handoffs_list.status_code == 200
    assert handoffs_list.json()["count"] == 4
