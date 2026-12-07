# Offline closed-loop evaluation

## Recommended: one-click verification in the page

Generate a plan using the existing AI planning entry, then open 离线闭环评测（模拟） and click **一键验证当前编排**. The page sends an immutable snapshot to `POST /api/offline-evaluation/run`; the backend reuses the same offline adapter and runner, and returns a report displayed immediately. No terminal command, JSON export or report import is needed. Restart the backend once after updating this feature, then refresh the page.

The endpoint accepts `{"payload": <native response or export envelope>, "policy": "all"}`. The profile is inferred only from the declared scenario; no supplied filesystem path or alternative example plan is accepted. The endpoint does not call an AI model, write reports, publish MQTT or issue device commands. The existing profile/scope limits still apply. Invalid candidates return a rejected report; unsupported scenarios produce an explicit error. Stale input or edited operation cards require replanning first; results from an older request are not substituted for a newer plan or imported report.

The **高级选项：导入与导出** section retains plan export, report download and report import for reproducibility and command-line evaluation. The steps below describe that optional manual path, not the default user workflow.

### Experiment tables and negative-plan controls

Successful candidate validation now also generates `experiment` in the report:

- `negative_controls`: a positive baseline check followed by three isolated mutations of the current plan: delete a required parameter, substitute an unknown operation ID, and bypass a required action. Each mutated candidate goes through the actual evaluation gate. A test passes only when its specific expected error code is present and no simulated dispatch occurs. These tests do not add execution scenarios to the existing suite or modify the original plan. Invalid baselines do not receive experimental success claims.
- `policies` and `cases`: the cross-policy table and individual-run rows. The page shows the table with horizontal scrolling. Advanced options export UTF-8 BOM CSV files for the summary and individual runs; JSON preserves all evidence and the negative-control details. Formula-like CSV text is escaped for spreadsheet safety.
- `provenance`: original suite and SHA-256 digest, effective profile and selected case budgets, relevant code/scenario/library hashes, Python/platform information and original planner generation metadata. Evaluation makes zero model calls. Preserve the code revision along with the report; a digest identifies code but does not archive it.

Metric definitions:

- Completion rate: `outcome == completed` / all runs for that policy. This measures simulated goal completion, not correctness of stopping.
- Correct-stop rate: stopped runs satisfying every oracle criterion / runs whose independent expected outcome is stopped.
- Recovery rate: completed runs satisfying every oracle criterion / disturbed runs expected to complete. This is stricter than merely reaching a completed outcome.
- Expectation rate: runs satisfying all oracle criteria / all runs.
- A zero denominator is `null` (not applicable), not 0% or 100%.
- Waiting, verified retry and inserted repair are counts of the three revision-event types, not disjoint classes of tasks. One task may contribute to more than one type. Inserted steps exclude synthetic wait markers. Repeated dispatches are counted separately from revision intentions.
- Candidate and search-state counts are sums, not unique global counts. Ticks are simulated, not wall-clock or physical duration. The global-search strategy is deterministic search over a wider action set, not AI global replanning. Do not infer AI-planning superiority from these tables.

Old imported reports without `experiment` remain readable but cannot export these CSV tables; regenerate with one-click validation to obtain the new fields.

Run from the project directory. Python 3.10+ is sufficient; the runner uses only the standard library. It does not start the backend, use a model API, MQTT, or issue device commands.

```powershell
python offline_eval.py --output offline-report.json
python offline_eval.py --case hold_target_occupied_after_pick --policy local --output offline-one.json
```

Open the existing page, go to 执行状态与实验结果 → 离线闭环评测（模拟）, and import the generated report. Select a case and strategy to view the initial plan, revisions, preserved actions, and event timeline. Import is local and read-only; the current workflow and its execution archive are not modified.

## Cases

`examples/offline-eval-suite.json` contains 24 pilot cases (normal, recoverable and blocked/unknown conditions). The profiles reuse the node and operation IDs from `sample_hold.json` and the post-preparation send/readout segment of `wet_detection_demo.json` (starting at `tube_pick`). The runner follows the segment's ordinary `next` path and handles its action, guard and wait nodes. It does not claim to interpret arbitrary conditional workflows or simulate the preceding wet-chemistry steps.

