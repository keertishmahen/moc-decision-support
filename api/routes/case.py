"""
api/routes/case.py — multi-agent change assessment ("Change Case").

POST /api/case/assess runs the agent line-up on one proposed change and returns a case
record that answers: what happens, who should decide, and why the recommendation can be
trusted (provenance). POST /api/case/converse is the Case Copilot: one conversational turn
about an assessed case. Read-only: nothing is written to the knowledge graph or stored on
the server (case memory and the conversation stay in the engineer's browser).
"""
from __future__ import annotations

import json
import queue
import threading
from typing import Iterator, List, Literal, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StringConstraints
from typing_extensions import Annotated

from api.errors import json_safe, to_http_error
from modules.agents import ChangeRequest, Supervisor, Toolbox, registry
from modules.agents.copilot import reply as copilot_reply

router = APIRouter(prefix="/api/case", tags=["change-case"])

_supervisor: Optional[Supervisor] = None
_lock = threading.Lock()


def _tools() -> Toolbox:
    """The agents use the application's shared component instances (imported lazily: no extra clients)."""
    def main():
        import api.main as m
        return m

    def neo4j():
        from core.neo4j_client import Neo4jClient
        return Neo4jClient()

    def propagator():
        from core.downtime_propagator import DowntimePropagator
        return DowntimePropagator(neo4j())

    def allocation():
        from api.routes.allocation import get_service
        return get_service()

    return Toolbox(
        rag=lambda: main().get_risk_engine().pipeline,
        risk_engine=lambda: main().get_risk_engine(),
        smart_forms=lambda: main().get_smart_forms(),
        cost_predictor=lambda: main().get_cost_predictor(),
        allocation=allocation,
        neo4j=neo4j,
        propagator=propagator,
    )


def get_supervisor() -> Supervisor:
    global _supervisor
    if _supervisor is None:
        with _lock:
            if _supervisor is None:
                from core.allocation import default_model
                from core.config import OPENAI_MODEL
                _supervisor = Supervisor(_tools(), model_info={
                    "language_model": OPENAI_MODEL,
                    "allocation_model_version": default_model().version,
                })
    return _supervisor


def set_supervisor(supervisor: Optional[Supervisor]) -> None:
    """Test hook."""
    global _supervisor
    _supervisor = supervisor


def _text(n: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, max_length=n)]


class CaseMemory(BaseModel):
    """Case memory kept in the engineer's browser and sent with each run."""
    prior_runs: int = Field(0, ge=0, le=1000)
    last_run_at: Optional[_text(40)] = None
    settled: List[_text(300)] = Field(default_factory=list, max_length=30)


class CaseRequest(BaseModel):
    change_type: str = Field(..., min_length=2, max_length=120)
    asset_id: str = Field(..., min_length=2, max_length=40)
    description: str = Field(..., min_length=5, max_length=4000)
    moc_id: Optional[str] = Field(None, max_length=20)
    clarifications: List[_text(500)] = Field(default_factory=list, max_length=10)
    memory: Optional[CaseMemory] = None


class CaseFinding(BaseModel):
    id: _text(12)
    agent: _text(40) = ""
    statement: _text(600) = ""
    verification: _text(20) = ""


class CaseCheckpoint(BaseModel):
    id: _text(8)
    what: _text(600) = ""
    role: _text(80) = ""


class CaseGap(BaseModel):
    agent: _text(40) = ""
    kind: _text(20) = ""
    text: _text(400) = ""


class CaseJob(BaseModel):
    id: _text(8)
    title: _text(120) = ""
    owner_role: _text(80) = ""
    draft: _text(4000) = ""


class CaseRecommendation(BaseModel):
    title: _text(200) = ""
    strength: _text(20) = ""
    strength_reason: _text(400) = ""
    options: List[_text(200)] = Field(default_factory=list, max_length=6)


class CaseContext(BaseModel):
    """The part of an assessed case the copilot may talk about (sent by the client; nothing is stored)."""
    allocation: Optional[_text(40)] = None
    recommendation: Optional[CaseRecommendation] = None
    findings: List[CaseFinding] = Field(default_factory=list, max_length=250)
    checkpoints: List[CaseCheckpoint] = Field(default_factory=list, max_length=60)
    gaps: List[CaseGap] = Field(default_factory=list, max_length=120)
    jobs: List[CaseJob] = Field(default_factory=list, max_length=20)


class Turn(BaseModel):
    role: Literal["engineer", "copilot"]
    text: _text(1500)


class ConverseRequest(BaseModel):
    request: CaseRequest
    context: CaseContext
    message: str = Field(..., min_length=1, max_length=1000)
    history: List[Turn] = Field(default_factory=list, max_length=12)


@router.get("/agents")
def case_agents():
    """The agent line-up, the multi-agent patterns used, and the provenance source kinds."""
    return registry()


def _change(req: CaseRequest) -> ChangeRequest:
    mem = req.memory or CaseMemory()
    return ChangeRequest(change_type=req.change_type.strip(), asset_id=req.asset_id.strip(),
                         description=req.description.strip(), moc_id=(req.moc_id or "").strip() or None,
                         clarifications=tuple(c for c in req.clarifications if c),
                         prior_runs=mem.prior_runs, last_run_at=mem.last_run_at,
                         settled=tuple(x for x in mem.settled if x))


@router.post("/assess")
def case_assess(req: CaseRequest):
    """Run every agent on one proposed change and return the case record with its provenance."""
    try:
        return json_safe(get_supervisor().assess(_change(req)))
    except HTTPException:
        raise
    except Exception as e:                                       # noqa: BLE001 — mapped to a clean status
        raise to_http_error(e) from e


_DONE = object()


@router.post("/assess/stream")
def case_assess_stream(req: CaseRequest):
    """As /assess, streamed as NDJSON: one line per agent progress event, then the case record."""
    change = _change(req)
    supervisor = get_supervisor()
    events: "queue.Queue[object]" = queue.Queue()

    def work() -> None:
        try:
            events.put({"type": "case", "case": json_safe(supervisor.assess(change, on_event=events.put))})
        except Exception as e:                                   # noqa: BLE001 — reported as a clean error line
            err = to_http_error(e)
            events.put({"type": "error", "status": err.status_code, "detail": err.detail})
        finally:
            events.put(_DONE)

    def lines() -> Iterator[str]:
        threading.Thread(target=work, name="case-stream", daemon=True).start()
        while True:
            item = events.get()
            if item is _DONE:
                return
            yield json.dumps(json_safe(item), separators=(",", ":")) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/converse")
def case_converse(req: ConverseRequest):
    """Case Copilot: one conversational turn about an assessed case. The reply is one action
    (answer, clarify, draft or resolve) with the ids it cites; a clarification is only applied,
    and the agents only re-run, when the engineer chooses to. Stateless and read-only."""
    try:
        context = req.context.model_dump()
        context["request"] = {"change_type": req.request.change_type, "asset_id": req.request.asset_id,
                              "description": req.request.description, "clarifications": req.request.clarifications}
        return json_safe(copilot_reply(context, req.message.strip(), [t.model_dump() for t in req.history]))
    except HTTPException:
        raise
    except Exception as e:                                       # noqa: BLE001 — mapped to a clean status
        raise to_http_error(e) from e
