"""
modules/agents/intake.py — the Intake & Completeness agent.

Checks that a change request is complete and clear enough to assess, before anyone spends
review time on it. Every check is a transparent rule over the request text; nothing is
inferred by a language model and nothing is decided: failed checks become questions for
the person who raised the change.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from core.provenance import AgentContribution, Basis, CheckpointKind, Gap, SourceKind, Verification

from .base import Agent, AgentSpec, RunContext

# The change types the request form offers (mirrors frontend/src/constants.ts CHANGE_TYPES).
CHANGE_TYPES = (
    "Mechanical", "Instrumentation", "Process Parameter", "Mechanical Maintenance", "Process & Instrumentation",
    "Mechanical Efficiency Improvement", "Procedural", "Mechanical Integrity Improvement",
)

MIN_WORDS, MIN_CHARS = 8, 40
PURPOSE = re.compile(r"\b(to|in order to|improve|improves|reduce|reduces|prevent|enable|enables|ensure|comply|"
                     r"because|due to|so that|increase|eliminate|restore|address)\b|\breplace\b.*\bwith\b", re.I)
SUBJECT = re.compile(r"\b(valve|pump|actuator|reactor|regenerator|compressor|exchanger|heater|cyclone|expander|"
                     r"fractionator|line|pipe|piping|vessel|tank|instrument|transmitter|controller|interlock|"
                     r"alarm|setpoint|set point|trip|procedure|sop|logic|software|parameter|temperature|pressure|"
                     r"flow|level|catalyst|seal|motor|blower|system)\b", re.I)
TEMPORARY = re.compile(r"\b(temporary|temporarily|bypass|bypassed|trial|interim|jumper|stopgap|short[- ]term)\b", re.I)
END_CUE = re.compile(r"\b(until|(for|within|after) \d+\s*(hours?|days?|weeks?|months?)|by \d{1,2}[ /-]|"
                     r"\d{4}-\d{2}-\d{2}|end date|expires?|removed (on|by|after|within|before|once|when)|"
                     r"next (turnaround|shutdown))\b", re.I)
IN_KIND = re.compile(r"\b(like[- ]for[- ]like|replacement in kind|in[- ]kind replacement|same specification|"
                     r"identical (part|item|spec))\b", re.I)


class IntakeAgent(Agent):
    spec = AgentSpec(
        id="intake", name="Intake & Completeness Agent",
        role="Checks the change request is complete and clear before it is assessed, and turns any gaps into "
             "questions for the person who raised it.",
        pattern="specialist", stage=1, basis=Basis.RULE,
        components=("modules.agents.intake.IntakeAgent (rule checks on the request)",),
        sources=(SourceKind.USER_INPUT, SourceKind.ONTOLOGY),
    )

    def run(self, ctx: RunContext) -> Tuple[AgentContribution, Any]:
        req, L = ctx.request, ctx.ledger
        c = self.spec.contribution()
        text = (req.text or "").strip()
        words = len(text.split())
        input_ev = L.cite(SourceKind.USER_INPUT, "Input:change", f"{req.change_type} change to {req.asset_id}", text[:300])
        clar_ev = [L.cite(SourceKind.USER_INPUT, f"Input:clarification-{i}", f"Clarification {i} from the engineer", t[:300])
                   for i, t in enumerate(req.clarifications, 1)]
        types_ev = L.cite(SourceKind.ONTOLOGY, "ChangeTypes", "Change types offered by the request form",
                          ", ".join(CHANGE_TYPES))
        if clar_ev:
            c.findings.append(L.finding(
                self.spec.id, f"{len(clar_ev)} clarification(s) from the engineer were added to the request and assessed.",
                Basis.RULE, clar_ev, verification=Verification.NOT_APPLICABLE))

        temporary = bool(TEMPORARY.search(text))
        in_kind = bool(IN_KIND.search(text))
        mentions_asset = bool(req.asset_id) and req.asset_id.lower() in text.lower()
        checks: List[Dict[str, Any]] = [
            _check("specific", "The description is specific enough",
                   words >= MIN_WORDS and len(text) >= MIN_CHARS,
                   f"{words} words", "Can you describe the change in more detail (what changes, where and how)?"),
            _check("purpose", "It states what the change is for", bool(PURPOSE.search(text)),
                   "purpose stated" if PURPOSE.search(text) else "no purpose found",
                   "What is the change meant to achieve?"),
            _check("type", "The change type is classified", req.change_type in CHANGE_TYPES,
                   req.change_type or "none", "Which change type applies (for example Mechanical, Instrumentation, "
                                              "Process Parameter or Procedural)?"),
            _check("subject", "It names what is being changed", mentions_asset or bool(SUBJECT.search(text)),
                   "equipment, procedure or parameter named" if (mentions_asset or SUBJECT.search(text))
                   else "no equipment, procedure or parameter named",
                   "Which equipment, procedure or parameter is being changed?"),
        ]
        if temporary:
            has_end = bool(END_CUE.search(text))
            checks.append(_check("end", "A temporary change states when it ends", has_end,
                                 "end stated" if has_end else "temporary, no end stated",
                                 "When will the temporary change be removed, and who will remove it?"))

        passed = sum(1 for k in checks if k["passed"])
        failed = [k for k in checks if not k["passed"]]
        questions = [k["question"] for k in failed]

        c.findings.append(L.finding(
            self.spec.id, f"Request completeness: {passed} of {len(checks)} checks passed.", Basis.RULE,
            [input_ev, *clar_ev, types_ev], verification=Verification.NOT_APPLICABLE,
            note="Transparent rules over the request text; see the checks for each reason."))
        for k in failed:
            c.findings.append(L.finding(self.spec.id, f"Incomplete: {k['label'].lower()} ({k['detail']}).", Basis.RULE,
                                        [input_ev], verification=Verification.NOT_APPLICABLE))
            c.gaps.append(Gap("missing", self.spec.id, k["question"]))
        if temporary:
            c.findings.append(L.finding(self.spec.id, "The request describes a temporary change.", Basis.RULE, [input_ev],
                                        verification=Verification.NOT_APPLICABLE))
        if in_kind:
            c.findings.append(L.finding(self.spec.id, "The request describes a like-for-like replacement.", Basis.RULE,
                                        [input_ev], verification=Verification.NOT_APPLICABLE))
            L.checkpoint(CheckpointKind.VERIFICATION,
                         "Confirm whether this is a replacement in kind; if so, it may not need a full MoC.",
                         "The request uses like-for-like wording; only a competent person can confirm it.",
                         "MoC Coordinator", self.spec.id)
        if questions:
            L.checkpoint(CheckpointKind.VERIFICATION, "Complete the change request: " + " ".join(questions),
                         "Gaps in the request make every later assessment less reliable.",
                         "Change originator", self.spec.id)

        c.summary = (f"{passed} of {len(checks)} checks passed"
                     + (f"; {len(questions)} question(s) for the originator." if questions else "; request complete."))
        return c, {"checks": checks, "passed": passed, "total": len(checks), "complete": not questions,
                   "questions": questions, "temporary": temporary, "replacement_in_kind": in_kind}


def _check(cid: str, label: str, ok: bool, detail: str, question: str) -> Dict[str, Any]:
    return {"id": cid, "label": label, "passed": bool(ok), "detail": detail, "question": question}
