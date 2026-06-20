# Phoenix Autonomous Iteration Protocol

This protocol turns the chat agreement into a local operating contract for Phoenix development.

## Purpose

Phoenix is a local-first AI research and engineering command center. During the current build phase, Codex acts as the implementation bridge. Phoenix itself remains the product being developed. After the user connects an OpenAI/GPT provider key, GPT models can join Phoenix as regular committee members alongside DeepSeek and local Ollama models.

## Participants

- User: final owner, defines strategic direction, reviews final outcomes, and can roll back to any git version.
- Codex: development-phase implementation agent that edits Phoenix code, runs local checks, records evidence, and prepares commits.
- Phoenix Committee: model review layer that evaluates plans, patches, risks, reports, and acceptance evidence.
- DeepSeek: required remote reviewer for official milestone acceptance whenever its API is configured and reachable.
- Future GPT provider: optional high-capability committee member after the user provides an API key.

## Hard Boundaries

- No secrets, API keys, captured private media, run outputs, or chat sessions may be committed.
- File writes are limited to the Phoenix workspace unless the user explicitly grants a wider root.
- Patch Lab must keep its approve/apply/verify/rollback safety model.
- Camera and microphone access must remain user-triggered and must not run in the background.
- Paid or remote provider calls must be visible through health/status/report evidence.
- An official milestone tag requires local verification plus committee acceptance. If DeepSeek is configured but unavailable, record a candidate result instead of pretending the milestone passed.

## Version Loop

1. Select the next stage task from `ROADMAP.md`.
2. Implement a small, reviewable change.
3. Run local verification such as compile checks, focused tests, or GUI helper probes.
4. Run Phoenix committee review for the change scope when provider access is available.
5. Record verification and committee results in `docs/verification/` and `docs/committee_reviews/`.
6. Commit only the intended source and documentation files.
7. Tag official milestones after acceptance gates pass.
8. Update `VERSION_LOG.md` and release notes.

## Acceptance Gates

- Source compiles or the relevant check suite passes.
- UI changes have a clear user-facing behavior and no silent half-warning.
- Provider failures include concrete diagnosis and next action.
- Patch/code-changing flows preserve approve/apply/verify/rollback.
- DeepSeek participates in official acceptance when configured.
- Git status is clean except for intentionally ignored runtime files.

## Failure Policy

- If verification fails, fix forward or roll back before committing.
- If a provider fails, record the affected provider, error class, and next action.
- If DeepSeek fails during official acceptance, keep the build as a candidate and do not create an official milestone tag.
- If a change touches secret-bearing configuration, inspect the diff before staging and exclude sensitive files.

## Records

- `ROADMAP.md`: stage goals and acceptance criteria.
- `VERSION_LOG.md`: version history and current status.
- `docs/releases/`: release notes.
- `docs/verification/`: local verification records.
- `docs/committee_reviews/`: committee and DeepSeek review records.
