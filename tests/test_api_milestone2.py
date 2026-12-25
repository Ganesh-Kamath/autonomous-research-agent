"""Tests for Milestone 2 FastAPI endpoints (tasks, lifecycle, plan, findings, evidence, reports, handoffs)."""

from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient


def test_milestone2_session_lifecycle_reports_and_handoffs(client: TestClient) -> None:
    # 1. Create session
    create_resp = client.post(
        "/api/research/sessions",
        json={
            "title": "Hackathon Intelligence Engine",
            "problem_statement": "Evaluate competitor research agents and dataset opportunities.",
        },
    )
    assert create_resp.status_code == 201
    sid = create_resp.json()["id"]

    # 2. Add task
    task_resp = client.post(
        f"/api/research/sessions/{sid}/tasks",
        json={"title": "Investigate competitors", "task_type": "competitor", "priority": 2},
    )
    assert task_resp.status_code == 201

    # 3. Start / Pause / Resume / Cancel with mocked task manager
    with patch("backend.agent.manager.ResearchTaskManager.start_session", new=AsyncMock(return_value="started")):
        start_resp = client.post(f"/api/research/sessions/{sid}/start")
        assert start_resp.status_code == 202
        assert start_resp.json()["state"] == "started"

    pause_resp = client.post(f"/api/research/sessions/{sid}/pause")
    assert pause_resp.status_code == 200
    assert pause_resp.json()["status"] == "paused"

    with patch("backend.agent.manager.ResearchTaskManager.start_session", new=AsyncMock(return_value="resumed")):
        resume_resp = client.post(f"/api/research/sessions/{sid}/resume")
        assert resume_resp.status_code == 202
        assert resume_resp.json()["state"] == "resumed"

    cancel_resp = client.post(f"/api/research/sessions/{sid}/cancel")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "cancelled"

    # 4. Status, Plan, Findings, Evidence
    assert client.get(f"/api/research/sessions/{sid}/status").status_code == 200
    assert client.get(f"/api/research/sessions/{sid}/plan").status_code == 200
    assert client.get(f"/api/research/sessions/{sid}/findings").status_code == 200
    assert client.get(f"/api/research/sessions/{sid}/evidence").status_code == 200

    # 5. Generate & Export Report (Markdown, PDF, Artifacts)
    rep_resp = client.post(f"/api/research/sessions/{sid}/reports")
    assert rep_resp.status_code == 201
    rid = rep_resp.json()["id"]

    md_resp = client.get(f"/api/research/sessions/{sid}/reports/{rid}/export?format=markdown")
    assert md_resp.status_code == 200
    assert "Hackathon Intelligence Engine" in md_resp.text

    pdf_resp = client.get(f"/api/research/sessions/{sid}/reports/{rid}/export?format=pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.content.startswith(b"%PDF-")

    art_resp = client.get(f"/api/research/sessions/{sid}/reports/{rid}/export?format=artifacts")
    assert art_resp.status_code == 200
    assert "sources_and_evidence.json" in art_resp.json()

    # 6. Generate & List Handoffs
    ho_resp = client.post(f"/api/research/sessions/{sid}/handoffs", json={})
    assert ho_resp.status_code == 201
    assert ho_resp.json()["count"] == 4

    list_ho = client.get(f"/api/research/sessions/{sid}/handoffs")
    assert list_ho.status_code == 200
    assert list_ho.json()["count"] == 4
