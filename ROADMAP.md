# Phoenix Roadmap

Phoenix is evolving from a local multi-model console into a controlled AI research and engineering command center.

## Development Bridge

Codex currently acts as the external implementation bridge while Phoenix is being built. The target state is for Phoenix to orchestrate its own committee members, including local Ollama models, DeepSeek, and future GPT providers after the user supplies an OpenAI API key.

## Version Principles

- Keep local control first: files, prompts, reports, and patches stay auditable.
- Prefer explicit approval before any file write or paid remote API call.
- Treat models as committee members with roles, not as one opaque chatbot.
- Preserve evidence: reports, raw prompts, model outputs, attachments, and patch history.
- Ship in small tagged versions with clear rollback points.

## v0.4 - Reliable Research Workbench

Goal: make Phoenix dependable enough for repeated daily research and code-review work.

Core outcomes:
- Provider and model health checks explain exactly what is broken.
- API-key, network, Ollama, timeout, context-limit, and model-name failures have readable diagnoses.
- Reports and raw traces are easier to find after many runs.
- Settings changes give clear success/failure feedback.
- Patch Lab file/folder review flow is understandable and stable.
- Autopilot can run a single staged cycle and write health, verification, committee, and DeepSeek-gate records.

Acceptance criteria:
- A user can run one command/button to check all configured providers.
- Failed providers show a concrete cause and next action.
- A failed committee run points to the affected provider/model instead of a vague warning.
- The latest reports can be loaded and inspected without hunting through folders.
- A user can click one Autopilot control to produce a dated local evidence bundle.
- No secrets are committed into git.

## v0.5 - Controlled Code Agent

Goal: move from committee review to Codex-like local code changes, with user approval and rollback.

Core outcomes:
- Folder-level code review can produce a consolidated repair plan.
- Patch Proposal generates a unified diff constrained to the selected editable file set.
- Review Proposal uses a second model pass to assess patch risk.
- Apply Patch creates a backup, writes only inside the allowed root, and records touched files.
- Verify runs compile/test/dry-run commands and reports results.
- Rollback restores the pre-patch state.

Acceptance criteria:
- A full local script folder can be reviewed and patched through the GUI.
- Patch application is impossible without explicit approval.
- Patch paths outside the allowed root or selected file set are blocked.
- Verification failure is visible and actionable.
- Rollback restores changed and newly-created files correctly.

## v0.6 - Cognitive R&D System

Goal: make Phoenix useful for learning new domains, forming hypotheses, running experiments, and retaining knowledge.

Core outcomes:
- Research projects track questions, hypotheses, evidence, decisions, and failed attempts.
- Multi-model debate produces consensus, disagreement, and recommended experiments.
- Evaluation sets and failed samples become reusable assets.
- Prompt versions and routing strategies can be compared.
- Images, camera captures, voice notes, scripts, and reports all become first-class research inputs.

Acceptance criteria:
- A user can start a research topic and accumulate evidence across sessions.
- Phoenix can explain why a conclusion changed after new evidence.
- Model routing can be evaluated against saved tasks.
- Failed outputs can be turned into future test cases.

## v0.7 - Multi-Brain Expansion

Goal: make Phoenix a provider-neutral command center where local models, DeepSeek, GPT models, and future specialist providers can collaborate under the same evidence and safety rules.

Core outcomes:
- Provider profiles include capabilities, cost posture, context limits, modality support, and reliability history.
- Routing can choose models by task type, evidence type, budget, and required confidence.
- Official committee acceptance can require specific model families, such as DeepSeek plus one GPT model plus one local model.
- Cross-model disagreements are stored as reusable evaluation cases.

Acceptance criteria:
- A newly configured GPT provider can be health-checked and added to committee routing without code edits.
- Model selection explains why each participant was chosen.
- Remote-call warnings include cost/permission context and exact provider status.
- Provider outages degrade gracefully without hiding which reviewer was missing.

## Near-Term Backlog

