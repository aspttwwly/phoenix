# Phoenix — AI Research & Engineering Command Center

Phoenix is a local-first, multi-model AI research and engineering platform. It orchestrates multiple LLMs (local Ollama + remote DeepSeek) as a committee of specialized reviewers, planners, and debuggers to collaboratively analyze code, plan changes, generate patches, verify them, and autonomously iterate.

## Tech Stack

- **Language**: Python 3.10+
- **Desktop GUI**: Tkinter (mixin-based architecture)
- **Web Platform**: FastAPI + Vue 3 + Vite + Tailwind CSS
- **AI Providers**: Ollama, DeepSeek, Anthropic, Gemini (via provider abstraction)
- **Config Format**: JSON
- **Data Storage**: JSON/JSONL on local filesystem
- **Version Control**: Git (checkpoints, tags, release gating)
- **Testing**: Python `unittest`
- **Lint/Format**: Ruff
- **Type Check**: mypy

## Quick Start

```bash
# Install with dev dependencies
pip install -e ".[dev]"

# Run the GUI application
python model_committee_gui.py
# or on Windows
start_phoenix.bat

# Run tests
python -m unittest discover -s tests -v

# Lint
ruff check .

# Format
ruff format .

# Type check
mypy .

# --- Web Platform ---

# Install web dependencies
pip install -e ".[web]"
cd web/frontend && npm install && npm run build && cd ../..

# Start web server
python phoenix_server.py
# Then open http://localhost:8000 (API docs at /docs)
```

## Project Structure

```
├── gui/                              # Desktop GUI package (Tkinter app)
│   ├── app.py                        # CommitteeApp core class
│   └── mixins/                       # Panel mixins (one per tab)
├── web/                              # Web platform (FastAPI + Vue)
│   ├── api/                          # FastAPI backend
│   │   ├── app.py                    # FastAPI app + router registration
│   │   ├── auth.py                   # API key authentication
│   │   ├── deps.py                   # Dependency injection
│   │   ├── models.py                 # Pydantic request/response models
│   │   └── routers/                  # API route modules
│   │       ├── runs.py               # /api/runs
│   │       ├── reports.py            # /api/reports
│   │       ├── metrics.py            # /api/metrics
│   │       ├── config.py             # /api/config
│   │       ├── patch.py              # /api/patch
│   │       ├── autopilot.py          # /api/autopilot
│   │       ├── research.py           # /api/research
│   │       ├── task_plans.py         # /api/task-plans
│   │       └── ws.py                 # WebSocket /ws
│   └── frontend/                     # Vue 3 + Vite SPA
│       ├── src/views/                # 8 page components
│       ├── src/stores/               # Pinia state management
│       └── dist/                     # Build output (gitignored)
├── providers/                        # Provider abstraction layer
│   ├── base.py                       # ProviderClient Protocol
│   ├── openai_compatible.py          # OpenAI/DeepSeek compatible client
│   ├── ollama_native.py              # Ollama native /api/chat client
│   ├── anthropic_client.py           # Anthropic Claude Messages API
│   ├── gemini_client.py              # Google Gemini generateContent API
│   └── registry.py                   # Provider factory + type registry
├── phoenix_server.py                 # Web server entry point
├── model_committee_gui.py            # Desktop GUI entry shim
├── phoenix_autopilot.py              # Autonomous iteration controller
├── model_committee.py                # Core committee runner
├── model_committee_patch_engine.py   # Structured patch materializer router
├── model_committee_patch.py          # Controlled patch workflow
├── phoenix_cost.py                   # Token cost calculation
├── phoenix_report_index.py           # Structured report index
├── phoenix_metrics.py                # Metrics aggregation
├── phoenix_patch_plan.py             # Work order store & queue
├── phoenix_research.py               # Research memory
├── phoenix_release.py                # Release preflight
├── phoenix_routing.py                # Model selection & routing
├── phoenix_stage_plan.py             # Stage plan store
├── task_plan_generator.py            # Task plan generation
├── task_plan_schema.py               # Task plan validation
├── task_plan_store.py                # Persistent task plan storage
├── execution_gatekeeper.py           # Pre-execution gate
├── code_context_index.py             # AST-based code indexing
├── ollama_model_profiles.py          # Ollama model profiling
├── candidate_commit.py               # Automated candidate commit
├── release_gate.py                   # DeepSeek release gate runner
├── model_committee_mcp.py            # MCP server (optional)
├── tests/                            # Unit tests (24 test files, 267 tests)
├── docs/                             # Documentation, reviews, releases
├── example/                          # Trading strategy examples (separate)
├── pyproject.toml                    # Project config, dependencies, lint
├── .github/workflows/ci.yml          # GitHub Actions CI/CD
├── committee_config.json             # Active committee configuration
└── autopilot_config.json             # Autopilot configuration
```

## Key Modules

| Module | Purpose |
|--------|---------|
| `gui/app.py` | CommitteeApp core: init, theme, layout, sidebar, config management |
| `gui/mixins/` | Panel mixins: Chat, Patch Lab, Autopilot, Research, Settings, etc. |
| `providers/` | Provider abstraction: OpenAI, Ollama, Anthropic, Gemini clients |
| `phoenix_autopilot.py` | Autonomous loops: health → review → patch → verify |
| `model_committee.py` | CommitteeRunner: prompt assembly, orchestration, report generation |
| `model_committee_patch_engine.py` | 6 patch strategies: function, structured, config, text, file, queue |
| `phoenix_research.py` | Persistent knowledge: hypotheses, evidence, failures, evals |

## Architecture Patterns

1. **Committee Pattern**: Models with distinct roles produce independent opinions, synthesized into a decision-ready report.
2. **Provider Abstraction**: `ProviderClient` Protocol with registry-based factory. Adding a new provider = implement Protocol + register type.
3. **Structured Patches**: Models produce intent-bearing JSON; Phoenix materializes diffs locally — never trusting model-generated diffs.
4. **Safety Gate Chain**: Plan → Check → Manifest → Review → Approval → Semantic Gate → Apply → Verify → Rollback.
5. **Evidence-First**: Every action writes JSON + Markdown evidence files. Nothing happens silently.
6. **Closed Learning Loop**: Research Memory captures outcomes and feeds them back into future decisions.
7. **Mixin-based GUI**: CommitteeApp inherits from 9 panel mixins + Tk root. Each panel is an independent file.

## Development Conventions

- **Python 3.10+** required (PEP 604 union syntax used)
- **Commit format**: `feat: description` or `fix: description`
- **Version tags**: `v{major}.{minor}.{patch}` (e.g., `v2.9.8`)
- **No third-party runtime dependencies** in core — stdlib + tkinter only
- **Dual import pattern**: modules support both package and direct-script execution (try relative → fallback absolute)
- **All state as JSON files** — human-readable, diffable, auditable

## Important Constraints

- `model_committee_gui.py` is a thin shim that imports from `gui/`. The actual app lives in `gui/app.py`.
- Mixin files in `gui/mixins/` do NOT define `__init__` — they rely on `self` from CommitteeApp.
- The `example/` directory contains independent trading strategy scripts — NOT part of core Phoenix.
- API keys (`deepseek_api_key.txt`, `.env`) are gitignored. Never commit secrets.
- Runtime directories (`runs/`, `chat_sessions/`, `patch_sessions/`, etc.) are gitignored.
- Phoenix uses itself as its first codebase under review — autonomous changes follow `AUTONOMOUS_PROTOCOL.md`.
