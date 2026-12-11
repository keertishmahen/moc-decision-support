"""
tests/agents/test_agentic.py — the agentic layer, offline: Memory, Recommendation, Work Package and the
clarification loop. Graph reads come from the file-backed graph; AI components are faked.
"""
import pytest
from fakes import DESC, FakeRisk

from core.provenance import Basis
from modules.agents import ChangeRequest, Supervisor
from modules.agents.registry import build_agents

NEW = {"memory", "recommendation", "work_package"}
ESD_DESC = "Revise the emergency shutdown procedure to add a staged trip sequence for the reactor and regenerator"
BYPASS = "Install a temporary bypass around SV-204 to keep the catalyst flowing while the actuator is repaired"


def run(sup, change_type="Instrumentation", asset_id="FV-103", description=DESC, **kw):
    return sup.assess(ChangeRequest(change_type, asset_id, description, **kw))


def contribution(case, agent):
    return next(c for c in case["why_trust"]["contributions"] if c["agent"] == agent)


class TestMemoryAgent:
    def test_recalls_past_changes_on_the_same_asset_with_their_outcomes(self, make_supervisor):
        case = run(make_supervisor(), asset_id="SV-204", description=BYPASS)
        memory = case["what_happens"]["memory"]
        same = next(p for p in memory["past"] if p["moc_id"] == "MoC-005")
        assert "same asset" in same["why"] and same["cost_overrun_pct"] is not None
        assert memory["summary"]["count"] == len(memory["past"]) >= 1
        findings = contribution(case, "memory")["findings"]
        assert all(f["verification"] == "verified" for f in findings if f["basis"] == Basis.DETERMINISTIC.value)

    def test_an_example_case_does_not_recall_its_own_outcome(self, make_supervisor):
        case = run(make_supervisor(), moc_id="MoC-002")
        assert "MoC-002" not in [p["moc_id"] for p in case["what_happens"]["memory"]["past"]]

    def test_case_memory_from_the_browser_is_reported(self, make_supervisor):
        case = run(make_supervisor(), prior_runs=2, last_run_at="2026-12-10 14:00",
                   settled=("Hold the HAZOP before implementation.",))
        assert case["what_happens"]["memory"]["case"]["prior_runs"] == 2
        assert any("assessed 2 time(s) before" in f["statement"] for f in contribution(case, "memory")["findings"])


class TestRecommendationAgent:
    def test_an_emergency_shutdown_system_is_planned_into_a_shutdown_or_staged(self, make_supervisor):
        rec = run(make_supervisor(), change_type="Procedural", asset_id="ESD-SYS", description=ESD_DESC)["what_happens"]["recommendation"]
        assert rec["recommended"] in ("B", "C")
        c = next(o for o in rec["options"] if o["id"] == "C")
        assert any("Proof-test" in a for a in c["actions"])
        assert [o["rank"] for o in rec["options"]] == list(range(1, len(rec["options"]) + 1))

    def test_an_incomplete_request_is_held(self, make_supervisor):
        rec = run(make_supervisor(), asset_id="SV-204", description=BYPASS)["what_happens"]["recommendation"]
        assert rec["recommended"] == "D" and rec["strength"] != "strong"
        assert rec["open_items"]["questions"]

    def test_a_verification_conflict_makes_the_recommendation_weak(self, make_supervisor):
        case = run(make_supervisor(risk_engine=FakeRisk(named=("R-201", "XV-999"))))
        assert case["what_happens"]["recommendation"]["strength"] == "weak"

    def test_a_person_chooses_the_course_of_action(self, make_supervisor):
        case = run(make_supervisor())
        assert any(c["what"].startswith("Choose the course of action") and c["kind"] == "approval"
                   for c in case["why_trust"]["checkpoints"])

    def test_who_decides_is_unchanged_by_the_new_agents(self, make_supervisor):
        full = make_supervisor()
        before = Supervisor(full.tools, agents=[a for a in build_agents() if a.spec.id not in NEW])
        for kw in ({}, {"moc_id": "MoC-002"}):
            assert run(full, **kw)["who_decides"]["result"] == run(before, **kw)["who_decides"]["result"]


class TestWorkPackageAgent:
    def test_drafts_the_reviews_and_approvals_for_a_change(self, make_supervisor):
        jobs = run(make_supervisor())["what_happens"]["work_package"]["jobs"]
        keys = {j["key"] for j in jobs}
        assert {"hazop", "pssr", "approvals"} <= keys
        assert all(j["owner_role"] and j["draft"].startswith("Change: Instrumentation change to FV-103") for j in jobs)
        assert [j["id"] for j in jobs] == [f"J{i:02d}" for i in range(1, len(jobs) + 1)]

    def test_a_safety_function_and_a_temporary_change_get_their_own_jobs(self, make_supervisor):
        keys = {j["key"] for j in run(make_supervisor(), asset_id="SV-204", description=BYPASS)["what_happens"]["work_package"]["jobs"]}
        assert {"functional_safety", "temporary_removal", "complete_request"} <= keys

    def test_nothing_is_sent(self, make_supervisor):
        case = run(make_supervisor())
        assert any("before sending it" in c["what"] for c in case["why_trust"]["checkpoints"])


class TestClarificationLoop:
    def test_a_clarification_closes_the_intake_gap_and_the_hold(self, make_supervisor):
        sup = make_supervisor()
        before = run(sup, asset_id="SV-204", description=BYPASS)
        after = run(sup, asset_id="SV-204", description=BYPASS,
                    clarifications=("The bypass will be removed after 14 days by the maintenance supervisor.",))
        assert not before["what_happens"]["intake"]["complete"]
        assert after["what_happens"]["intake"]["complete"]
        assert after["what_happens"]["recommendation"]["recommended"] != "D"
        removal = next(j for j in after["what_happens"]["work_package"]["jobs"] if j["key"] == "temporary_removal")
        assert "14 days" in removal["draft"]
        assert after["request"]["clarifications"] == ["The bypass will be removed after 14 days by the maintenance supervisor."]

    @pytest.mark.parametrize("answer", [
        "The bypass will be removed within 14 days, once the actuator is repaired and tested.",
        "It is removed once the actuator is back in service.",
        "Removed before the next turnaround.",
        "The bypass stays for 3 days.",
    ])
    def test_everyday_end_date_answers_close_the_gap(self, make_supervisor, answer):
        case = run(make_supervisor(), asset_id="SV-204", description=BYPASS, clarifications=(answer,))
        assert case["what_happens"]["intake"]["complete"], answer

    def test_the_new_agents_never_use_a_language_model(self, make_supervisor):
        case = run(make_supervisor())
        for agent in NEW:
            assert all(f["basis"] != Basis.LLM.value for f in contribution(case, agent)["findings"]), agent
