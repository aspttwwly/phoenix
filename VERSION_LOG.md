# Phoenix Version Log

> 目录整理说明（2026-10-27）：v2.9.8 之前的历史文档已按原路径收纳进 `.model_committee_backups/cleanup_20261027_185001/` 的可恢复档案。下表保留当时的证据路径，历史查询可按归档清单恢复；v2.9.8、v2.9.9 与 P0–P3 当前验证材料保持原位。

Phoenix versions are recorded as auditable rollback points. Official milestone tags should only be created after local verification and committee acceptance.

| Version | Status | Date | Git Tag | Summary | Verification | Committee Review |
| --- | --- | --- | --- | --- | --- | --- |
| v0.1 | Released | 2026-06-19 | `v0.1` | Initial local multi-model console and committee workflow. | Local smoke checks during build. | Manual user review. |
| v0.2 | Released | 2026-06-19 | `v0.2` | Added media attachments, camera/voice entry points, chat records, Phoenix branding, and safer UI flows. | Local compile checks and GUI smoke checks. | Manual user review. |
| v0.3 | Released | 2026-06-20 | `v0.3` | Added controlled script rewrite workflow, Patch Lab safety gates, provider/model role refinement, and broader engineering framing. | `python -m py_compile model_committee.py model_committee_gui.py model_committee_patch.py` | User accepted current state as v0.3. |
| v0.4 | Released | 2026-06-20 | `v0.4` | Reliable Research Workbench: provider health diagnostics, report indexing, explicit warning details, autonomous iteration records, and one-cycle Autopilot controller. | `docs/verification/v0.4.md` | `docs/committee_reviews/v0.4.md` |
| v0.5 | Released | 2026-06-20 | `v0.5` | Controlled Code Agent: folder review, patch proposal, proposal review, approval, apply, verify, rollback, editable-file enforcement, and patch session records. | `docs/verification/v0.5.md` | `docs/committee_reviews/v0.5.md` |
| v0.6 | Released | 2026-06-20 | `v0.6` | Cognitive R&D System: research projects, hypotheses, evidence, decisions, failed attempts, evaluation assets, prompt versions, routing comparisons, and debate records. | `docs/verification/v0.6.md` | `docs/committee_reviews/v0.6.md` |
| v0.7 | Released | 2026-06-20 | `v0.7` | Multi-Brain Expansion: provider-neutral profiles, capability/cost/context/modality metadata, routing explanations, reliability history, model recommendations, and graceful degradation. | `docs/verification/v0.7.md` | `docs/committee_reviews/v0.7.md` |
| v1.0 | Released | 2026-06-20 | `v1.0` | Autonomous R&D Loop: local stage plans, staged Autopilot cycles, DeepSeek-gated verification, stop/resume controls, controlled git checkpoints/tags, release records, rollback-safe versioning, and user-controlled autonomy. | `docs/verification/v1.0.md` | `docs/committee_reviews/v1.0-final.md` |
| v1.1 | Released | 2026-06-20 | `v1.1` | Self-Iteration Practical Layer: no-write git checkpoint preview, Autopilot runtime-error visibility, resilient local record/loop/stage-plan writes, and explicit Phoenix self-review context. | `docs/verification/v1.1.md` | `docs/committee_reviews/v1.1-final.md` |
| v1.2 | Released | 2026-06-20 | `v1.2` | Multi-File Patch Safety Layer: structured diff analysis, private-config blocking, risky-line warnings, and model-visible patch safety evidence. | `docs/verification/v1.2.md` | `docs/committee_reviews/v1.2-final.md` |
| v1.3 | Released | 2026-06-20 | `v1.3` | Patch Manifest Evidence Layer: durable patch manifests with approval state, apply readiness, risk reasons, verification plan, and committee-visible evidence. | `docs/verification/v1.3.md` | `docs/committee_reviews/v1.3-final.md` |
| v1.4 | Released | 2026-06-20 | `v1.4` | Release Integrity Preflight Layer: GUI and release-gate preflight for committed candidate code, draft docs, tag availability, and complete rollback points. | `docs/verification/v1.4.md` | `docs/committee_reviews/v1.4-final.md` |
| v1.5 | Released | 2026-06-20 | `v1.5` | Candidate Commit Automation Layer: generic candidate commit runner, GUI commit button, verification-first staging, and local-only config exclusion. | `docs/verification/v1.5.md` | `docs/committee_reviews/v1.5-final.md` |
| v1.6 | Released | 2026-06-20 | `v1.6` | Autopilot Patch Work Order Layer: stage-plan objectives become local Patch Lab work orders with editable paths, rejected private paths, acceptance criteria, and safety workflow. | `docs/verification/v1.6.md` | `docs/committee_reviews/v1.6-final.md` |
| v1.7 | Released | 2026-06-20 | `v1.7` | Work Order Driven Patch Proposal Layer: Patch Lab can load the latest work order and generate a controlled patch proposal with session evidence linking back to the work order. | `docs/verification/v1.7.md` | `docs/committee_reviews/v1.7-final.md` |
| v1.8 | Released | 2026-06-20 | `v1.8` | Work Order Patch Pipeline Layer: work-order diffs write pipeline evidence and can flow through manifest, review, approved apply, and verification. | `docs/verification/v1.8.md` | `docs/committee_reviews/v1.8-final.md` |
| v1.9 | Released | 2026-06-20 | `v1.9` | Verification Failure Repair Loop Layer: failed verification creates a failure sample, repair Work Order, and model-ready repair diff request. | `docs/verification/v1.9.md` | `docs/committee_reviews/v1.9-final.md` |
| v2.0 | Released | 2026-06-20 | `v2.0` | Autopilot Patch/Repair Loop Slice: bounded loop for diff proposal, manifest/pipeline evidence, approval stop, controlled apply/verify, and repair Work Order generation. | `docs/verification/v2.0.md` | `docs/committee_reviews/v2.0-final.md` |
| v2.1 | Released | 2026-06-20 | `v2.1` | Semantic Review Gate Slice: Autopilot controlled apply now requires a second-model semantic APPROVE verdict before writing files. | `docs/verification/v2.1.md` | `docs/committee_reviews/v2.1-final.md` |
| v2.2 | Released | 2026-06-20 | `v2.2` | Semantic Gate Visualization Slice: GUI surfaces second-model verdict, reason, models, evidence files, and apply-block status for Autopilot patch loops. | `docs/verification/v2.2.md` | `docs/committee_reviews/v2.2-final.md` |
| v2.3 | Released | 2026-06-20 | `v2.3` | Automatic Repair Retry Slice: verification failure can trigger bounded repair diff, semantic review, apply, and verify attempts. | `docs/verification/v2.3.md` | `docs/committee_reviews/v2.3-final.md` |
| v2.4 | Released | 2026-06-20 | `v2.4` | Work Order Queue Slice: multiple Patch Work Orders can be queued with task status, blockers, and evidence chains. | `docs/verification/v2.4.md` | `docs/committee_reviews/v2.4-final.md` |
| v2.5 | Released | 2026-06-21 | `v2.5` | Research Memory Bridge Slice: Patch Loop evidence, verification failures, repair decisions, and hypotheses are automatically captured in local research projects. | `docs/verification/v2.5.md` | `docs/committee_reviews/v2.5-final.md` |
| v2.6 | Released | 2026-06-21 | `v2.6` | Closed Learning Loop Slice: Patch Loop uses Research Memory hits in proposal/review/repair prompts and runs advisory eval regression from saved eval cases. | `docs/verification/v2.6.md` | `docs/committee_reviews/v2.6-final.md` |
| v2.7 | Released | 2026-06-21 | `v2.7` | Queue Recovery Slice: Work Order Queue can retry, skip, and resume blocked tasks while preserving attempts, blockers, memory/eval summaries, and evidence chains. | `docs/verification/v2.7.md` | `docs/committee_reviews/v2.7-final.md` |
| v2.8 | Released | 2026-06-21 | `v2.8` | Autonomy Closure Slice: queue-level dossiers summarize completion, blockers, evidence chains, recovery actions, memory/eval signals, and deduped Research Memory context. | `docs/verification/v2.8.md` | `docs/committee_reviews/v2.8-final.md` |
| v2.9 | Released | 2026-06-21 | `v2.9` | Acceptance Closure Slice: scoped autonomy acceptance dossier checks closure capabilities, release evidence, tag state, and final blockers while GPT integration stays deferred. | `docs/verification/v2.9.md` | `docs/committee_reviews/v2.9-final.md` |
| v2.9.1 | Released | 2026-06-21 | `v2.9.1` | Function Patch Engine Slice: modular Python function replacement packages materialize to local diffs before existing check, review, apply, and verify gates. | `docs/verification/v2.9.1.md` | `docs/committee_reviews/v2.9.1-final.md` |
| v2.9.2 | Released | 2026-06-21 | `v2.9.2` | Patch Engine Router Slice: structured patch payloads are routed through materializers with diagnostics before direct diff fallback. | `docs/verification/v2.9.2.md` | `docs/committee_reviews/v2.9.2-final.md` |
| v2.9.3 | Released | 2026-06-21 | `v2.9.3` | Patch Engine Evidence Slice: structured materialization and direct diff fallback diagnostics are written into patch session evidence files. | `docs/verification/v2.9.3.md` | `docs/committee_reviews/v2.9.3-final.md` |
| v2.9.4 | Released | 2026-06-21 | `v2.9.4` | Structured Edit JSON Slice: exact single-line and small block edits materialize locally through the Patch Engine router before diff fallback. | `docs/verification/v2.9.4.md` | `docs/committee_reviews/v2.9.4-final.md` |
| v2.9.5 | Released | 2026-06-21 | `v2.9.5` | Config Parser Edit Slice: JSON/YAML config edits use parser-backed set/delete/append operations before local diff fallback. | `docs/verification/v2.9.5.md` | `docs/committee_reviews/v2.9.5-final.md` |
| v2.9.6 | Released | 2026-06-21 | `v2.9.6` | Text Block Edit Slice: plain-text document sections and marker blocks materialize locally through Patch Engine before diff fallback. | `docs/verification/v2.9.6.md` | `docs/committee_reviews/v2.9.6-final.md` |
| v2.9.7 | Released | 2026-06-21 | `v2.9.7` | Whole File Replace Slice: generated large files and complete rewrites materialize locally through Patch Engine before diff fallback. | `docs/verification/v2.9.7.md` | `docs/committee_reviews/v2.9.7-final.md` |
| v2.9.8 | Released | 2026-06-21 | `v2.9.8` | Patch Task Queue Slice: multi-file refactors materialize through ordered strategy stages before one final local diff. | `docs/verification/v2.9.8.md` | `docs/committee_reviews/v2.9.8-final.md` |
| v2.9.9 | Candidate | 2026-06-21 | pending | Patch Lab Repair UX Hardening: visible current-diff repair action, scrollable right controls, clearer blocked-check recovery guidance, and safer committee-report payload extraction. | `docs/verification/v2.9.9-draft.md` | `docs/committee_reviews/v2.9.9-draft.md` |

