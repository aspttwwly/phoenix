# Phoenix Stage Plan Schema v1

Phoenix v1.0 stores local stage-plan memory in ignored `stage_plans/` folders. Source code and schema documentation are versioned, while plan instances remain local runtime data.

## Plan Folder

Each plan lives under:

```text
stage_plans/<plan_id>/
```

Files:

- `plan.json`: objective, target version, scope, acceptance criteria, safety limits, stages, active stage, and overall status.
- `progress.jsonl`: chronological progress records, including Autopilot cycle summaries.
- `blockers.jsonl`: open or resolved blocking reasons linked to a stage and source progress event.
- `events.jsonl`: append-only activity trail for plan creation, stage updates, progress, and blocker changes.

## Plan Fields

- `schema`: always `stage_plan_v1`.
- `plan_id`: stable local identifier.
- `title`: reader-facing plan name.
- `objective`: the outcome Phoenix is trying to reach.
- `target_version`: intended release target, such as `v1.0`.
- `status`: `active`, `blocked`, `completed`, or `paused`.
- `active_stage_id`: the stage Phoenix should read first when deciding the next action.
- `scope`: bounded work included in this plan.
- `acceptance_criteria`: conditions that must be satisfied before the plan can be considered done.
- `safety_limits`: constraints that must not be crossed while pursuing the plan.
- `stages`: ordered stage records.

## Stage Fields

Each stage contains:

- `id`: stable stage identifier.
- `title`: reader-facing stage name.
- `objective`: stage-specific outcome.
- `status`: `pending`, `in_progress`, `blocked`, `completed`, or `skipped`.
- `acceptance_criteria`: stage-level checks.
- `blocker_summary`: current blocking reason when status is `blocked`.
- `completed_summary`: what made the stage complete.
- `created_at`, `updated_at`, `completed_at`: timestamps.

## Progress Records

Progress records are written to `progress.jsonl` and include:

- `event_type`: for example `autopilot_cycle`.
- `summary`: concise human-readable result.
- `details`: structured facts such as verification counts, committee status, and selected models.
- `blockers`: blocking reasons opened by this event.
- `completed_work`: work evidenced by this event.
- `skipped_work`: work deliberately skipped.
- `artifacts`: local paths to verification, committee, state, or report files.

## Autopilot Integration

When `auto_stage_plan` is enabled in `autopilot_config.json`, each Autopilot cycle:

- Ensures a target stage plan exists.
- Records verification counts, provider health, DeepSeek gate status, committee decision, and artifact paths.
- Opens blocker records when required verification, committee, or DeepSeek gates fail.
- Updates the active stage status to `in_progress` or `blocked`.

## Git Policy

`stage_plans/` is ignored because it may contain local objectives, private paths, model outputs, runtime diagnostics, and unresolved blockers. The schema, writer, tests, and release evidence are versioned.
