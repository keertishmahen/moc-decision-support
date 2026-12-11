# Change Case

The guided starting point of the platform: one proposed engineering change, assessed end to
end, with the reasons laid open. Design: [../design-docs/multi-agent-trust.md](../design-docs/multi-agent-trust.md).

## Who uses it

The engineer preparing a change, and the reviewer or approver who has to decide whether to
rely on the platform's assessment.

## What the user can do

| # | The user can | Acceptance |
|---|---|---|
| 1 | Describe a change (type, asset, description) or load the MoC-002 example | Assessment starts only with a description of at least 5 characters |
| 2 | Watch the agents work, live | A side panel lists every agent as Waiting, Analyzing, Complete (with its time), Partial result, Failed or Skipped, updated as each one starts and ends; an Activity feed logs each event with a relative time; the run continues if the user switches tab |
| 3 | Read **what happens**: request completeness (failed checks as questions for the originator), safety functions touched (emergency-shutdown links, safety-critical elements), assets reached, critical assets, propagated downtime, risks, HAZOP/PSSR, approvers, documents, cost and downtime with ranges, similar past changes, and what past changes taught (overruns, rework, incidents, delays, lessons) | Each part has a "Why?" that shows only the agents behind it |
| 4 | Read **who should decide**: AI-led, AI-supported or human-led, with the R/C/U signature | Same result as the Decision Allocation tab for the same input |
| 5 | Read **what to do next**: a recommended course of action with a strength (strong, moderate, weak), the ranked options, and what would change it; a work package of drafted jobs, each with owner role, timing, reason and draft text (the work package card is hidden for now; the agent still runs) | Options come from fixed rules, never from a language model; the allocation is unchanged; drafts can be copied, ticked done and are never sent |
| 6 | Talk to the agents in the **Case Copilot**: answer their questions, ask why, ask for a changed draft, report a checkpoint done | Every reply cites ids from the case; ids not in the case are shown as unverified; nothing changes until the user presses Add to the request, Use this draft or Mark done; without the AI service a rule-based reply says so |
| 7 | **Apply and re-run** with the clarifications added | The agents re-run live with the clarifications attached; a "Changed since the last run" card lists what moved (who decides, risk, recommendation, gaps, jobs); clarifications are listed under the description and can be removed |
| 8 | Open **Why this recommendation?** | Shows claims with their verification, evidence grouped by knowledge source, contributing agents and their roles, assumptions/uncertainties/missing information, and human checkpoints |
| 9 | Tick checkpoints and record a review (name, role, decision, notes) | Kept in this browser; labelled "advice record, not decision authority" |
| 10 | Export the case as JSON, or print it | Export includes the case, the review (with ticked jobs and edited drafts) and the notice; print uses the light theme and omits navigation |
| 11 | Open the allocation in Decision Allocation to adjust the eight axes | The Decision Allocation tab also has "Why this recommendation?" |

## Rules

- Language-model output is always labelled as such and is never presented as verified unless
  a rule checked it against the graph.
- A conflict between agents is never resolved automatically; it becomes a human checkpoint.
- Every case ends with an approval checkpoint for the organisation's accountable approver.
- One failing agent does not fail the case; its part is shown as missing.
- The copilot and the recommendation never change who decides.
- Case memory (earlier runs, clarifications, settled checkpoints) is kept per asset and change
  type in this browser and sent with each run; it is not shared between users.
- Nothing is written to the knowledge graph or stored on the server.
