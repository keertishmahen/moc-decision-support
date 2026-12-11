"""
modules/agents/work_package.py — the Work Package agent.

Does the paperwork the engineer would otherwise write by hand: it turns the other agents'
findings into a set of jobs (complete the request, HAZOP request, PSSR checklist, functional
safety check, approval routing, document updates, temporary-change removal, lessons to apply),
each with an owner role and a draft. The drafts are fixed templates filled with case facts,
so they are reproducible. They are proposals: nothing is sent anywhere.
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

from core.provenance import AgentContribution, Basis, CheckpointKind, Gap, SourceKind, Verification

from .base import Agent, AgentSpec, RunContext
from .specialists import _yes_no


class WorkPackageAgent(Agent):
    spec = AgentSpec(
        id="work_package", name="Work Package Agent",
        role="Drafts the jobs the change needs (request completion, HAZOP, PSSR, functional safety, approvals, "
             "documents, temporary-change removal, lessons) for the right owners; sends nothing.",
        pattern="specialist", stage=5, basis=Basis.RULE,
        components=("modules.agents.work_package (job templates filled with case facts)",),
        sources=(SourceKind.USER_INPUT, SourceKind.KNOWLEDGE_GRAPH, SourceKind.DOCUMENT, SourceKind.ENGINEERING_RECORD),
        reads=("intake", "impact", "safety", "risk", "review", "memory", "cost"),
    )

    def run(self, ctx: RunContext) -> Tuple[AgentContribution, Any]:
        req, L = ctx.request, ctx.ledger
        c = self.spec.contribution()
        intake, impact = ctx.result("intake") or {}, ctx.result("impact") or {}
        safety, risk = ctx.result("safety") or {}, ctx.result("risk") or {}
        review, memory = ctx.result("review") or {}, ctx.result("memory") or {}
        asset = ((impact.get("facts") or {}).get("asset") or {})
        reached = [a.get("asset_id") for a in ((impact.get("reach") or {}).get("assets") or [])]
        input_ev = L.cite(SourceKind.USER_INPUT, "Input:change", f"{req.change_type} change to {req.asset_id}")
        asset_ev = L.cite(SourceKind.KNOWLEDGE_GRAPH, f"Asset:{req.asset_id}", req.asset_id)
        head = f"Change: {req.change_type} change to {req.asset_id}"
        if asset.get("equipment_type"):
            head += f" ({asset.get('equipment_type')})"
        head += f"\nDescription: {req.description.strip()[:300]}"
        jobs: List[Dict[str, Any]] = []

        def job(key: str, title: str, owner: str, when: str, why: str, lines: List[str], evidence: List[str],
                agents: List[str]) -> None:
            jobs.append({"id": f"J{len(jobs) + 1:02d}", "key": key, "title": title, "owner_role": owner, "when": when,
                         "why": why, "draft": head + "\n\n" + "\n".join(lines), "evidence": evidence, "from_agents": agents})

        # 1. Complete the request
        questions = list(intake.get("questions") or [])
        if questions:
            job("complete_request", "Complete the change request", "Change originator", "before review",
                "The Intake & Completeness agent found gaps in the request.",
                ["Please answer before the change is reviewed:", *[f"- {q}" for q in questions]], [input_ev], ["intake"])

        # 2. HAZOP request
        hazop = _yes_no(review.get("hazop_required")) or _yes_no(risk.get("hazop_triggered"))
        risks = [f"- [{r.get('severity')}] {r.get('description')}" for r in (risk.get("risks") or [])[:5] if r.get("description")]
        if hazop:
            llm_ev = L.cite(SourceKind.LLM_INTERPRETATION, "LLM:review-requirements", "Review suggestions by the language model")
            job("hazop", "HAZOP request", "Process Safety Manager", "before implementation",
                "The Review Requirements or Risk Assessment agent says a HAZOP is required.",
                ["Request: a HAZOP study of this change.",
                 f"Scope: {req.asset_id} and the {len(reached)} downstream asset(s) it reaches"
                 + (f": {', '.join(reached[:8])}." if reached else "."),
                 f"Overall risk (Risk Assessment agent): {risk.get('overall_rating') or 'not rated'}.",
                 *(["Risks to study:", *risks] if risks else []),
                 *([f"P&IDs: {', '.join(review.get('pid_tags') or [])}"] if review.get("pid_tags") else []),
                 "Hold implementation until the HAZOP actions are closed."], [input_ev, asset_ev, llm_ev], ["review", "risk", "impact"])

        # 3. PSSR checklist
        pssr = _yes_no(review.get("pssr_required")) or _yes_no(risk.get("pssr_required"))
        if pssr:
            docs = review.get("documents") or []
            job("pssr", "Pre-start-up safety review checklist", "Operations Superintendent", "before start-up",
                "A pre-start-up safety review is required for this change.",
                ["Confirm before start-up:",
                 f"- Equipment on {req.asset_id} is installed and tested as designed.",
                 "- Operating, maintenance and emergency procedures are updated"
                 + (f" ({', '.join(docs)})." if docs else "."),
                 "- Operators and maintainers affected by the change are trained.",
                 "- HAZOP actions are closed (if a HAZOP was held).",
                 f"- Trips and alarms on {req.asset_id} are tested and in service."], [input_ev, asset_ev], ["review", "risk"])

        # 4. Functional safety check
        if safety.get("touches_safety_function"):
            by = [s.get("asset_id") for s in safety.get("shut_down_by") or []]
            trips = [s.get("asset_id") for s in safety.get("shuts_down") or []]
            ev = [L.cite(SourceKind.ONTOLOGY, "Relationship:SHUTS_DOWN", "SHUTS_DOWN"), asset_ev]
            job("functional_safety", "Functional safety check (IEC 61511)", "Functional Safety Engineer", "before implementation",
                "The Safety-Critical & SIS agent found an emergency-shutdown link.",
                [*([f"{req.asset_id} is tripped by: {', '.join(by)}."] if by else []),
                 *([f"{req.asset_id} shuts down: {', '.join(trips)}."] if trips else []),
                 "- Confirm the safety instrumented function and its SIL are unaffected, from the safety requirements "
                 "specification on site.",
                 "- If they are affected, plan a functional safety assessment before implementation.",
                 "- Proof-test the affected trips after the change and record the results."], ev, ["safety"])

        # 5. Approval routing
        approvers = [str(a) for a in review.get("approvers") or [] if a]
        job("approvals", "Approval routing", "MoC Coordinator", "before implementation",
            "Every change needs named approvers.",
            (["Route for approval, in this order:", *[f"{i}. {a}" for i, a in enumerate(approvers, 1)]] if approvers
             else ["No approvers were suggested; assign them under the site MoC procedure."])
            + ["Final approval waits until the human checkpoints in the case record are closed."],
            [input_ev], ["review"])

        # 6. Documents and P&IDs
        docs, tags = review.get("documents") or [], review.get("pid_tags") or []
        if docs or tags:
            ev = [L.cite(SourceKind.DOCUMENT, f"PIDDocument:{t}", t) for t in tags]
            job("documents", "Document and P&ID updates", "Document Controller", "before start-up",
                "The Review Requirements agent lists documents and drawings affected by the change.",
                ["Update and re-issue:", *[f"- {d}" for d in docs], *[f"- P&ID {t}" for t in tags]], [input_ev, *ev], ["review"])

        # 7. Temporary change removal
        if intake.get("temporary"):
            ends = [x for x in req.clarifications if x]
            job("temporary_removal", "Temporary change removal", "Change originator", "after implementation",
                "The request describes a temporary change.",
                ["Register as a temporary change.",
                 "Removal: " + ("; ".join(ends) if ends else "not stated yet; ask the originator for an end date."),
                 f"On removal, restore {req.asset_id} to its original configuration and close the change."],
                [input_ev], ["intake"])

        # 8. Lessons from past changes
        past = memory.get("past") or []
        summary = memory.get("summary") or {}
        lessons = [(p["moc_id"], t) for p in past for t in p.get("lessons") or []]
        delays = summary.get("delays") or []
        if lessons or delays:
            ev = [L.cite(SourceKind.ENGINEERING_RECORD, f"MoC:{p['moc_id']}", p["moc_id"]) for p in past]
            job("lessons", "Apply lessons from past changes", "Lead engineer", "before implementation",
                "The Memory agent recalled what similar past changes ran into.",
                [*(["Lessons on record:", *[f"- {t} ({m})" for m, t in lessons]] if lessons else []),
                 *(["Delays seen before:", *[f"- {d['reason']} ({d['moc_id']}, +{d['hours']:g} h)" for d in delays]]
                   if delays else [])], ev, ["memory"])

        owners = sorted({j["owner_role"] for j in jobs})
        c.findings.append(L.finding(
            self.spec.id, f"Drafted {len(jobs)} job(s) for {len(owners)} role(s): " + ", ".join(j["title"] for j in jobs) + ".",
            Basis.RULE, [input_ev, asset_ev], verification=Verification.NOT_APPLICABLE,
            note="Fixed templates filled with case facts; nothing has been sent."))
        L.checkpoint(CheckpointKind.VERIFICATION, f"Review the drafted work package ({len(jobs)} jobs) before sending it.",
                     "The drafts are proposals from templates; a person checks and sends them.", "MoC Coordinator",
                     self.spec.id)
        c.gaps.append(Gap("assumption", self.spec.id, "Owner roles are typical roles; assign named people under the site "
                                                      "MoC procedure."))
        c.summary = f"{len(jobs)} jobs drafted for {len(owners)} roles."
        return c, {"jobs": jobs, "count": len(jobs), "owners": owners}
