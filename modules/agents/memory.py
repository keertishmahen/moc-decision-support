"""
modules/agents/memory.py — the Memory agent.

Two kinds of memory, both read, never written:
  * plant memory: what past changes on the same asset, of the same type, or found similar by
    the Knowledge Retrieval agent actually cost and took, where their work was delayed, and
    whether they needed rework or led to an incident (knowledge graph);
  * case memory: earlier runs of this case and the items the engineer already settled, sent
    by the engineer's browser with the request (nothing is stored on the server).

Every figure is read or computed from stored records; nothing is predicted here.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from core.provenance import AgentContribution, AgentStatus, Basis, Gap, SourceKind, Verification

from .base import Agent, AgentSpec, RunContext

MAX_PAST = 5


class MemoryAgent(Agent):
    spec = AgentSpec(
        id="memory", name="Memory Agent",
        role="Recalls what past changes like this one cost, where they were delayed and what they taught, "
             "and what the engineer already settled in earlier runs of this case.",
        pattern="specialist", stage=2, basis=Basis.RETRIEVAL,
        components=("modules.decision_allocation.graph_store.get_change_memory",),
        sources=(SourceKind.ENGINEERING_RECORD, SourceKind.KNOWLEDGE_GRAPH, SourceKind.USER_INPUT),
        reads=("retrieval",),
    )

    def run(self, ctx: RunContext) -> Tuple[AgentContribution, Any]:
        from modules.decision_allocation import graph_store

        req, L = ctx.request, ctx.ledger
        c = self.spec.contribution()
        similar = [h.get("moc_id") for h in ((ctx.result("retrieval") or {}).get("vector_hits") or [])[:3] if h.get("moc_id")]
        if not ctx.succeeded("retrieval"):
            c.gaps.append(Gap("assumption", self.spec.id, "Similar changes from the Knowledge Retrieval agent were not "
                                                          "available; only the same asset and change type were recalled."))
        try:
            rows = graph_store.get_change_memory(ctx.tools.get("neo4j"), req.asset_id, req.change_type, similar)
        except Exception:                                            # noqa: BLE001 — memory degrades, never fails the case
            rows = None
        case = self._case_memory(ctx, c)
        if rows is None:
            c.status = AgentStatus.DEGRADED
            c.gaps.append(Gap("missing", self.spec.id, "The knowledge graph was unavailable: no plant memory recalled."))
            c.summary = "Plant memory unavailable."
            return c, {"past": [], "summary": None, "case": case}

        past = [self._entry(r, req.asset_id, req.change_type, similar) for r in rows if r.get("moc_id") != req.moc_id]
        past.sort(key=lambda p: (-p["relevance"], p["moc_id"]))
        past = past[:MAX_PAST]
        if not past:
            c.gaps.append(Gap("missing", self.spec.id, f"No past change on {req.asset_id}, of type {req.change_type}, "
                                                       "or found similar was recorded."))
            c.summary = "No relevant past changes."
            return c, {"past": [], "summary": None, "case": case}

        ev = {p["moc_id"]: L.cite(SourceKind.ENGINEERING_RECORD, f"MoC:{p['moc_id']}", p["moc_id"], p.get("title") or "")
              for p in past}
        all_ev = list(ev.values())
        c.findings.append(L.finding(
            self.spec.id, f"{len(past)} past change(s) are relevant: "
                          + ", ".join(f"{p['moc_id']} ({', '.join(p['why'])})" for p in past) + ".",
            Basis.DETERMINISTIC, all_ev, verification=Verification.VERIFIED, note="Read from the change records."))

        summary = _summarise(past)
        if summary["cost_overrun_pct"] is not None:
            c.findings.append(L.finding(
                self.spec.id, f"Against their estimates, these changes ran {summary['cost_overrun_pct']:+.0f}% on cost and "
                              f"{_fmt(summary['manhours_overrun_pct'])} on man-hours on average"
                              + _range(summary["cost_overrun_range"]) + ".",
                Basis.DETERMINISTIC, all_ev, verification=Verification.VERIFIED,
                note="Computed from the estimated and actual cost and man-hours on record."))
        if summary["rework"] or summary["incidents"]:
            inc_ev = [L.cite(SourceKind.ENGINEERING_RECORD, f"Incident:{i['incident_id']}", i["incident_id"],
                             str(i.get("description") or "")[:140]) for p in past for i in p["incidents"]]
            text = f"{summary['rework']} of {len(past)} needed rework"
            if summary["incidents"]:
                text += "; incidents: " + "; ".join(f"{i['incident_id']} ({i.get('description')})"
                                                    for p in past for i in p["incidents"])
            c.findings.append(L.finding(self.spec.id, text[0].upper() + text[1:] + ".", Basis.DETERMINISTIC,
                                        [*all_ev, *inc_ev], verification=Verification.VERIFIED))
        if summary["delays"]:
            wo_ev = [L.cite(SourceKind.KNOWLEDGE_GRAPH, f"WorkOrder:{d['wo_id']}", d["wo_id"], d["reason"])
                     for d in summary["delays"]]
            c.findings.append(L.finding(
                self.spec.id, "Work was delayed before by: "
                              + "; ".join(f"{d['reason'].rstrip('.')} ({d['moc_id']}, +{d['hours']:g} h)" for d in summary["delays"]) + ".",
                Basis.DETERMINISTIC, wo_ev, verification=Verification.VERIFIED))
        lessons = [(p["moc_id"], t) for p in past for t in p["lessons"]]
        if lessons:
            ll_ev = [L.cite(SourceKind.ENGINEERING_RECORD, f"Lesson:{m}", f"Lesson from {m}", t[:140]) for m, t in lessons]
            c.findings.append(L.finding(self.spec.id, "Lessons on record: " + "; ".join(f"{t.rstrip('.')} ({m})" for m, t in lessons)
                                        + ".", Basis.RETRIEVAL, ll_ev, verification=Verification.NOT_APPLICABLE))
        c.gaps.append(Gap("uncertainty", self.spec.id, "Past effort comes from a small set of historical changes; it shows "
                                                       "direction, not a forecast for this change."))
        c.summary = (f"{len(past)} past changes recalled; cost {_fmt(summary['cost_overrun_pct'])} vs estimate; "
                     f"{summary['rework']} needed rework.")
        return c, {"past": past, "summary": summary, "case": case}

    # ── helpers ─────────────────────────────────────────────────────────────────────────────────
    def _case_memory(self, ctx: RunContext, c: AgentContribution) -> Dict[str, Any]:
        req, L = ctx.request, ctx.ledger
        case = {"prior_runs": req.prior_runs, "last_run_at": req.last_run_at, "settled": list(req.settled),
                "clarifications": list(req.clarifications)}
        if req.prior_runs:
            ev = L.cite(SourceKind.USER_INPUT, "Input:memory", "Case memory from the engineer's browser",
                        f"{req.prior_runs} earlier run(s); {len(req.settled)} item(s) settled")
            text = f"This case was assessed {req.prior_runs} time(s) before"
            text += f" (last on {req.last_run_at})" if req.last_run_at else ""
            if req.settled:
                text += f"; the engineer already settled {len(req.settled)} item(s): " + "; ".join(req.settled[:5])
            c.findings.append(L.finding(self.spec.id, text + ".", Basis.RULE, [ev], verification=Verification.NOT_APPLICABLE,
                                        note="Kept in the engineer's browser; nothing is stored on the server."))
        return case

    @staticmethod
    def _entry(r: Dict[str, Any], asset_id: str, change_type: str, similar: List[str]) -> Dict[str, Any]:
        why, relevance = [], 0
        if asset_id in (r.get("assets") or []):
            why.append("same asset")
            relevance += 3
        if r.get("moc_id") in similar:
            why.append("similar description")
            relevance += 2
        if r.get("change_type") == change_type:
            why.append("same change type")
            relevance += 1
        delays = []
        for w in r.get("work_orders") or []:
            reason = str(w.get("delay_reason") or "").strip()
            planned, actual = _num(w.get("planned")), _num(w.get("actual"))
            if reason and reason.lower() != "no delay" and planned is not None and actual is not None and actual > planned:
                delays.append({"wo_id": w["wo_id"], "reason": reason, "hours": round(actual - planned, 1)})
        return {
            "moc_id": r.get("moc_id"), "title": r.get("title"), "change_type": r.get("change_type"),
            "assets": r.get("assets") or [], "why": why, "relevance": relevance,
            "cost_overrun_pct": _pct(r.get("estimated_cost"), r.get("actual_cost")),
            "manhours_overrun_pct": _pct(r.get("estimated_manhours"), r.get("actual_manhours")),
            "rework": bool(r.get("rework_required")), "incidents": r.get("incidents") or [],
            "delays": delays, "lessons": r.get("lessons") or [], "results": r.get("results") or [],
        }


def _summarise(past: List[Dict[str, Any]]) -> Dict[str, Any]:
    cost = [p["cost_overrun_pct"] for p in past if p["cost_overrun_pct"] is not None]
    hours = [p["manhours_overrun_pct"] for p in past if p["manhours_overrun_pct"] is not None]
    delays = sorted(({**d, "moc_id": p["moc_id"]} for p in past for d in p["delays"]), key=lambda d: -d["hours"])[:4]
    return {
        "count": len(past),
        "cost_overrun_pct": round(sum(cost) / len(cost), 1) if cost else None,
        "cost_overrun_range": [round(min(cost), 1), round(max(cost), 1)] if cost else None,
        "manhours_overrun_pct": round(sum(hours) / len(hours), 1) if hours else None,
        "rework": sum(1 for p in past if p["rework"]),
        "incidents": sum(len(p["incidents"]) for p in past),
        "delays": delays,
    }


def _num(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _pct(estimate: Any, actual: Any) -> Optional[float]:
    e, a = _num(estimate), _num(actual)
    return round((a - e) / e * 100, 1) if e and a is not None else None


def _range(r: Optional[List[float]]) -> str:
    if not r or round(r[0]) == round(r[1]):
        return ""
    return f" (cost from {r[0]:+.0f}% to {r[1]:+.0f}%)"


def _fmt(pct: Optional[float]) -> str:
    return "n/a" if pct is None else f"{pct:+.0f}%"
