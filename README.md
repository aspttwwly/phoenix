# Phoenix

Local-first multi-model control center for routing tasks to Ollama models and remote OpenAI-compatible providers.

Current state: v2.9.8 is the latest official Patch Engine rollback milestone. Phoenix now has DeepSeek-gated release evidence, checkpoint preview, Patch Lab safety analysis, patch manifests, patch pipelines, verification failure repair loops, release preflight, candidate commit automation, Autopilot patch work orders, Patch Lab work-order loading, GUI release controls, the first bounded Autopilot patch/repair loop, an apply-time semantic review gate, GUI visibility into Semantic Gate verdicts, bounded automatic repair attempts, a queued Work Order execution layer with task status, blockers, evidence chains, retry/skip/resume recovery controls, queue-level dossiers for completion/blocker/evidence review, automatic Research Memory capture for Patch Loop evidence, failures, hypotheses, and decisions, Research Memory lookup/eval regression for closed-loop patch learning, memory deduping to keep repeated failure samples from flooding prompts, a scoped autonomy acceptance dossier for final closure review, and staged multi-file Patch Engine task queues. The v2.9.9 candidate hardens Patch Lab's visible repair path and right-side control scrolling after live acceptance feedback.

## Start

Double-click:

```text
start_phoenix.bat
```

Or run:

```powershell
python model_committee_gui.py
```

## Release Gate

Use the Phoenix GUI from `Autopilot`: set `Target version`, then run `Commit Candidate` and `Run Release Gate`.

The same flow is available from PowerShell:

```powershell
python candidate_commit.py v2.4
python release_gate.py v2.4
```

Version-specific BAT wrappers were removed after v2.4 because the generic runners and GUI controls cover the maintained release path. The historical v1.1 release gate remains available as `python release_v1_1_gate.py`.

## What Phoenix Does

- Configure local Ollama models and remote API providers.
- Assign each model roles, focus tags, and human-editable guidance.
- Inspect provider/model capability profiles and routing explanations.
- Ask Command Chat to recommend models for the current task and attachments.
- Run dry-run or live committee reviews from Command Chat.
- Generate a standard `task_plan.json` from live Command Chat reports, resolve short decision prompts, and confirm the plan before Patch Lab execution.
- Attach files, folders, images, camera captures, or voice recordings as context.
- Preview camera frames before attaching them.
- Route image attachments toward vision-capable models.
- Save Command Chat sessions to local Markdown and JSONL history.
- Keep research projects with hypotheses, evidence, decisions, failed samples, and reusable evaluation cases.
- Control context budgets from the Settings page.
- Inspect reports, raw prompts, model outputs, and trace files.
- Use Patch Lab for controlled script rewrites: plan, structured Patch Engine JSON or diff proposal, review, approve, apply, verify, and rollback.
- Load confirmed task plans into Patch Lab so execution is gated by stage ownership, unresolved-conflict checks, validation requirements, git state, and provider health.
- Repair a locally blocked diff from the visible `Repair Current Diff` control without bypassing check/review/apply gates.
- Ignore Patch Engine JSON examples from a report's Task prompt when materializing structured committee outputs.
- Inspect structured patch safety analysis before applying multi-file diffs.
- Write a Patch Manifest before review or apply, including approval state, apply readiness, risk reasons, touched files, and verification plan.
- Load the latest Patch Work Order into Patch Lab and generate a controlled patch proposal from it.
- Write Patch Pipeline evidence that tracks review, approval, apply, verify, rollback, and next action for a work-order diff.
- Capture failed verification as a reusable failure sample and repair Work Order, then request a repair diff.
- Run a bounded Autopilot patch/repair loop that can generate or accept a diff, write manifest/pipeline evidence, wait for approval by default, and create repair Work Orders after verification failure.
- Require a second-model semantic review gate before Autopilot controlled apply can write files.
- Show the latest Autopilot Semantic Gate verdict, reason, review models, evidence files, and whether the gate blocked apply.
- Automatically retry a verification failure with a bounded repair diff -> semantic review -> apply -> verify attempt when configured.
- Queue multiple Patch Work Orders and execute them with per-task status, blockers, and evidence chains.
- Recover blocked Work Order Queue tasks by retrying, skipping, or resuming while preserving attempts, retry counts, skip reasons, memory summaries, eval summaries, and evidence links.
- Generate Work Order Queue dossiers with readiness, completion percentage, blockers, recovery recommendations, Research Memory summaries, eval-regression summaries, and flattened evidence links.
- Record Patch Loop evidence, failed verification samples, repair decisions, and follow-up hypotheses into ignored local Research Memory projects.
- Feed relevant Research Memory failures, eval cases, decisions, hypotheses, and evidence back into Patch Loop proposal, Semantic Gate, and repair prompts.
- Deduplicate repeated Research Memory hits before adding them to Patch Loop prompts.
- Run non-blocking Research Memory eval regression after Patch Loop verification to flag repeated bad outputs.
- Generate a scoped Autonomy Acceptance Dossier that checks closure capabilities, release evidence, tag state, and remaining blockers while explicitly deferring GPT provider integration.
- Use Autopilot to run staged provider-health, verification, committee-review, and DeepSeek-gate cycles.
- Preview release readiness before running a live release gate.
- Commit release candidates from Autopilot after local verification.
- Create local Patch Lab work orders from Autopilot stage plans before generating diffs.
- Start, stop, and resume the Autopilot loop with local loop-state evidence.
- Create controlled git checkpoints and tags only when explicit git controls and safe paths are configured.
- Preview controlled git checkpoints before any staging, commit, or tag operation.
- Keep Autopilot cycles readable when provider-health history, stage-plan records, loop state, or Autopilot evidence writes fail.
- Ask committee gates to evaluate Phoenix as a self-iterating codebase, using explicit self-iteration goals and review files.
- Use Provider Health Check to diagnose API-key, endpoint, timeout, Ollama, quota, and model-list failures.
- Accumulate ignored local provider-health history for future reliability-aware routing.
- Follow `ROADMAP.md` for staged goals and acceptance criteria.

