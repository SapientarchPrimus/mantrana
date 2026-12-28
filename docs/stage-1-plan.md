# Stage 1 plan: connections

**Goal:** each model answers the same question from the laptop, and usage is recorded.

**Design:** https://claude.ai/artifact/7mev49ucyNuPFeeiimWKVH

| Task | Files | Proved by |
| --- | --- | --- |
| Shared types: a connector streams text, then one `Reply`, or raises `ConnectorError` | `council/types.py` | all tests |
| Claude through the Agent SDK: plan sign-in only, no tools, no disk settings | `council/connectors/claude.py` | `tests/test_claude.py` |
| Gemini through an API key, free tier first | `council/connectors/gemini.py` | `tests/test_gemini.py` |
| Ollama over local HTTP | `council/connectors/ollama.py` | `tests/test_ollama.py` |
| One retry for temporary errors, timeout, usage records | `council/runner.py`, `council/ledger.py` | `tests/test_app.py` |
| Commands, settings and key storage | `council/cli.py`, `council/config.py`, `council/keys.py` | `tests/test_app.py` |

## Finished when, on the laptop

- [ ] `setup.cmd` ends with all tests passing
- [ ] `.\council models` lists models for all three seats
- [ ] `.\council ask "..."` reports 3 of 3 models answered
- [ ] `.\council usage` shows those three calls

Next is stage 2: the chat window, history, model menus and Local only.