- Health Check All for providers and configured model aliases.
- Report index with search and filters.
- Patch Lab session records: proposal, review, approval, apply, verify, rollback.
- Model routing presets for review, debug, patch, vision, and research tasks.
- Cost/remote-call guardrails for API providers.
- Local knowledge notes connected to reports.

## v1.0 - Autonomous R&D Loop

Goal: make Phoenix capable of taking a user-approved objective, decomposing it into staged work, implementing each slice, asking the committee to verify it, committing safe milestones, and preserving rollback paths without losing evidence.

Core outcomes:
- Goals can be recorded as explicit local stage plans with scope, acceptance criteria, and safety limits.
- Autopilot can run staged cycles that connect planning, code changes, local verification, DeepSeek/committee review, release notes, and git checkpoints.
- Committee review is evidence-backed: each pass references changed files, verification output, routing decisions, provider health, and unresolved risks.
- User control remains explicit: destructive filesystem operations, hidden background camera/mic use, and unbounded remote calls remain disallowed.
- GPT/OpenAI-compatible providers can be added as committee members when the user supplies keys, without changing Phoenix code.

Acceptance criteria:
- A v1.0 objective can be represented in local files and advanced through at least one implementation cycle with verification and committee review.
- Autopilot records planned work, completed work, skipped work, and unresolved blockers in versioned docs.
- Release tagging only happens after tests pass and DeepSeek-backed committee acceptance succeeds.
- Rollback points are preserved through git tags and per-slice commits.
- The UI makes the current stage, next action, and blocking condition understandable without reading raw logs.
- Autopilot loop scheduling and stop/resume controls after the one-cycle controller is stable.

## v1.1 - Self-Iteration Practical Layer

Goal: make Phoenix's autonomous loop resilient enough to use Phoenix itself as the first real codebase under review.

Core outcomes:
- Autopilot cycles survive non-critical local record-write failures and surface them as runtime issues.
- Stage-plan and loop-state write failures become readable blockers instead of uncaught crashes.
- Git checkpoint preview shows safe paths, changed paths, rejected private paths, and tag availability without staging or writing.
- Committee review prompts explicitly frame Phoenix as a self-iterating project with configured source files and goals.
- Local tests cover checkpoint preview, no-write preview behavior, runtime error visibility, and self-iteration review-file selection.

Acceptance criteria:
- Local compile and full unittest verification pass.
- Preview Git Checkpoint never stages files.
- Private files such as `committee_config.json` remain blocked from checkpoint paths.
- A cycle with an Autopilot record-write failure still returns a readable result and runtime issue.
- A live DeepSeek gate is run before promoting v1.1 from candidate to released.

## v1.2 - Multi-File Patch Safety Layer

Goal: make project-level script rewrites safer and easier to review before Phoenix applies any local code changes.

Core outcomes:
- Patch Lab produces structured diff analysis for multi-file changes.
- Patch analysis reports file count, additions, deletions, hunks, file status, selected-scope fit, and warnings.
- Private/configuration files are blocked from Patch Lab changes even if they are explicitly selected.
- Risky added lines such as `os.system`, `eval`, `exec`, `shell=True`, recursive deletion, and secret-bearing fields are surfaced before review/apply.
- Patch review prompts include the same structured analysis that the user sees.

Acceptance criteria:
- Multi-file diff analysis is visible during Check Diff and proposal extraction.
- Patch Lab refuses to modify `committee_config.json`, `.env`, `deepseek_api_key.txt`, and related local configuration files.
- Risk warnings do not replace human approval, but they are recorded in patch session events.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v1.2 from candidate to released.

## v1.3 - Patch Manifest Evidence Layer

Goal: make every local code rewrite produce a durable, reviewable patch manifest before review or apply.