## Autonomous Iteration

Phoenix now keeps a local development protocol for staged self-improvement:

- `AUTONOMOUS_PROTOCOL.md` defines the Codex + committee + DeepSeek development loop.
- `VERSION_LOG.md` records milestones, candidate work, verification, and review status.
- `docs/releases/`, `docs/verification/`, and `docs/committee_reviews/` keep release evidence.

Codex is currently the development-phase implementation bridge. After an OpenAI/GPT provider key is configured, GPT models can join Phoenix as regular committee members alongside DeepSeek and local models.

## Safety Boundaries

- Patch Lab only applies a unified diff after explicit approval.
- Patch application is restricted to the selected allowed root.
- Patch application is restricted to the selected editable file set.
- Patch paths must be relative to the allowed root and pass `git apply --check`.
- Patch Lab diff repair remains proposal-only: repaired diffs still must pass local check, review, approval, apply, verify, and rollback gates.
- Python function-level rewrites can use `phoenix_function_patch_v1`; Phoenix materializes those edits locally into a unified diff before the normal check, review, apply, and verify gates.
- Single-line and small exact block edits can use `phoenix_structured_edit_v1`; Phoenix requires exact target or anchor text, disambiguates repeated matches with 1-based `occurrence`, and materializes a local unified diff before the same gates.
- JSON/YAML configuration changes can use `phoenix_config_edit_v1`; Phoenix parses the document, applies explicit `set`, `delete`, or `append` path edits, re-parses the result, and materializes a local unified diff before the same gates.
- Plain text document section/block changes can use `phoenix_text_block_edit_v1`; Phoenix can replace Markdown heading sections, marker-delimited blocks, or exact text blocks and materializes a local unified diff before the same gates.
- Generated large files and complete rewrites can use `phoenix_whole_file_replace_v1`; Phoenix validates generated Python/JSON/YAML content when applicable and materializes a local unified diff before the same gates.
- Multi-file refactors can use `phoenix_patch_task_queue_v1`; Phoenix materializes each stage in a temporary workspace, applies each stage there after `git apply --check`, and emits one final local unified diff before the same gates.
- Patch Engine routing records structured materialization attempts separately from direct diff fallback so failed schemas are visible without blocking non-structured patch proposals.
- When parsing a full Phoenix committee report, structured Patch Engine candidate extraction is limited to the latest `## Committee Outputs` so nested-plan and prompt examples are not treated as real patches.
- Patch Engine materialization evidence is written into the current ignored `patch_sessions/` folder as JSON and Markdown for review and future repair learning.
- Patch Lab records plan, check, review, apply, verify, and rollback events in ignored local `patch_sessions/` folders.
- Task-plan driven Patch Lab runs append proposal/apply/verify evidence to ignored local `task_plans/` records and never overwrite prior evidence.
- Patch Lab writes JSON and Markdown patch manifests into ignored local `patch_sessions/` folders.
- Patch Lab writes JSON and Markdown patch pipelines into ignored local `patch_sessions/` folders.
- Patch Lab writes JSON and Markdown verification failure samples into ignored local `patch_sessions/` folders.
- Autopilot patch work orders are written into ignored local `patch_sessions/work_orders/` folders and do not apply patches.
- Autopilot patch/repair loop records are written into ignored local `patch_sessions/autopilot_loops/` folders.
- Patch Loop Research Memory records are written into ignored local `research_projects/` folders.
- Patch Loop memory lookup and eval regression are advisory by default; patch writes remain governed by manifest, approval, Semantic Gate, and verification controls.
- Autopilot patch/repair loop waits for approval by default and only applies when controlled apply is explicitly enabled and approval gating is disabled.
- Autopilot controlled apply requires a semantic review verdict of `APPROVE` when `Require semantic review` is enabled.
- Loading a Patch Work Order into Patch Lab is read-only; generating a proposal still does not apply the patch.
- Work-order Apply + Verify still requires the `Approve patch` checkbox before any file write.
- Release Gate refuses to tag a release when release-relevant candidate files are still uncommitted.
- Candidate Commit stages only release-relevant files and leaves local config/runtime evidence out of git.
- Managed folders such as `.git`, `runs/`, `captures/`, `chat_sessions/`, and `.model_committee_backups/` are blocked from patch edits.
- A backup is created before patch application and can be rolled back.
- Camera capture and voice recording are started only by explicit button clicks; they do not run in the background.

