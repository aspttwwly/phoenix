# Model Committee v0.1

Local-first multi-model control center for routing tasks to Ollama models and remote OpenAI-compatible providers.

## Start

Double-click:

```text
start_model_committee.bat
```

Or run:

```powershell
python model_committee_gui.py
```

## What v0.1 Does

- Configure local Ollama models and remote API providers.
- Assign each model roles, focus tags, and human-editable guidance.
- Run dry-run or live committee reviews from Command Chat.
- Attach files or folders as context.
- Control context budgets from the Settings page.
- Inspect reports, raw prompts, model outputs, and trace files.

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
- `committee_config.json`: active model/provider/role/tag configuration.
- `committee_config.example.json`: example configuration.

## Notes

Run reports are written to `runs/`, which is ignored by Git.