Core outcomes:
- Patch Lab writes a structured manifest for each checked patch.
- The manifest records requirement, allowed root, touched files, approval state, apply readiness, risk level, risk reasons, safety check result, and verification plan.
- Check Diff, Review Proposal, and Apply Patch all share the same manifest evidence path.
- Committee patch review receives the manifest alongside the diff.
- Patch sessions keep both JSON and Markdown manifest files for later audit.

Acceptance criteria:
- A user can inspect a patch manifest without applying the patch.
- A patch cannot be marked apply-ready without both a passing check and explicit approval.
- Blocked/private-file changes are represented as high-risk manifests.
- Python file patches include a compile verification suggestion unless a custom verify command is supplied.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v1.3 from candidate to released.

## v1.4 - Release Integrity Preflight Layer

Goal: make every release gate prove that the candidate implementation is already committed before Phoenix can create an official tag.

Core outcomes:
- Release preflight is a reusable module shared by GUI and release scripts.
- Preflight checks target version format, draft release files, existing tags, HEAD/tag status, and release-relevant dirty paths.
- Local-only configuration files and runtime evidence folders are visible as warnings instead of release blockers.
- Autopilot UI includes a `Release Preflight` button and blocks `Run Release Gate` when preflight fails.
- `release_gate.py` refuses to run live DeepSeek release promotion when candidate code or docs are still uncommitted.

Acceptance criteria:
- A release cannot be tagged while release-relevant implementation files are dirty or untracked.
- Missing draft release files block the release gate before any live DeepSeek call.
- Existing tags block duplicate release attempts and show whether the tag points at HEAD.
- `committee_config.json` remains ignored as local-only state.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v1.4 from candidate to released.

## v1.5 - Candidate Commit Automation Layer

Goal: make Phoenix able to commit release candidates through a reusable local workflow before DeepSeek release gates run.

Core outcomes:
- Candidate commits are handled by a generic `candidate_commit.py <version>` runner.
- Candidate commit runs local compile and unittest verification before staging files.
- Only release-relevant dirty files are staged; local-only config and runtime evidence stay out of git.
- Autopilot UI includes a `Commit Candidate` button.
- Version-specific candidate BAT files become thin wrappers around the generic runner.

Acceptance criteria:
- Phoenix can commit a candidate implementation without a version-specific hardcoded file list.
- Dirty `committee_config.json` remains uncommitted during candidate commit.
- Candidate commit blocks when draft docs are missing, the target tag exists, verification fails, or no candidate files are dirty.
- After candidate commit, Release Preflight can become READY for the same version.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v1.5 from candidate to released.

## v1.6 - Autopilot Patch Work Order Layer

Goal: connect the autonomous stage-plan layer to Patch Lab by turning the current objective into a local, auditable patch work order before any model-generated diff is applied.

Core outcomes:
- Autopilot can create a Patch Work Order from the current target version, active stage, stage-plan state, next action, blockers, and self-iteration files.
- Work orders are written as JSON and Markdown under ignored local `patch_sessions/work_orders/`.
- Work orders include requirement, editable paths, rejected/private paths, acceptance criteria, safety limits, and the expected Plan -> Patch Proposal -> Review -> Approve -> Apply -> Verify -> Rollback workflow.
- Runtime/private paths such as `committee_config.json`, `deepseek_api_key.txt`, `runs/`, `stage_plans/`, and `patch_sessions/` are excluded from editable paths.
- Autopilot UI includes a `Create Patch Work Order` button and records the work order as stage-plan progress.

Acceptance criteria:
- Creating a work order does not call remote models and does not apply patches.
- Safe editable files are listed in the work order; private/runtime paths are rejected with reasons.
- Stage Plan Status shows the latest patch work order when one has been created.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v1.6 from candidate to released.

## v1.7 - Work Order Driven Patch Proposal Layer

Goal: let a Patch Work Order directly drive Patch Lab so Phoenix can move from staged objective to model-generated patch draft without manually retyping scope, requirements, or editable files.

