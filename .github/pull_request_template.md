## What does this PR do?

<!-- One or two sentences. Name the user-visible change. -->

## Related issue

Closes #

## Validation

- [ ] `uv run pytest -q`
- [ ] `uvx ruff check .` (no new findings)
- [ ] `uv lock --check`
- [ ] `cd frontend && npm test` and `npm run build`, when the dashboard changed
- [ ] `.venv/bin/python scripts/live_client.py`, when MCP transport, coordination tools or SQLite persistence changed

<!-- Paste the results, and name the operating system you used. -->

## Before you open it

- [ ] Tests and documentation cover the user-visible behavior.
- [ ] The PR contains no API keys, databases or private workspace content.

Report a security vulnerability through [SECURITY.md](https://github.com/OktoLabsAI/okto-nexus/blob/main/SECURITY.md), not in a public PR.
