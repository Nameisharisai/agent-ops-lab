"""A bounded agent runner with durable state, explicit approvals and a tool allowlist."""
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.request import Request, urlopen

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).parent
POLICIES = {
    "search_knowledge": {"approval": False, "description": "Search fictional support policies"},
    "draft_reply": {"approval": False, "description": "Create a local draft without sending it"},
    "enqueue_ticket": {"approval": True, "description": "Insert a ticket into the local simulated queue"},
}
KNOWLEDGE = [
    "Billing disputes should include an invoice ID and a description of the issue.",
    "For security concerns, collect the affected account and escalate to the security team. Never request a password.",
    "For account access, direct users to the password reset process. Never request authentication codes.",
    "For outages, record affected services, symptoms, and the start time.",
]

class NewRun(BaseModel):
    task: str = Field(min_length=5, max_length=2000)
    planner: str = Field(default="rules", pattern=r"^(rules|llm)$")

class Decision(BaseModel):
    decision: str = Field(pattern=r"^(approve|reject)$")

class Step(BaseModel):
    tool: str
    input: str = Field(min_length=1, max_length=1500)

class Plan(BaseModel):
    steps: list[Step] = Field(min_length=1, max_length=6)

def validate_plan(raw):
    try:
        plan = Plan.model_validate(raw)
        if any(s.tool not in POLICIES for s in plan.steps):
            raise ValueError("Tool not allowlisted")
        return [s.model_dump() for s in plan.steps]
    except Exception as exc:
        raise HTTPException(422, "Planner returned an invalid or non-allowlisted plan") from exc

def make_plan(task, planner):
    if planner == "rules":
        return validate_plan({"steps": [
            {"tool": "search_knowledge", "input": task[:1500]},
            {"tool": "draft_reply", "input": task[:1500]},
            {"tool": "enqueue_ticket", "input": task[:1500]},
        ]})
    base, model = os.getenv("LLM_BASE_URL", "").rstrip("/"), os.getenv("LLM_MODEL", "")
    if not base or not model:
        raise HTTPException(503, "Configure LLM_BASE_URL and LLM_MODEL before using the LLM planner")
    body = {"model": model, "temperature": 0, "messages": [
        {"role": "system", "content": 'Plan support tasks. Return JSON only: {"steps":[{"tool":"search_knowledge","input":"task"}]}. Choose 1-6 steps from search_knowledge, draft_reply, enqueue_ticket only. All actions are simulated locally. Never ask for passwords or authentication codes.'},
        {"role": "user", "content": task}
    ]}
    headers = {"Content-Type": "application/json"}
    if key := os.getenv("LLM_API_KEY"):
        headers["Authorization"] = "Bearer " + key
    try:
        with urlopen(Request(base+"/chat/completions", json.dumps(body).encode(), headers), timeout=30) as response:
            raw = json.loads(json.loads(response.read())["choices"][0]["message"]["content"])
    except Exception as exc:
        raise HTTPException(502, "Planner call failed or returned invalid JSON") from exc
    return validate_plan(raw)