- State keys use flat dotted names. A missing, hidden, or null field is unknown. A rule's `pre` must be met before dispatch; `effects` update simulation state, and `verify` (defaults to `effects`) checks the observed outcome.
- A one-shot event can use `at_tick`, `before_step` or `after_step`. Use `patch` to set state, `hide`/`show` to change observability, and `feedback`/`override_effects` on an after-step event to decouple the acknowledgement from actual effects. An empty override applies no normal effects. Ticks are simulated, not physical time.
- The fixed baseline stops for review on a failed or unknown condition. The global repair baseline searches all replayable actions from the original prefix; the local strategy first filters them by their effects on unsatisfied requirements and their dependencies. Both search to depth four using the currently observed state, without future events or expected labels. They can wait for fresh evidence within a common budget. Unknown effects are reobserved before another dispatch is considered; only explicitly replayable actions may be repeated when a known failure and valid preconditions justify it.
- `expected` is an oracle evaluated after execution. It can check the outcome, actions that must remain verified without repetition, required replays, and prohibited repetitions. The report also counts candidate search scope, repeated dispatches and simulated constraint violations.

This pilot measures decision behavior under modeled transitions. The two repair policies can legitimately find the same repair on these small fixtures; the initial result is not evidence of better end-to-end recovery or physical task performance.

## Validate an exported planner result

1. In the existing page select the sample-hold scenario and generate a plan. A suitable input is:
   `样品定时静置；样品标识：S-01；静置位置：暂存点A；静置时长：3秒；存放方式：遮光；样品标识已核对：是`.
   Choose AI planning to test an actual AI-backed result. The offline runner itself never calls that API.
2. In 离线闭环评测（模拟）, click 导出当前编排用于离线验证. Save the browser download as `offline-plan-input.json` in the project directory.
3. Run:

```powershell
.\.venv\Scripts\python.exe offline_eval.py --plan offline-plan-input.json --profile hold --output candidate-report.json
.\.venv\Scripts\python.exe offline_eval.py --plan offline-plan-input.json --case hold_target_occupied_after_pick --output candidate-one.json
```

4. Import the resulting report in the page. Inspect candidate validation, the original input, plan revisions and state observations. A rejected candidate has explicit issue codes and no dispatch events.

The input is either the native `/api/planner/plan` response, or an envelope with `planner_result` containing that response. Page exports retain the original backend response and request text for locally generated intelligent plans. It is not necessary to construct a new step format. Original data is included unchanged with a SHA-256 digest in `candidate_plan`.

`offline_plan_adapter.py` validates operation IDs/versions and input schemas using the project's existing jsonschema dependency, resolves parameter bindings, and checks required steps, control edges and order against the selected reviewed simulation profile. The goal and transition rules come from that independent profile, never from a candidate's claimed success or goal. For hold, one simulated tick represents one second of the requested duration (bounded to 900 seconds); this is not real-time physics. Object and location names are symbolic roles for one sample and target, not verified coordinates or hardware bindings.

Current limits are intentional: native conditional workflows are supported only where their ordinary chain exactly matches a modelled profile. Linear `steps` results, new instruments, arbitrary branches, loops and full wet-chemistry workflows are rejected, not silently repaired or reported as evaluated. `wet` covers only the explicit segment starting at `tube_pick`; a full workflow export is rejected because its entry/scope differs. Static invalid candidates are rejected before execution; runtime faults invoke the existing deterministic local/global repair. There is no AI replanning in this implementation. Add reviewed simulation models before extending support.

For negative tests, copy an export and remove a required parameter, change an operation ID, or skip `move` by changing `pick.next` to `release`. Run the same command and verify that the report lists the specific issues and contains no dispatch. Do not edit the sole original export when preparing mutations.

Regression tests:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_offline*.py"
node tests/offline-eval-view-test.js offline-report.json
```
