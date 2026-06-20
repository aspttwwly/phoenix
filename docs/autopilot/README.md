# Autopilot Records

Phoenix Autopilot writes cycle state and latest status here.

The current v0.4 controller intentionally runs one cycle at a time. Continuous scheduling, automatic stage advancement, and official tagging should be enabled only after the one-cycle gate is stable.

Autopilot records should not contain API keys or raw private runtime attachments. They are intended to show:

- active stage
- target version
- selected models
- provider health
- local verification
- committee review status
- DeepSeek participation status
