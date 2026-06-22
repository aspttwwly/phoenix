# Task Plan Workflow

This project now supports a standard `task_plan.json` handoff between Command Chat and Patch Lab.

## Flow

1. Command Chat runs a real committee analysis.
2. `task_plan_generator.py` builds a structured task plan from the user task, attachments, selected models, and committee report.
3. `task_plan_store.py` saves the plan under ignored runtime folder `task_plans/` and updates `task_plans/latest.json`.
4. The GUI shows a compact summary, unresolved conflicts, and short decision buttons.
5. After confirmation, the plan is locked, marked `ready_for_execution`, and loaded into Patch Lab.
6. Patch Lab runs `execution_gatekeeper.py` before model calls.
7. Patch proposal, apply, and verify results are appended back to the plan through `patch_result_recorder.py`.
8. Stage ownership and evidence updates are enforced by `task_handoff_manager.py`.

## Runtime Files

- Runtime task plans: `task_plans/<task_id>/task_plan.json`
- Latest runtime copy: `task_plans/latest.json`
- Version snapshots: `task_plans/<task_id>/versions/*.json`
- Tracked example: `docs/examples/task_plan.example.json`

`task_plans/` is intentionally ignored by git because it contains local task execution records.

## Blocking Rules

Patch Lab does not call patch models when the active task plan has:

- unresolved conflicts;
- required user decisions;
- missing validation commands;
- missing semantic invariants;
- dirty git worktree;
- untracked target files;
- unavailable required provider health from the last health check.

If a proposal contains no diff, or no structured patch candidates without a direct diff fallback, the task status becomes `patch_blocked`.

## Verification

Run:

```powershell
python -m py_compile task_plan_schema.py execution_gatekeeper.py patch_result_recorder.py task_handoff_manager.py task_plan_generator.py task_plan_store.py model_committee_gui.py
python -m unittest tests.test_task_plan_schema tests.test_execution_gatekeeper tests.test_patch_result_recorder tests.test_task_handoff_manager tests.test_task_plan_generator tests.test_task_plan_store tests.test_model_committee_gui
```