Core outcomes:
- Patch Lab can load the latest local Patch Work Order into its allowed root, target file list, and requirement box.
- Loading a work order is read-only and does not call remote models or apply patches.
- Patch Lab can generate a patch proposal from the latest work order through the existing controlled proposal flow.
- Patch proposal sessions record the source work order id, target version, active stage, selected models, and editable paths.
- Work-order-driven proposals still require Check Diff, Manifest, Review, explicit approval, Apply, Verify, and Rollback.

Acceptance criteria:
- A latest work order with safe editable paths can fill Patch Lab fields in one click.
- A work order with no safe editable paths is blocked with a readable error.
- Generated proposal prompts include the work order context and selected editable scope.
- Session evidence makes it clear which work order produced a proposal.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v1.7 from candidate to released.

## v1.8 - Work Order Patch Pipeline Layer

Goal: make work-order-generated patch drafts move through a visible Review -> Manifest -> Approve -> Apply -> Verify pipeline with durable evidence at each step.

Core outcomes:
- Patch sessions write a `patch_pipeline.json` and Markdown summary alongside the patch manifest.
- The pipeline records Check Diff, Patch Manifest, Review, Approval, Apply Patch, Verify, and Rollback stage status.
- Patch Lab includes `Work Order Review Pipeline` to turn an existing work-order diff into manifest + review evidence.
- Patch Lab includes `Apply + Verify Approved` to apply only explicitly approved work-order patches and immediately run verification.
- Pipeline evidence records work order id, target version, active stage, manifest summary, apply result, verify result, and next action.

Acceptance criteria:
- Work-order review pipeline refuses to run without an active Work Order and a patch proposal.
- Blocked diffs produce manifest and pipeline evidence but do not request review or apply.
- Apply + Verify refuses to run without explicit approval.
- After apply, verification status is recorded in the pipeline.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v1.8 from candidate to released.

## v1.9 - Verification Failure Repair Loop Layer

Goal: turn failed verification into a reusable failure sample and a repair Work Order that can request a minimal follow-up diff.

Core outcomes:
- Failed Patch Lab verification writes `verification_failure.json` and Markdown evidence into the patch session.
- Failure samples record verification command, stdout, stderr, touched files, work order context, manifest context, pipeline context, and apply result.
- Phoenix builds a repair Work Order from the failed verification and publishes it as the latest work order.
- Patch Lab includes `Generate Repair Diff` to load the repair Work Order and ask patch models for a minimal fix diff.
- Apply + Verify surfaces the repair loop evidence when verification fails instead of hiding it behind the final pipeline status.

Acceptance criteria:
- Verify success does not create a repair Work Order.
- Verify failure creates a local failure sample and repair Work Order without applying any new patch.
- Repair Work Orders preserve the original editable scope and reject private/runtime files.
- Generate Repair Diff refuses to run if the latest work order is not a verification repair work order.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v1.9 from candidate to released.

## v2.0 - Autopilot Patch/Repair Loop Slice

Goal: let Autopilot run a bounded patch proposal, manifest, apply, verify, and repair loop while preserving explicit safety stops.

Core outcomes:
- Autopilot can generate or accept a diff from the latest Patch Work Order.
- Patch-loop sessions write proposal, manifest, pipeline, verification failure, and repair Work Order evidence under ignored local `patch_sessions/`.
- Default behavior stops before apply unless controlled apply is explicitly enabled and approval rules allow it.
- Verification failure creates a repair Work Order for the next iteration.

Acceptance criteria:
- Patch-loop proposal mode writes evidence and leaves files unchanged.
- Controlled apply can verify a patch when approval settings permit it.
- Verification failure writes a reusable failure sample and repair Work Order.
- Runtime patch-loop records remain outside release commits.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v2.0 from candidate to released.

## v2.1 - Semantic Review Gate Slice

Goal: require a second-model semantic approval before Autopilot controlled apply can write files.

