"""
modules/agents/recommendation.py — the Recommendation agent.

Turns the case into a ranked set of courses of action and recommends one, with a strength
that reflects how complete and consistent the evidence is. The options and their scores are
transparent rules over what the other agents found (weights and thresholds in
config/recommendation.json); nothing here is a language-model judgement.

It recommends WHAT to do. WHO decides stays with the decision-allocation model, unchanged,
and a person chooses the course of action (an approval checkpoint).
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Tuple

from core.provenance import (
    AgentContribution,
    AgentStatus,
    Basis,
    CheckpointKind,
    Gap,
    SourceKind,
    Verification,
)

from .base import Agent, AgentSpec, RunContext
from .specialists import RATINGS, _yes_no

CONFIG = json.loads((Path(__file__).resolve().parent / "config" / "recommendation.json").read_text(encoding="utf-8"))
ALLOCATION_LABELS = {"AI_LED": "AI-led", "AI_SUPPORTED": "AI-supported", "HUMAN_LED": "Human-led"}


class RecommendationAgent(Agent):
    spec = AgentSpec(
        id="recommendation", name="Recommendation Agent",
        role="Ranks the courses of action open to the engineer (proceed, stage, plan into a shutdown, or hold) with "
             "transparent rules, recommends one and states how strong that recommendation is.",
        pattern="specialist", stage=5, basis=Basis.RULE,
        components=("modules.agents.recommendation (rule-based option ranking)",),
        sources=(SourceKind.COMPUTATIONAL_MODEL, SourceKind.KNOWLEDGE_GRAPH, SourceKind.ENGINEERING_RECORD),
        reads=("intake", "impact", "safety", "risk", "review", "memory", "cost", "allocation", "verifier"),
    )

    def run(self, ctx: RunContext) -> Tuple[AgentContribution, Any]:
        req, L = ctx.request, ctx.ledger
        c = self.spec.contribution()
        f = _facts(ctx)
        rules_ev = L.cite(SourceKind.COMPUTATIONAL_MODEL, "Model:recommendation-rules", "Recommendation rules",
                          "option rules, weights and thresholds in modules/agents/config/recommendation.json")
        asset_ev = L.cite(SourceKind.KNOWLEDGE_GRAPH, f"Asset:{req.asset_id}", req.asset_id)
        ev = [rules_ev, asset_ev]
        if f["rating"] is None:
            c.gaps.append(Gap("assumption", self.spec.id, "No risk rating was available; the options were scored as High risk."))
        if f["downtime"] is None:
            c.gaps.append(Gap("assumption", self.spec.id, "No downtime estimate was available; a middle value was used."))

        options = _options(f)
        for o in options:
            o["score"] = _score(o)
        ranked = sorted(options, key=lambda o: (o["score"], o["order"]))
        for i, o in enumerate(ranked, 1):
            o["rank"] = i
        best = ranked[0]
        margin = (ranked[1]["score"] - best["score"]) if len(ranked) > 1 else math.inf
        best["actions"] = best["actions"] + _memory_actions(f)
        strength, why = _strength(f, margin)
        changes = _what_would_change(best["id"], f)

        c.findings.append(L.finding(
            self.spec.id, f"Recommended course of action: {best['title']} ({strength} recommendation).", Basis.RULE, ev,
            verification=Verification.NOT_APPLICABLE, note=why))
        c.findings.append(L.finding(
            self.spec.id, "Options ranked (lower score is better): "
                          + "; ".join(f"{o['id']} {o['title']} {o['score']:g}" for o in ranked) + ".",
            Basis.RULE, ev, verification=Verification.NOT_APPLICABLE))
        L.checkpoint(CheckpointKind.APPROVAL, f"Choose the course of action (recommended: {best['title']}).",
                     "The agents rank the options with fixed rules; a person chooses.", "Engineer assessing the change",
                     self.spec.id)
        c.gaps.append(Gap("uncertainty", self.spec.id, "Option scores are transparent rules with set weights, not an "
                                                       "optimisation over measured plant data."))
        c.summary = f"{best['title']} ({strength}); {len(ranked)} options ranked."
        return c, {
            "recommended": best["id"], "title": best["title"], "strength": strength, "strength_reason": why,
            "options": [{k: v for k, v in o.items() if k != "order"} for o in ranked],
            "what_would_change": changes,
            "allocation": f["allocation_label"],
            "open_items": {"questions": f["questions"], "conflicts": f["conflicts"], "failed_agents": f["failed"]},
        }


# ── facts the rules use ─────────────────────────────────────────────────────────────────────────

def _facts(ctx: RunContext) -> Dict[str, Any]:
    risk, review = ctx.result("risk") or {}, ctx.result("review") or {}
    cost, impact = ctx.result("cost") or {}, ctx.result("impact") or {}
    safety, intake = ctx.result("safety") or {}, ctx.result("intake") or {}
    memory = (ctx.result("memory") or {}).get("summary") or {}
    alloc = ((ctx.result("allocation") or {}).get("result") or {}).get("allocation")
    rating = risk.get("overall_rating") if risk.get("overall_rating") in RATINGS else None
    downtime = cost.get("downtime_estimate")
    asset = ((impact.get("facts") or {}).get("asset") or {})
    statuses = {k: v.status for k, v in ctx.contributions.items()}
    return {
        "asset_id": ctx.request.asset_id,
        "rating": rating,
        "downtime": float(downtime) if isinstance(downtime, (int, float)) else None,
        "reach": ((impact.get("reach") or {}).get("asset_count")) or 0,
        "reached": [a.get("asset_id") for a in ((impact.get("reach") or {}).get("assets") or [])][:6],
        "touches_safety": bool(safety.get("touches_safety_function")),
        "is_safety_system": bool(safety.get("is_safety_system")),
        "safety_critical": bool(safety.get("safety_critical")) or (asset.get("criticality") or 0) >= 5,
        "shuts_down": [s.get("asset_id") for s in safety.get("shuts_down") or []],
        "hazop": _yes_no(review.get("hazop_required")) or _yes_no(risk.get("hazop_triggered")),
        "pssr": _yes_no(review.get("pssr_required")) or _yes_no(risk.get("pssr_required")),
        "mitigations": [str(m) for m in (risk.get("mitigations") or []) if m][:4],
        "questions": list(intake.get("questions") or []),
        "conflicts": int((ctx.result("verifier") or {}).get("conflicts") or 0),
        "failed": sorted(k for k, s in statuses.items() if s in (AgentStatus.FAILED, AgentStatus.SKIPPED)),
        "degraded": sorted(k for k, s in statuses.items() if s is AgentStatus.DEGRADED),
        "memory": memory,
        "allocation_label": ALLOCATION_LABELS.get(alloc),
    }


def _open_items(f: Dict[str, Any]) -> int:
    return len(f["questions"]) + f["conflicts"] + len(f["failed"])


def _options(f: Dict[str, Any]) -> List[Dict[str, Any]]:
    t = CONFIG["thresholds"]
    risk = CONFIG["risk_points"].get(f["rating"], CONFIG["unknown_risk_points"])
    if f["downtime"] is None:
        down = CONFIG["unknown_downtime_points"]
    else:
        down = min(CONFIG["max_downtime_points"], f["downtime"] / CONFIG["downtime_hours_per_point"])
    open_n = _open_items(f)
    safety_linked = f["touches_safety"] or f["safety_critical"]
    reviews = [x for x, need in (("HAZOP", f["hazop"]), ("PSSR", f["pssr"])) if need]

    proceed_actions = [f"Apply the mitigation: {m}" for m in f["mitigations"]]
    proceed_actions += [f"Hold the {r} before implementation." for r in reviews]
    options = [{
        "id": "A", "order": 0, "title": "Proceed as proposed, with mitigations",
        "offered_because": "Always offered.",
        "actions": proceed_actions or ["Implement as described once the approvals are in place."],
        "residual_risk": risk, "downtime_points": round(down, 2), "delay": 0, "open_items": open_n,
    }]
    if safety_linked or f["reach"] >= t["stage_reach_assets"]:
        steps = ["Split the change into steps that can each be reversed."]
        if f["touches_safety"]:
            steps.append("Test the trips and shutdown logic after each step.")
        if f["reached"]:
            steps.append("Confirm the reached equipment is unaffected after each step: " + ", ".join(f["reached"]) + ".")
        options.append({
            "id": "B", "order": 1, "title": "Stage the change, testing after each step",
            "offered_because": "It involves a safety function or safety-critical equipment." if safety_linked
            else f"It reaches {f['reach']} assets (threshold {t['stage_reach_assets']}).",
            "actions": steps, "residual_risk": max(1, risk - 1), "downtime_points": round(down, 2), "delay": 1,
            "open_items": open_n,
        })
    long_outage = f["downtime"] is not None and f["downtime"] >= t["shutdown_downtime_hours"]
    if long_outage or f["is_safety_system"]:
        actions = ["Schedule the work into the next planned shutdown, so the outage adds no lost production.",
                   "Prepare materials, permits and isolations before the shutdown starts."]
        if f["shuts_down"]:
            actions.append("Proof-test the shutdown of " + ", ".join(f["shuts_down"]) + " before restart.")
        options.append({
            "id": "C", "order": 2, "title": "Plan into the next planned shutdown",
            "offered_because": f"The downtime estimate is {f['downtime']:g} h (threshold {t['shutdown_downtime_hours']} h)."
            if long_outage else "The asset is itself a safety system.",
            "actions": actions, "residual_risk": max(1, risk - 1) if safety_linked else risk, "downtime_points": 0,
            "delay": 2, "open_items": open_n,
        })
    if open_n:
        actions = [f"Ask the originator: {q}" for q in f["questions"]]
        if f["conflicts"]:
            actions.append(f"Resolve the {f['conflicts']} conflict(s) the Verification agent found.")
        if f["failed"]:
            actions.append("Re-run the assessment once these agents can complete: " + ", ".join(f["failed"]) + ".")
        options.append({
            "id": "D", "order": 3, "title": "Hold until the open items are resolved",
            "offered_because": f"{open_n} open item(s) make every later step less reliable.",
            "actions": actions, "residual_risk": risk, "downtime_points": 0, "delay": 1, "open_items": 0,
        })
    return options


def _score(o: Dict[str, Any]) -> float:
    w = CONFIG["weights"]
    return round(w["risk"] * o["residual_risk"] + w["downtime"] * o["downtime_points"] + w["delay"] * o["delay"]
                 + w["open_items"] * o["open_items"], 2)


def _memory_actions(f: Dict[str, Any]) -> List[str]:
    m, out = f["memory"], []
    over = m.get("cost_overrun_pct")
    if over is not None and over >= CONFIG["thresholds"]["contingency_overrun_pct"]:
        out.append(f"Budget a contingency of about {math.ceil(over / 5) * 5}%: similar past changes ran {over:+.0f}% "
                   "over their cost estimate.")
    if m.get("rework"):
        out.append(f"Plan inspection hold points: {m['rework']} of {m.get('count')} similar past changes needed rework.")
    for d in (m.get("delays") or [])[:2]:
        out.append(f"Plan ahead for a known delay: {d['reason'].rstrip('.')} ({d['moc_id']}).")
    return out


def _strength(f: Dict[str, Any], margin: float) -> Tuple[str, str]:
    if f["conflicts"] or f["failed"]:
        return "weak", ("Weak: " + (f"{f['conflicts']} verification conflict(s)" if f["conflicts"] else "")
                        + ("; " if f["conflicts"] and f["failed"] else "")
                        + (f"agents that did not complete: {', '.join(f['failed'])}" if f["failed"] else "") + ".")
    reasons = []
    if f["degraded"]:
        reasons.append(f"agents ran degraded: {', '.join(f['degraded'])}")
    if f["questions"]:
        reasons.append(f"{len(f['questions'])} open question(s) on the request")
    if f["rating"] is None:
        reasons.append("no risk rating")
    if margin < CONFIG["strong_margin"]:
        reasons.append("the top two options score closely")
    if reasons:
        return "moderate", "Moderate: " + "; ".join(reasons) + "."
    return "strong", "Strong: every agent completed, no conflicts, the request is complete and one option clearly ranks first."


def _what_would_change(best: str, f: Dict[str, Any]) -> List[str]:
    t = CONFIG["thresholds"]
    out = {
        "A": [f"A higher risk rating, a link to a safety function, or a downtime estimate of {t['shutdown_downtime_hours']} h "
              "or more would favour staging or a planned shutdown."],
        "B": [f"If no safety function were touched and fewer than {t['stage_reach_assets']} assets were reached, proceeding "
              "as proposed would rank first."],
        "C": [f"If the downtime estimate were below {t['shutdown_downtime_hours']} h and the asset were not a safety system, "
              "the shutdown option would not be needed."],
        "D": ["Answer the open questions and resolve the conflicts; the options are then ranked again."],
    }[best]
    if f["rating"] is None:
        out.append("A risk rating from the Risk Assessment agent would firm up the ranking.")
    return out

