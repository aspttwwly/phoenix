# Phoenix Research Memory Schema v1

Phoenix v0.6 stores research memory in ignored local `research_projects/` folders. Source code and schema documentation are versioned, while project contents remain local runtime data.

## Project Folder

Each project lives under:

```text
research_projects/<project_id>/
```

Files:

- `project.json`: title, question, description, tags, timestamps, and status.
- `hypotheses.jsonl`: open or revised hypotheses.
- `evidence.jsonl`: notes, reports, attachments, model outputs, paths, and metadata.
- `decisions.jsonl`: decisions, rationales, linked evidence, and replaced decisions.
- `failures.jsonl`: weak model outputs, expected behavior, reason, and model.
- `eval_cases.jsonl`: reusable evaluation cases generated from failures.
- `debates.jsonl`: multi-model positions, consensus, disagreement, and recommended experiments.
- `prompt_versions.jsonl`: prompt text, purpose, and metadata.
- `routing_strategies.jsonl`: named model-routing strategies and optional linked prompt versions.
- `routing_evaluations.jsonl`: strategy results against saved evaluation cases.
- `events.jsonl`: chronological project activity.

## Record Principles

- Every record has `schema`, `id`, `project_id`, `kind`, and `created_at`.
- Evidence should remain traceable to a local source path, report path, attachment path, or model-output note.
- Autopilot Patch Loop may automatically add evidence for loop records, manifests, Semantic Gate reviews, verification results, failure samples, and repair Work Orders.
- Autopilot Patch Loop may read relevant failures, eval cases, decisions, hypotheses, and evidence back into proposal, Semantic Gate, and repair prompts.
- Decisions should link evidence IDs when possible.
- If a decision changes, the new decision should set `replaces_decision_id` or explain the change in `rationale`.
- Failed outputs should be convertible into evaluation cases.
- Patch Loop verification failures should be stored both as failure records and reusable eval cases when Research Memory capture is enabled.
- Eval cases can participate in advisory patch-loop regression checks; these checks should flag repeated bad outputs without becoming the only safety gate.
- Debates should preserve participant outputs separately from consensus and disagreement.
- Routing evaluations should reference saved eval case IDs so routing choices can be compared over time.

## Git Policy

`research_projects/` is ignored because it may contain private notes, local files, captured media references, and model outputs.