Core outcomes:
- Autopilot runs a semantic review before controlled apply when configured.
- Review output is parsed from explicit `VERDICT: APPROVE`, `VERDICT: BLOCK`, or `VERDICT: NEEDS_CHANGES` lines.
- Missing models, dry-run review, API failure, missing verdict, `BLOCK`, and `NEEDS_CHANGES` block apply when the gate is required.
- Semantic review evidence is persisted in each patch session.

Acceptance criteria:
- A blocking semantic verdict prevents file writes.
- An approving live verdict allows the existing controlled apply and verify path to continue.
- Patch-loop records show semantic review status, verdict, models, and blockers.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v2.1 from candidate to released.

## v2.2 - Semantic Gate Visualization Slice

Goal: make the second-model Semantic Gate visible in the Autopilot GUI so users can inspect why a patch was allowed or blocked.

Core outcomes:
- Autopilot includes an always-visible Semantic Gate panel beside patch-loop controls.
- The panel shows the latest verdict, rationale, review model aliases, evidence files, loop/session identifiers, and whether the gate blocked apply.
- The panel refreshes after an Autopilot patch loop and can restore the latest ignored local patch-loop record on reload.
- Patch-loop records include machine-readable `apply_blocked`, `report_path`, and evidence file mappings for semantic reviews.
- Opening Semantic Gate evidence loads the persisted Markdown/JSON review into the Autopilot status area.

Acceptance criteria:
- A blocking semantic review is shown as apply-blocking in the GUI.
- An approving semantic review is shown as non-blocking.
- Waiting-for-approval loops show the Semantic Gate as not evaluated rather than silently blank.
- Evidence file paths are visible without committing `runs/` or `patch_sessions/`.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v2.2 from candidate to released.

## v2.3 - Automatic Repair Retry Slice

Goal: let Autopilot recover from a failed verification by automatically attempting a bounded repair diff while preserving semantic review and apply safety.

Core outcomes:
- Patch-loop config includes `patch_loop_auto_repair` and `patch_loop_max_repair_attempts`.
- After verification failure, Phoenix writes the failure sample and repair Work Order, then continues automatically only when repair is enabled and limits allow it.
- Automatic repair attempts run the full safety path again: repair diff generation, manifest, Semantic Gate, controlled apply, and verification.
- Patch-loop records show initial vs repair iterations, repair attempt numbers, retry decisions, and limit reasons.
- The Autopilot GUI exposes auto-repair enablement and repair-attempt limits.

Acceptance criteria:
- A failed first verify can automatically proceed to a repair diff and reach verified status.
- Repair attempts never exceed `patch_loop_max_repair_attempts` or total patch-loop iteration limits.
- Semantic review remains required before every repair apply when configured.
- Disabled or exhausted auto repair stops with a repair Work Order instead of silently continuing.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v2.3 from candidate to released.

## v2.4 - Work Order Queue Slice

Goal: let Phoenix manage multiple Patch Work Orders as an ordered task queue with visible task state, blockers, and evidence chains.

Core outcomes:
- Patch Plan storage can build, write, read, and summarize `phoenix_work_order_queue_v1` queue records.
- Each queued task records position, status, Work Order identity, blockers, timestamps, and evidence chain entries.
- Autopilot can publish each queued Work Order as latest and run the existing patch loop for it.
- Queue execution stops on the first blocked task and preserves remaining queued tasks.
- GUI controls can create and run the latest Work Order Queue, and Action Queue surfaces queue blockers.

Acceptance criteria:
- Multiple Work Orders can be queued in order.
- Completed tasks retain their Work Order and patch-loop evidence links.
- Blocked tasks retain blocker text and stop later tasks from running.
- Queue files stay under ignored local `patch_sessions/`.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v2.4 from candidate to released.

## v2.5 - Research Memory Bridge Slice

Goal: connect Autopilot Patch Loop outcomes to Phoenix Research Memory so failed samples, decisions, evidence, and hypotheses are retained as reusable local knowledge.

