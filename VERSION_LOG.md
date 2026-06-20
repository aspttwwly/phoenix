# Phoenix Version Log

Phoenix versions are recorded as auditable rollback points. Official milestone tags should only be created after local verification and committee acceptance.

| Version | Status | Date | Git Tag | Summary | Verification | Committee Review |
| --- | --- | --- | --- | --- | --- | --- |
| v0.1 | Released | 2026-06-19 | `v0.1` | Initial local multi-model console and committee workflow. | Local smoke checks during build. | Manual user review. |
| v0.2 | Released | 2026-06-19 | `v0.2` | Added media attachments, camera/voice entry points, chat records, Phoenix branding, and safer UI flows. | Local compile checks and GUI smoke checks. | Manual user review. |
| v0.3 | Released | 2026-06-20 | `v0.3` | Added controlled script rewrite workflow, Patch Lab safety gates, provider/model role refinement, and broader engineering framing. | `python -m py_compile model_committee.py model_committee_gui.py model_committee_patch.py` | User accepted current state as v0.3. |
| v0.4 | Released | 2026-06-20 | `v0.4` | Reliable Research Workbench: provider health diagnostics, report indexing, explicit warning details, autonomous iteration records, and one-cycle Autopilot controller. | `docs/verification/v0.4.md` | `docs/committee_reviews/v0.4.md` |
| v0.5 | Released | 2026-06-20 | `v0.5` | Controlled Code Agent: folder review, patch proposal, proposal review, approval, apply, verify, rollback, editable-file enforcement, and patch session records. | `docs/verification/v0.5.md` | `docs/committee_reviews/v0.5.md` |
| v0.6 | In progress | 2026-06-20 | Not tagged | Cognitive R&D System: research projects, hypotheses, evidence, decisions, failed attempts, evaluation assets, prompt versions, and routing comparisons. | `docs/verification/v0.6-draft.md` | `docs/committee_reviews/v0.6-draft.md` |

## Current Working Notes

- Codex is the development-phase implementation bridge.
- Phoenix should later use local models, DeepSeek, and GPT providers as its own committee members.
- Official acceptance includes DeepSeek when the API key is configured and reachable.
- Runtime folders such as `runs/`, `captures/`, and `chat_sessions/` are intentionally not versioned.
