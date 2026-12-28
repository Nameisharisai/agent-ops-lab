from fastapi.testclient import TestClient
from app import create_app, validate_plan
from fastapi import HTTPException
import pytest

@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(tmp_path/"test.sqlite3"))

def new(client):
    return client.post("/api/runs",json={"task":"Customer disputes an invoice charge"}).json()

def advance(client, run):
    return client.post(f"/api/runs/{run['id']}/advance").json()

def waiting(client):
    run = new(client)
    for _ in range(3):
        run = advance(client, run)
    assert run["state"] == "awaiting_approval"
    return run

def test_explicit_approval_required(client):
    run = waiting(client)
    assert client.get("/api/tickets").json() == []
    assert advance(client, run)["state"] == "awaiting_approval"
    r = client.post(f"/api/runs/{run['id']}/decision",json={"decision":"approve"}).json()
    assert r["state"] == "ready"
    assert client.get("/api/tickets").json() == []
    final = advance(client, run)
    assert final["state"] == "completed"
    assert len(client.get("/api/tickets").json()) == 1
    assert advance(client, final)["state"] == "completed"
    assert len(client.get("/api/tickets").json()) == 1

def test_reject_never_queues(client):
    run = waiting(client)
    final = client.post(f"/api/runs/{run['id']}/decision",json={"decision":"reject"}).json()
    assert final["state"] == "rejected"
    assert advance(client, final)["state"] == "rejected"
    assert client.get("/api/tickets").json() == []

def test_invalid_decision(client):
    run = new(client)
    assert client.post(f"/api/runs/{run['id']}/decision",json={"decision":"approve"}).status_code == 409

def test_persistent_runs(tmp_path):
    path = tmp_path/"state.sqlite3"
    one = TestClient(create_app(path))
    run = new(one)
    advance(one, run)
    two = TestClient(create_app(path))
    data = two.get(f"/api/runs/{run['id']}").json()
    assert data["cursor"] == 1
    assert [e["kind"] for e in data["events"]] == ["planned","step_completed"]

def test_block_disallowed_tool():
    with pytest.raises(HTTPException):
        validate_plan({"steps":[{"tool":"send_email","input":"hello"}]})

def test_unknown_run(client):
    assert client.get("/api/runs/missing").status_code == 404

def test_unconfigured_llm(client, monkeypatch):
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    assert client.post("/api/runs",json={"task":"Review billing dispute","planner":"llm"}).status_code == 503

def test_dashboard_and_assets(client):
    assert "AgentOps" in client.get("/").text
    assert client.get("/app.js").status_code == 200
    assert client.get("/style.css").status_code == 200

def test_llm_planner_validates_response(client, monkeypatch):
    import app as module
    import json
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self):
            return json.dumps({"choices":[{"message":{"content":json.dumps({"steps":[{"tool":"enqueue_ticket","input":"review invoice"}]})}}]}).encode()
    monkeypatch.setenv("LLM_BASE_URL", "http://example.invalid/v1")
    monkeypatch.setenv("LLM_MODEL", "test")
    monkeypatch.setattr(module, "urlopen", lambda *a, **kw: Response())
    run=client.post("/api/runs",json={"task":"Review billing dispute","planner":"llm"}).json()
    assert run["steps"][0]["tool"] == "enqueue_ticket"
    assert advance(client, run)["state"] == "awaiting_approval"
