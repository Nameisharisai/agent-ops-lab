# AgentOps Lab

A human-in-the-loop agent execution workbench. Turn a support request into a bounded tool plan, inspect every step, approve state-changing actions and replay a durable audit trail. All external effects are simulated locally, and the rules planner runs with no API key.

## What it demonstrates

- Bounded structured planning with a deterministic fallback and optional OpenAI-compatible LLM planner.
- Strict tool allowlist and runtime input validation, independent of the model.
- Human approval gates before writing to a simulated support-ticket queue.
- SQLite persistence for runs, steps, tickets and audit events.
- Transactional state changes and a unique run/step ticket key that prevents duplicate local ticket creation.
- Responsive execution dashboard, typed APIs and safety-oriented tests.

## Run locally

Requires Python 3.12.

~~~sh
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app:app --reload
~~~

Open http://127.0.0.1:8000. Use http://127.0.0.1:8000/docs for interactive API documentation. A local SQLite file is created automatically. Set AGENTOPS_DB to choose a different database file.

## Walk through a run

1. Enter a fictional customer support request; select Rules and create a plan.
2. Execute the knowledge lookup and reply draft one step at a time.
3. The ticket creation step pauses for human approval; examine its exact input.
4. Reject it to stop the workflow, or approve and then execute the step.
5. Inspect the local ticket queue and audit timeline. Refresh the page and resume a previous run.

### Optional LLM planner

Set LLM_BASE_URL (the OpenAI-compatible API base URL, including version path), LLM_MODEL and, if required, LLM_API_KEY in the server environment. Select Configured LLM. The model can suggest only the three allowlisted tool names, and cannot bypass runtime approval checks. Task data is sent to the configured provider when using this mode; use fictional test input.

## State machine

~~~mermaid
stateDiagram-v2
    [*] --> ready: plan persisted
    ready --> ready: read-only step complete
    ready --> awaiting_approval: gated action
    awaiting_approval --> ready: approve
    awaiting_approval --> rejected: reject
    ready --> completed: final step complete
    rejected --> [*]
    completed --> [*]
~~~

## APIs

| Method | Route | Purpose |
|---|---|---|
| POST | /api/runs | Create a typed, validated plan |
| GET | /api/runs | Recent runs |
| GET | /api/runs/{id} | Run, step and event snapshot |
| POST | /api/runs/{id}/advance | Execute the next permitted step |
| POST | /api/runs/{id}/decision | Approve or reject a pending step |
| GET | /api/tickets | Local simulated tickets |
| GET | /api/tools | Runtime policy |

## Validation

~~~sh
pip install -r requirements-dev.txt
python -m pytest -q
node --check static/app.js
~~~

Nine tests verify approval, rejection, duplicate prevention, invalid transitions, persistence, allowlist enforcement, unknown runs, missing model configuration, mocked LLM planning, and static asset serving. GitHub Actions runs tests on pushes and pull requests.

Docker: docker build -t agent-ops-lab . then docker run --rm -p 8000:8000 agent-ops-lab. Use a mounted database path for persistence between containers.

## Design boundaries

This is deliberately a local, single-user simulation, not a production agent orchestration service. There is no authentication, role-based authorization, tool credential storage, external ticketing integration, distributed execution or tamper-evident logging. The rules planner follows a fixed sequence; tool results aren't fed back into a model. The advance endpoint processes one step per call; duplicate requests may progress different pending steps, but cannot create a duplicate ticket for the same step. Production upgrades include authenticated approvals, request idempotency keys, a transactional outbox, timeouts/retries, sandboxed tools, trace export and separate worker processes.


