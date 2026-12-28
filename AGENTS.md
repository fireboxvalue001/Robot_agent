# Project Instructions

## Required Before Every Change

1. Read [Project Rules](docs/PROJECT_RULES.md), the single authoritative project constraint document.
2. Read the [Workflow Reference Index](knowledge/workflow_reference/README.md), then the relevant approved general and scenario-specific references. Check pending questions, but never treat pending material as approved knowledge.
3. Read the [Design and Change SOP](docs/CHANGE_SOP.md), including the latest decisions and pending entries. Inspect the affected implementation, tests, and current worktree. Identify the applicable constraints, capability or knowledge gaps, affected upstream and downstream components, and behavior to preserve before editing.
4. If the requested change conflicts with a project rule, explain the conflict and obtain explicit user approval before changing that rule or its protected behavior.

These steps apply to coding, configuration, templates, and documentation changes, even when earlier chat context contains a summary. Do not rely on conversation memory instead of reading the files.

When creating or changing any agent, explicitly review Section 7 of `docs/PROJECT_RULES.md`. It applies to current and future agents; existing role-specific configurations do not replace it. Verify runtime enforcement rather than treating a prompt or a document reference as enforcement.

## Workflow requests

Use [orchestrate-workflow](.agents/skills/orchestrate-workflow/SKILL.md) for requests to turn task text or documents into a reviewable plan and diagram or to verify a run archive. Do not start a run for code maintenance or isolated module work.

## Required Before Delivery

Run the applicable checks in `docs/PROJECT_RULES.md` and report what was verified, what remains uncertain, and any approval still needed. Never silently expand C2, replace the C3 editor, or treat planning success as authorization to execute hardware.

Use the cross-component checks in [the SOP](docs/CHANGE_SOP.md). Record each independent change and its verification in section 5. On explicit user acceptance, including an approval-only follow-up, update the affected design and regression guidance and append the dated decision with its scope and evidence under the same ID. Keep unaccepted work pending. Log maintenance alone does not require another entry.

Do not duplicate the authoritative rules here. Keep detailed constraints in `docs/PROJECT_RULES.md` and approved domain knowledge in `knowledge/workflow_reference/`.
