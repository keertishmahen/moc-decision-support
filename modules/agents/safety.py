"""
modules/agents/safety.py — the Safety-Critical & SIS agent.

Reads the emergency-shutdown links around the changed asset from the knowledge graph:
whether an emergency shutdown system trips it, and, when the asset is itself a safety
system, which equipment it shuts down. These links are not process flow, so the Impact &
Dependency agent's reach does not include them. Everything here is read from stored data;
the agent raises checks for a functional-safety engineer and decides nothing.
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

from core.provenance import AgentContribution, AgentStatus, Basis, CheckpointKind, Gap, SourceKind, Verification

from .base import Agent, AgentSpec, RunContext

SAFETY_TYPES = ("safety system", "safety instrumented system", "esd", "interlock", "trip system")


class SafetyAgent(Agent):
    spec = AgentSpec(
        id="safety", name="Safety-Critical & SIS Agent",
        role="Checks whether the change touches an emergency-shutdown or other safety function, and raises the "
             "functional-safety checks a person must make.",
        pattern="specialist", stage=1, basis=Basis.DETERMINISTIC,
        components=("modules.decision_allocation.graph_store.get_safety_links",),
        sources=(SourceKind.KNOWLEDGE_GRAPH, SourceKind.ONTOLOGY),
    )

    def run(self, ctx: RunContext) -> Tuple[AgentContribution, Any]:
        from modules.decision_allocation import graph_store

        req, L = ctx.request, ctx.ledger
        c = self.spec.contribution()
        links = graph_store.get_safety_links(ctx.tools.get("neo4j"), req.asset_id)
        if not links:
            c.status = AgentStatus.DEGRADED
            c.gaps.append(Gap("missing", self.spec.id, f"Asset {req.asset_id} is not in the knowledge graph."))
            c.summary = "Asset not found."
            return c, {"shut_down_by": [], "shuts_down": [], "safety_critical": None, "touches_safety_function": None,
                       "is_safety_system": None}

        asset = links.get("asset") or {}
        by: List[Dict] = links.get("shut_down_by") or []
        trips: List[Dict] = links.get("shuts_down") or []
        crit = asset.get("criticality")
        equipment = str(asset.get("equipment_type") or "")
        is_safety_system = bool(trips) or equipment.lower() in SAFETY_TYPES
        safety_critical = (crit or 0) >= 5
        touches = bool(by) or is_safety_system

        asset_ev = L.cite(SourceKind.KNOWLEDGE_GRAPH, f"Asset:{req.asset_id}", req.asset_id,
                          f"{equipment or 'type not recorded'}, criticality {crit}")
        rel_ev = L.cite(SourceKind.ONTOLOGY, "Relationship:SHUTS_DOWN", "SHUTS_DOWN",
                        "emergency-shutdown link between a safety system and the equipment it trips")

        if by:
            ids = [b["asset_id"] for b in by]
            ev = [L.cite(SourceKind.KNOWLEDGE_GRAPH, f"Asset:{i}", i, "shuts down " + req.asset_id) for i in ids]
            c.findings.append(L.finding(
                self.spec.id, f"{req.asset_id} is tripped by {', '.join(ids)}: the change touches an emergency-shutdown "
                              "function.", Basis.DETERMINISTIC, [asset_ev, rel_ev, *ev],
                verification=Verification.VERIFIED, note="Read directly from the knowledge graph."))
        if trips:
            ids = [t["asset_id"] for t in trips]
            ev = [L.cite(SourceKind.KNOWLEDGE_GRAPH, f"Asset:{t['asset_id']}", t["asset_id"],
                         f"{t.get('equipment_type')}, criticality {t.get('criticality')}") for t in trips]
            c.findings.append(L.finding(
                self.spec.id, f"{req.asset_id} shuts down {len(ids)} asset(s): {', '.join(ids)}.", Basis.DETERMINISTIC,
                [asset_ev, rel_ev, *ev], verification=Verification.VERIFIED,
                note="Shutdown links are not process flow, so they are not counted in the downstream reach."))
        if safety_critical:
            c.findings.append(L.finding(self.spec.id, f"{req.asset_id} is criticality {crit}: a safety-critical element.",
                                        Basis.DETERMINISTIC, [asset_ev], verification=Verification.VERIFIED))

        if touches:
            L.checkpoint(CheckpointKind.VERIFICATION,
                         "Confirm the safety instrumented function and its SIL are unaffected, or plan a functional "
                         "safety assessment (IEC 61511) before implementation.",
                         "The change touches an emergency-shutdown function recorded in the knowledge graph.",
                         "Functional Safety Engineer", self.spec.id)
        if trips:
            L.checkpoint(CheckpointKind.VERIFICATION,
                         f"Check the shutdown logic and trip testing for {', '.join(t['asset_id'] for t in trips)}.",
                         f"{req.asset_id} is a safety system; a change to it can alter how these assets are tripped.",
                         "Functional Safety Engineer", self.spec.id)
        if not touches:
            c.gaps.append(Gap("missing", self.spec.id,
                              f"No emergency-shutdown link is recorded for {req.asset_id} in the knowledge graph."))
        c.gaps.append(Gap("missing", self.spec.id, "SIL ratings and safety requirements specifications are not in the "
                                                   "knowledge graph; confirm them from site records."))

        parts = []
        if by:
            parts.append(f"tripped by {', '.join(b['asset_id'] for b in by)}")
        if trips:
            parts.append(f"shuts down {len(trips)} asset(s)")
        if safety_critical:
            parts.append("safety-critical")
        text = ", ".join(parts)
        c.summary = f"{text[:1].upper()}{text[1:]}." if parts else "No safety function recorded."
        return c, {"shut_down_by": by, "shuts_down": trips, "safety_critical": safety_critical,
                   "touches_safety_function": touches, "is_safety_system": is_safety_system}