## Controlled Code Rewrite Flow

1. Open `Patch Lab`.
2. Set `Allowed root` to the code directory Phoenix may modify.
3. Select one or more `Target files / folders`, or click `Use Root` to review the whole allowed root.
4. Describe the bug, change request, or codebase review objective in `Requirement`.
5. Click `Plan`, review the controller plan, then click `Start`.
6. Inspect the generated `Patch Diff`; Phoenix may have materialized it from `phoenix_patch_task_queue_v1` staged refactors, `phoenix_function_patch_v1` function JSON, `phoenix_config_edit_v1` JSON/YAML parser edits, `phoenix_text_block_edit_v1` document section/block edits, `phoenix_whole_file_replace_v1` whole-file payloads, or `phoenix_structured_edit_v1` exact text/block JSON.
7. Click `Check Current Diff` if needed. If it is blocked, use `Repair Current Diff` or edit the diff manually, then check again.
8. Click `Review Current Diff`.
9. Approve only after reading the diff, manifest, and review.
10. Click `Apply`, which runs automatic verification.
11. Use `Rollback` if the result is not acceptable.

Folder targets are expanded into supported text/code files using the current Settings context budget. A generated patch is only accepted when every touched file is inside the selected editable file set.

When Autopilot has created a Patch Work Order, open `Patch Lab` and click `Load Work Order` to fill the allowed root, target files, and requirement. Click `Generate From Work Order` when you want the patch models to produce a diff proposal from that work order. After a diff exists, click `Work Order Review Pipeline` to write manifest/pipeline evidence and request review. Use `Apply + Verify Approved` only after reading the review and checking `Approve patch`. If verification fails, Phoenix writes a failure sample and repair Work Order; click `Generate Repair Diff` to ask the patch models for a minimal follow-up fix.

From `Autopilot`, enable `Patch loop enabled` and click `Run Patch/Repair Loop` to let Phoenix run this same flow as a bounded loop. The default loop stops at `waiting_for_approval`; controlled file writes require explicit patch-loop settings plus a semantic review `APPROVE` verdict when the review gate is enabled.

## API Keys

Do not commit API keys.

`committee_config.json` keeps provider structure but should leave `api_key` blank for remote providers. Prefer environment variables such as:

```powershell
$env:DEEPSEEK_API_KEY = "your-key"
```

For persistent local secrets, use an ignored file such as `.env` or `committee_config.local.json`.

## Main Files

- `model_committee.py`: core runner and OpenAI-compatible provider client.
- `model_committee_gui.py`: Tkinter command center.
- `model_committee_mcp.py`: MCP-facing helpers.
- `model_committee_patch.py`: controlled patch apply, verify, and rollback helpers.
- `model_committee_patch_engine.py`: Patch Engine router and materializers for structured local edit payloads.
- `model_committee_patch_engine_files.py`: whole-file replacement materializer for generated large files and complete rewrites.
- `model_committee_patch_engine_queue.py`: staged task queue materializer for multi-file Patch Engine refactors.
- `model_committee_patch_engine_evidence.py`: Patch Engine materialization evidence writer for patch sessions.
- `phoenix_autopilot.py`: staged Autopilot controller for health checks, verification, committee review, and records.
- `phoenix_patch_plan.py`: local Patch Work Order store connecting stage plans to Patch Lab.
- `candidate_commit.py`: generic candidate implementation verification and commit runner.
- `release_gate.py`: generic live DeepSeek release gate and documentation promotion runner for v1.2 and later.
- `release_v1_1_gate.py`: v1.1 live DeepSeek release gate and promotion runner.
- `phoenix_research.py`: local research memory store for projects, evidence, decisions, failures, and eval cases.
- `autopilot_config.json`: local Autopilot stage, target, model, and gate configuration.
- `assets/`: Phoenix logo artwork used by the GUI.
- `ROADMAP.md`: staged Phoenix development goals and acceptance criteria.
- `AUTONOMOUS_PROTOCOL.md`: autonomous development and acceptance contract.
- `VERSION_LOG.md`: milestone and candidate history.
- `docs/`: release notes, Autopilot records, verification records, and committee review records.
- `docs/schemas/research_memory_v1.md`: local research memory schema.
- `committee_config.json`: active model/provider/role/tag configuration.
- `committee_config.example.json`: example configuration.

## Notes

Run reports are written to `runs/`, which is ignored by Git.
Command Chat records are written to `chat_sessions/`, which is ignored by Git.