## Current Working Notes

- Codex is the development-phase implementation bridge.
- Phoenix should later use local models, DeepSeek, and GPT providers as its own committee members.
- Official acceptance includes DeepSeek when the API key is configured and reachable.
- Runtime folders such as `runs/`, `captures/`, and `chat_sessions/` are intentionally not versioned.
- v1.1 released after live DeepSeek gate `autopilot_20260620_175734`.
- Legacy version-specific BAT wrappers were removed after v2.4; use the Phoenix GUI or `candidate_commit.py <version>` plus `release_gate.py <version>` for maintained release work.
- `release_gate.py <version>` is the generic release runner for v1.2 and later candidates.
- v1.2 released after live DeepSeek gate `autopilot_20260620_181905`.
- v1.3 candidate adds patch manifests; release requires the GUI or `release_gate.py v1.3` live DeepSeek gate.
- v1.3 released after live DeepSeek gate `autopilot_20260620_185311`.
- v1.4 candidate adds release preflight to prevent incomplete release tags.
- v1.4 released after live DeepSeek gate `autopilot_20260620_192031`.
- v1.5 candidate adds generic candidate commit automation before release preflight/gate.
- v1.5 released after live DeepSeek gate `autopilot_20260620_193948`.
- v1.6 candidate connects Autopilot stage plans to local Patch Lab work orders without applying patches.
- v1.6 released after live DeepSeek gate `autopilot_20260620_201526`.
- v1.7 candidate lets Patch Lab load and generate from the latest Patch Work Order while preserving explicit approval before apply.
- v1.7 released after live DeepSeek gate `autopilot_20260620_204516`.
- v1.8 candidate adds durable patch pipeline evidence and approved Apply + Verify orchestration for Work Order patches.
- v1.8 released after live DeepSeek gate `autopilot_20260620_211049`.
- v1.9 candidate turns failed verification into failure samples and repair Work Orders for follow-up repair diffs.
- v1.9 released after live DeepSeek gate `autopilot_20260620_213243`.
- v2.0 candidate connects the patch/repair workflow to Autopilot with bounded iterations, approval-first defaults, and controlled apply/verify/repair behavior.
- v2.0 released after live DeepSeek gate `autopilot_20260620_223236`.
- v2.1 candidate adds an apply-time semantic review gate that blocks controlled apply unless a second model returns an explicit APPROVE verdict.
- v2.1 released after live DeepSeek gate `autopilot_20260620_225936`.
- v2.2 candidate makes Semantic Gate evidence visible in the Autopilot GUI without relaxing the apply gate.
- v2.2 released after live DeepSeek gate `autopilot_20260620_232530`.
- v2.3 candidate adds bounded automatic repair attempts after Autopilot patch-loop verification failure.
- v2.3 released after live DeepSeek gate `autopilot_20260620_235039`.
- v2.4 candidate adds queued Work Order execution with per-task state, blockers, and evidence chains.
- v2.4 released after live DeepSeek gate `autopilot_20260621_000424`.
- v2.5 candidate connects Autopilot Patch Loop records to local Research Memory so failures, evidence, hypotheses, decisions, and eval cases survive across sessions.
- v2.5 released after live DeepSeek gate `autopilot_20260621_003352`.
- v2.6 candidate feeds relevant Research Memory back into Patch Loop prompts and records advisory eval regression results after verification.
- v2.6 released after live DeepSeek gate `autopilot_20260621_005732`.
- v2.7 candidate adds Queue Recovery controls so blocked Work Order Queue tasks can be retried, skipped, or resumed without losing evidence chains.
- v2.7 released after live DeepSeek gate `autopilot_20260621_011348`.
- v2.8 candidate merges the planned v2.8/v2.9 closure work: queue dossiers, readiness self-assessment, recovery recommendations, flattened evidence chains, and Research Memory hit deduping.
- v2.8 released after live DeepSeek gate `autopilot_20260621_013205`.
- v2.9 candidate adds the final scoped autonomy acceptance dossier and GUI generation control for closure review before release.
- v2.9 released after live DeepSeek gate `autopilot_20260621_014154`.
- v2.9.1 candidate starts the Patch Engine line from the v2.9 rollback anchor, splitting structured function materialization into `model_committee_patch_engine.py`.
- v2.9.1 released after live DeepSeek gate `autopilot_20260621_195955`.
- v2.9.2 candidate adds a Patch Engine router/package layer so GUI code can ask the engine to materialize structured payloads without knowing each strategy schema.
- v2.9.2 released after live DeepSeek gate `autopilot_20260621_201057`.
- v2.9.3 candidate writes Patch Engine materialization JSON/Markdown evidence into patch sessions so structured payloads, router attempts, fallback state, and check results are auditable.
- v2.9.3 released after live DeepSeek gate `autopilot_20260621_202347`.
- v2.9.4 candidate adds `phoenix_structured_edit_v1` for exact text/block edits with occurrence disambiguation, Python syntax validation for touched `.py` files, and GUI prompt routing.
- v2.9.4 released after live DeepSeek gate `autopilot_20260621_203752`.
- v2.9.5 candidate adds `phoenix_config_edit_v1` for parser-backed JSON/YAML config edits with path-based `set`, `delete`, and `append` operations.
- v2.9.5 released after live DeepSeek gate `autopilot_20260621_205309`.
- v2.9.6 candidate adds `phoenix_text_block_edit_v1` for Markdown heading sections, marker-delimited blocks, and exact text block replacements in plain document files.
- v2.9.6 released after live DeepSeek gate `autopilot_20260621_210635`.
- v2.9.7 candidate adds `phoenix_whole_file_replace_v1` in a separate `model_committee_patch_engine_files.py` module for generated large files and complete rewrites.
- v2.9.7 released after live DeepSeek gate `autopilot_20260621_212038`.
- v2.9.8 candidate adds `phoenix_patch_task_queue_v1` in `model_committee_patch_engine_queue.py` for staged multi-file refactor materialization.
- v2.9.8 released after live DeepSeek gate `autopilot_20260621_213425`.
- v2.9.9 candidate exposes blocked-diff repair directly in Patch Lab, adds right-side control scrolling, ignores report Task prompt JSON examples during structured payload extraction, and keeps repair behind the existing check/review/apply gates.