Core outcomes:
- Patch Loop runs automatically create or reuse a local Research Memory project for the target version.
- Patch-loop records, manifests, Semantic Gate reviews, verification results, failure samples, and repair Work Orders are stored as research evidence.
- Failed verification attempts become Research Memory failure records and reusable eval cases.
- Each Patch Loop run records a follow-up hypothesis and decision linked to the captured evidence.
- Research Memory writes are non-blocking and surface errors in the patch-loop result instead of failing the patch loop.

Acceptance criteria:
- A verification failure creates research evidence, a failure record, an eval case, a hypothesis, and a decision.
- A verified patch-loop result records the decision to accept the loop evidence.
- Patch Loop JSON/Markdown summaries expose the Research Memory project and record count.
- Research Memory artifacts stay under ignored local `research_projects/`.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v2.5 from candidate to released.

## v2.6 - Closed Learning Loop Slice

Goal: make Phoenix use its accumulated Research Memory during patch generation, semantic review, repair, and verification instead of only recording outcomes after the fact.

Core outcomes:
- Patch Loop retrieves relevant Research Memory records for the target version before each iteration.
- Patch proposal, Semantic Gate, and repair prompts include matching failures, eval cases, decisions, hypotheses, and evidence.
- Memory hits are written into patch-loop records and stage-plan progress.
- Patch Loop runs advisory eval regression against relevant Research Memory eval cases after verification.
- Eval regression flags repeated bad outputs while staying non-blocking by default.

Acceptance criteria:
- A Work Order with matching Research Memory records includes them in generated patch and Semantic Gate prompts.
- A saved eval case can flag a repeated bad output after an otherwise passing verification.
- Patch Loop JSON/Markdown summaries show memory hit counts and eval regression results.
- Research Memory lookup/eval errors do not bypass existing apply safety gates.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v2.6 from candidate to released.

## v2.7 - Queue Recovery Slice

Goal: make the Work Order Queue recoverable after a blocked task so users can retry, skip, or resume queued work without rebuilding queue state.

Core outcomes:
- Queue tasks track attempts, retry counts, last attempt time, recovery action, skip reason, blockers, memory summaries, eval regression summaries, and evidence chains.
- Blocked tasks can be marked retry-ready and run again through the existing patch loop.
- Blocked tasks can be skipped with a recorded reason so later queued tasks can continue.
- Resume only runs queued tasks that are pending or retry-ready and preserves completed, blocked, and skipped history.
- GUI controls expose resume, retry, and skip actions from Autopilot, and the Action Queue shows recovery details.

Acceptance criteria:
- A blocked queue task can be retried and then completed while preserving both attempts.
- A blocked queue task can be skipped and later tasks can resume.
- Queue evidence includes task attempts, retry/skip decisions, Research Memory summaries, and eval-regression summaries when present.
- Recovery actions do not bypass existing manifest, approval, Semantic Gate, controlled apply, or verification requirements.
- Queue files stay under ignored local `patch_sessions/`.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v2.7 from candidate to released.

## v2.8 - Autonomy Closure Slice

Goal: merge the autonomy hardening and memory/evidence reliability work into one larger release so Phoenix can self-assess queued work, expose release-relevant evidence, and keep repeated memory records from overwhelming patch prompts.

Core outcomes:
- Work Order Queue runs, recovery actions, and manual dossier generation produce `phoenix_work_order_queue_dossier_v1` JSON/Markdown evidence.
- Queue dossiers summarize readiness, completion percentage, settled percentage, status counts, blockers, recovery recommendations, skipped tasks, memory summaries, eval-regression summaries, and flattened evidence links.
- GUI exposes a `Generate Queue Dossier` action and Action Queue shows readiness/completion/evidence details for the latest queue.
- Patch Loop Research Memory lookup deduplicates repeated failure/eval/decision/hypothesis/evidence records before prompt injection.
- Memory-context summaries expose deduped record counts for later reliability review.