class Store:
    def __init__(self, path):
        self.path = str(path)
        with self.tx() as con:
            con.executescript("""
                CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, task TEXT NOT NULL, planner TEXT NOT NULL, state TEXT NOT NULL, cursor INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS steps (run_id TEXT NOT NULL, ordinal INTEGER NOT NULL, tool TEXT NOT NULL, input TEXT NOT NULL, state TEXT NOT NULL, output TEXT,
                    PRIMARY KEY(run_id, ordinal), FOREIGN KEY(run_id) REFERENCES runs(id));
                CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
                    at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY(run_id) REFERENCES runs(id));
                CREATE TABLE IF NOT EXISTS tickets (id TEXT PRIMARY KEY, run_id TEXT NOT NULL, step INTEGER NOT NULL, body TEXT NOT NULL, UNIQUE(run_id, step),
                    FOREIGN KEY(run_id) REFERENCES runs(id));
            """)

    @contextmanager
    def tx(self):
        con = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        con.row_factory = sqlite3.Row
        try:
            con.execute("PRAGMA foreign_keys = ON")
            con.execute("BEGIN IMMEDIATE")
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def event(self, con, run_id, kind, payload):
        con.execute("INSERT INTO events(run_id, kind, payload) VALUES(?,?,?)", (run_id, kind, json.dumps(payload)))

    def read(self, con, run_id):
        r = con.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if not r:
            raise HTTPException(404, "Unknown run")
        return dict(r)

    def snapshot(self, con, run_id):
        run = self.read(con, run_id)
        run["steps"] = [dict(s) | {"approval_required": POLICIES[s["tool"]]["approval"]} for s in con.execute("SELECT * FROM steps WHERE run_id=? ORDER BY ordinal", (run_id,))]
        run["events"] = [dict(e) | {"payload": json.loads(e["payload"])} for e in con.execute("SELECT * FROM events WHERE run_id=? ORDER BY id", (run_id,))]
        return run

    def create(self, task, planner, plan):
        run_id = uuid.uuid4().hex
        with self.tx() as con:
            con.execute("INSERT INTO runs VALUES (?,?,?,?,0)", (run_id, task, planner, "ready"))
            con.executemany("INSERT INTO steps VALUES (?,?,?,?,?,NULL)",
                            [(run_id, i, s["tool"], s["input"], "pending") for i, s in enumerate(plan)])
            self.event(con, run_id, "planned", {"steps": len(plan), "planner": planner})
            return self.snapshot(con, run_id)

    def execute(self, con, run_id, step):
        tool, body, ordinal = step["tool"], step["input"], step["ordinal"]
        if tool == "search_knowledge":
            words = set(body.lower().split())
            matches = sorted(KNOWLEDGE, key=lambda k: len(words & set(k.lower().split())), reverse=True)
            output = matches[0]
        elif tool == "draft_reply":
            output = "Thanks for reporting this. We have recorded the request for review: " + body
        elif tool == "enqueue_ticket":
            if step["state"] != "approved":
                raise HTTPException(409, "Approval required")
            ticket = f"{run_id}-{ordinal}"
            con.execute("INSERT OR IGNORE INTO tickets VALUES (?,?,?,?)", (ticket, run_id, ordinal, body))
            output = "Local ticket queued: " + ticket
        else:
            raise HTTPException(422, "Unknown tool")
        con.execute("UPDATE steps SET state='completed', output=? WHERE run_id=? AND ordinal=?", (output, run_id, ordinal))
        self.event(con, run_id, "step_completed", {"ordinal": ordinal, "tool": tool, "output": output})
        cursor = ordinal + 1
        remaining = con.execute("SELECT COUNT(*) FROM steps WHERE run_id=? AND ordinal>=?", (run_id, cursor)).fetchone()[0]
        state = "ready" if remaining else "completed"
        con.execute("UPDATE runs SET cursor=?, state=? WHERE id=?", (cursor, state, run_id))
        if state == "completed":
            self.event(con, run_id, "run_completed", {})

    def advance(self, run_id):
        with self.tx() as con:
            run = self.read(con, run_id)
            if run["state"] != "ready":
                return self.snapshot(con, run_id)
            step = con.execute("SELECT * FROM steps WHERE run_id=? AND ordinal=?", (run_id, run["cursor"])).fetchone()
            if POLICIES[step["tool"]]["approval"] and step["state"] != "approved":
                con.execute("UPDATE steps SET state='awaiting_approval' WHERE run_id=? AND ordinal=?", (run_id, step["ordinal"]))
                con.execute("UPDATE runs SET state='awaiting_approval' WHERE id=?", (run_id,))
                self.event(con, run_id, "approval_requested", {"ordinal": step["ordinal"], "tool": step["tool"], "input": step["input"]})
            else:
                self.execute(con, run_id, step)
            return self.snapshot(con, run_id)

    def decide(self, run_id, decision):
        with self.tx() as con:
            run = self.read(con, run_id)
            if run["state"] != "awaiting_approval":
                raise HTTPException(409, "No pending approval")
            if decision == "approve":
                con.execute("UPDATE steps SET state='approved' WHERE run_id=? AND ordinal=?", (run_id, run["cursor"]))
                state = "ready"
            else:
                con.execute("UPDATE steps SET state='rejected' WHERE run_id=? AND ordinal=?", (run_id, run["cursor"]))
                state = "rejected"
            con.execute("UPDATE runs SET state=? WHERE id=?", (state, run_id))
            self.event(con, run_id, decision, {"ordinal": run["cursor"]})
            return self.snapshot(con, run_id)

def create_app(db_path=None):
    app = FastAPI(title="AgentOps Lab", version="1.0.0")
    store = Store(db_path or os.getenv("AGENTOPS_DB", str(ROOT/"agentops.sqlite3")))

    @app.get("/api/health")
    def health():
        return {"ok": True, "llm_configured": bool(os.getenv("LLM_BASE_URL") and os.getenv("LLM_MODEL"))}

    @app.get("/api/tools")
    def tools():
        return POLICIES

    @app.post("/api/runs", status_code=201)
    def create(req: NewRun):
        return store.create(req.task, req.planner, make_plan(req.task, req.planner))

    @app.get("/api/runs")
    def runs():
        with store.tx() as con:
            return [dict(r) for r in con.execute("SELECT * FROM runs ORDER BY rowid DESC LIMIT 50")]

    @app.get("/api/runs/{run_id}")
    def snapshot(run_id: str):
        with store.tx() as con:
            return store.snapshot(con, run_id)

    @app.post("/api/runs/{run_id}/advance")
    def advance(run_id: str):
        return store.advance(run_id)

    @app.post("/api/runs/{run_id}/decision")
    def decide(run_id: str, req: Decision):
        return store.decide(run_id, req.decision)

    @app.get("/api/tickets")
    def tickets():
        with store.tx() as con:
            return [dict(r) for r in con.execute("SELECT * FROM tickets ORDER BY rowid DESC LIMIT 50")]

    app.mount("/", StaticFiles(directory=ROOT/"static", html=True), name="ui")
    return app

app = create_app()
