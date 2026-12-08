"""
tests/agents/test_new_agents.py — the Intake & Completeness and Safety-Critical & SIS agents, offline.

Graph reads use the file-backed graph (tests/file_graph.py via the allocation_service fixture).
"""
from fakes import DESC

from modules.agents import ChangeRequest


def run(sup, change_type="Instrumentation", asset_id="FV-103", description=DESC):
    return sup.assess(ChangeRequest(change_type, asset_id, description))


def contribution(case, agent):
    return next(c for c in case["why_trust"]["contributions"] if c["agent"] == agent)


def checkpoint_texts(case):
    return [c["what"] for c in case["why_trust"]["checkpoints"]]


class TestIntakeAgent:
    def test_a_complete_request_passes_every_check(self, make_supervisor):
        intake = run(make_supervisor())["what_happens"]["intake"]
        assert intake["complete"] and intake["passed"] == intake["total"] and intake["questions"] == []

    def test_a_vague_request_becomes_questions_for_the_originator(self, make_supervisor):
        case = run(make_supervisor(), change_type="Other", description="Fix the thing")
        intake = case["what_happens"]["intake"]
        failed = {c["id"] for c in intake["checks"] if not c["passed"]}
        assert {"specific", "purpose", "type", "subject"} <= failed
        assert any(t.startswith("Complete the change request:") for t in checkpoint_texts(case))
        assert any("meant to achieve" in g["text"] for g in case["why_trust"]["missing"] if g["agent"] == "intake")

    def test_a_temporary_change_without_an_end_is_flagged(self, make_supervisor):
        desc = "Install a temporary bypass around FV-103 to keep feed flowing while the positioner is repaired"
        intake = run(make_supervisor(), description=desc)["what_happens"]["intake"]
        assert intake["temporary"]
        assert next(c for c in intake["checks"] if c["id"] == "end")["passed"] is False

    def test_a_temporary_change_with_an_end_passes(self, make_supervisor):
        desc = "Install a temporary bypass around FV-103 for 5 days to keep feed flowing while the positioner is repaired"
        intake = run(make_supervisor(), description=desc)["what_happens"]["intake"]
        assert next(c for c in intake["checks"] if c["id"] == "end")["passed"] is True

    def test_like_for_like_wording_raises_a_screening_check(self, make_supervisor):
        desc = "Like-for-like replacement of the FV-103 positioner to restore reliable temperature control"
        case = run(make_supervisor(), description=desc)
        assert case["what_happens"]["intake"]["replacement_in_kind"]
        assert any("replacement in kind" in t for t in checkpoint_texts(case))

    def test_intake_findings_are_rules_not_language_model(self, make_supervisor):
        c = contribution(run(make_supervisor()), "intake")
        assert c["basis"] == "rule" and all(f["basis"] == "rule" for f in c["findings"])


class TestSafetyAgent:
    def test_an_esd_tripped_valve_raises_the_sil_check(self, make_supervisor):
        case = run(make_supervisor(), asset_id="SV-204",
                   description="Upgrade slide valve actuator to improve catalyst circulation control and monitoring")
        safety = case["what_happens"]["safety"]
        assert [a["asset_id"] for a in safety["shut_down_by"]] == ["ESD-SYS"]
        assert safety["touches_safety_function"] and safety["safety_critical"]
        assert any("SIL" in t for t in checkpoint_texts(case))

    def test_the_esd_system_lists_what_it_shuts_down(self, make_supervisor):
        case = run(make_supervisor(), change_type="Procedural", asset_id="ESD-SYS",
                   description="Revise FCC emergency shutdown procedure and train operators")
        safety = case["what_happens"]["safety"]
        assert [a["asset_id"] for a in safety["shuts_down"]] == ["EX-403", "F-501", "R-201", "RG-401", "SV-204"]
        assert safety["is_safety_system"]
        assert any(t.startswith("Check the shutdown logic") for t in checkpoint_texts(case))

    def test_an_asset_without_shutdown_links_states_the_gap(self, make_supervisor):
        case = run(make_supervisor())
        safety = case["what_happens"]["safety"]
        assert safety["shut_down_by"] == [] and safety["shuts_down"] == [] and not safety["touches_safety_function"]
        assert not any("SIL" in t for t in checkpoint_texts(case))
        assert any("No emergency-shutdown link" in g["text"] for g in case["why_trust"]["missing"])

    def test_safety_findings_are_verified_graph_facts(self, make_supervisor):
        c = contribution(run(make_supervisor(), asset_id="SV-204",
                             description="Upgrade slide valve actuator to improve catalyst circulation control"), "safety")
        assert c["findings"] and all(f["basis"] == "deterministic" and f["verification"] == "verified"
                                     for f in c["findings"])

    def test_the_allocation_is_unchanged_by_the_new_agents(self, make_supervisor):
        case = make_supervisor().assess(ChangeRequest("Instrumentation", "FV-103", DESC, moc_id="MoC-002"))
        assert case["who_decides"]["result"]["allocation"] == "AI_SUPPORTED"
