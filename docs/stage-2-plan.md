# Stage 2: the app

**Goal:** chat with any one model in a desktop window, with history that survives a restart and a Local only mode that makes no outside calls.

| Part | File | Proved by |
| --- | --- | --- |
| Chats, questions and answers in SQLite | `council/store.py` | `tests/test_server.py` |
| Live answers, Stop, retries, Local only rules | `council/engine.py`, `council/runner.py` | `tests/test_server.py` |
| Fitting history to each model | `council/history.py` | `tests/test_server.py` |
| Local server, closed to other websites | `council/server.py` | `tests/test_server.py` |
| Desktop window, single copy, shortcuts | `council/window.py` | `tests/test_window.py` |
| Interface | `ui/src` | browser run with stand-in models |

## Finished when, on the laptop

- [ ] Council opens from the desktop icon with no terminal
- [ ] Each of the three seats answers
- [ ] A chat is still there after closing and reopening
- [ ] A Local only chat shows only the Local seat

Auto-route moves to stage 3, because it has nothing to choose between until Council mode exists.