Acceptance criteria:
- A queue with completed and blocked tasks produces a blocked dossier with the correct completion percentage and recovery recommendation.
- A queue run automatically writes dossier files next to queue evidence.
- Duplicate Research Memory records appear only once in Patch Loop memory prompts.
- Queue dossier generation does not apply patches or bypass manifest, approval, Semantic Gate, controlled apply, verification, or release preflight.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v2.8 from candidate to released.

## v2.9 - Acceptance Closure Slice

Goal: finish the scoped 100% closure pass by adding an autonomy acceptance dossier that audits the completed Phoenix self-iteration capabilities and separates them from explicitly deferred GPT provider integration.

Core outcomes:
- Release tooling can build and write `phoenix_autonomy_acceptance_dossier_v1` JSON/Markdown reports.
- The dossier checks a capability matrix for Patch Work Orders, Patch/Repair Loop, Semantic Gate, Work Order Queue, Queue Recovery, Queue Dossier, Research Memory capture/feed/deduping, candidate commit automation, release gate automation, and the acceptance dossier itself.
- The dossier includes release evidence state, tag state, preflight state, warnings, blockers, completion percentage, and next action.
- Autopilot exposes `generate_autonomy_acceptance_dossier`, and the GUI has a `Generate Acceptance Dossier` control.
- The dossier scope explicitly states that GPT provider integration is deferred and not counted against local-first Phoenix autonomy closure.

Acceptance criteria:
- A complete capability matrix reports 100% scoped completion.
- Missing capability tokens become dossier blockers.
- Dossier JSON/Markdown files are written under `docs/autopilot/acceptance/` only when explicitly generated.
- Acceptance dossier generation does not apply patches, stage git files, create commits, create tags, or bypass release preflight.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v2.9 from candidate to released.

## v3.0 - Web Command Center Slice

Goal: make Phoenix feel like a modern local operating surface by adding a Python-backed Web UI with React panels and a Canvas evidence graph while preserving the v2.9 rollback point and the Tkinter GUI.

Core outcomes:
- `phoenix_web.py` serves local API endpoints and static Web UI assets without requiring a separate backend dependency.
- `webui/` renders release anchors, Autopilot configuration, Work Order queue state, Semantic Gate verdicts, Research Memory counts, evidence files, movable/resizable dashboard cards with persisted layout, model-list slider navigation, and an evidence-chain graph.
- The Canvas graph connects repository state, stage plan, Work Order queue, Semantic Gate, Research Memory, acceptance dossier, and release evidence into one visible flow with automatic layout plus temporary node dragging for local inspection.
- The graph viewport supports horizontal scrolling, vertical scrolling, zoom in/out, fit-to-view, selected-node focus, and reset-layout controls.
- The Web UI can run safe release preflight, acceptance-dossier generation, and queue-dossier generation actions.
- Evidence viewing is constrained to approved local evidence locations and blocks secrets, config files, virtualenvs, `node_modules/`, `.git`, and paths outside the Phoenix root.
- The Tkinter GUI remains available through `start_phoenix.bat`; the Web UI starts through `start_phoenix_web.bat`.

Acceptance criteria:
- Double-clicking `start_phoenix_web.bat` starts the local Web UI at `http://127.0.0.1:8765/`.
- The Web UI loads successfully when no runtime `patch_sessions/` or `research_projects/` folders exist.
- Main dashboard cards can be moved with handles and resized by dragging their lower-right corner without blanking the Canvas graph.
- Dashboard card positions/sizes and graph view state are restored after browser refresh or restarting Phoenix Web.
- Evidence Graph nodes can be dragged, zoomed, focused, reset, and inspected through horizontal/vertical scrollbars.
- Long multi-model configurations can be browsed from the Models card with a slider and scrollable list.
- A patch-loop Semantic Gate record appears in the Web UI with verdict, reason, models, apply-block state, and evidence links.
- The evidence viewer serves release/evidence files and refuses to expose local config or API-key files.
- Local compile and full unittest verification pass.
- A live DeepSeek gate is run before promoting v3.0 from candidate to released.
