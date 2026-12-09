# Project Instructions

## Required Before Every Change

1. Read [Project Rules](docs/PROJECT_RULES.md), the single authoritative project constraint document.
2. Read the [Workflow Reference Index](knowledge/workflow_reference/README.md), then the relevant approved general and scenario-specific references. Check pending questions, but never treat pending material as approved knowledge.
3. Inspect the affected implementation, tests, and current worktree. Identify the applicable constraints and any capability or knowledge gaps before editing.
4. If the requested change conflicts with a project rule, explain the conflict and obtain explicit user approval before changing that rule or its protected behavior.

These steps apply to coding, configuration, templates, and documentation changes, even when earlier chat context contains a summary. Do not rely on conversation memory instead of reading the files.

When creating or changing any agent, explicitly review Section 7 of `docs/PROJECT_RULES.md`. It applies to current and future agents; existing role-specific configurations do not replace it. Verify runtime enforcement rather than treating a prompt or a document reference as enforcement.

## Required Before Delivery

Run the applicable checks in `docs/PROJECT_RULES.md` and report what was verified, what remains uncertain, and any approval still needed. Never silently expand C2, replace the C3 editor, or treat planning success as authorization to execute hardware.

Do not duplicate the authoritative rules here. Keep detailed constraints in `docs/PROJECT_RULES.md` and approved domain knowledge in `knowledge/workflow_reference/`.
