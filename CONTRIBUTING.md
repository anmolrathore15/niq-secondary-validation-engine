# Contributing

## Setup

```bash
python3.12 -m venv .venv && source .venv/bin/activate     # Windows: py -3.12 -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pre-commit install                                          # lint, format and secret scan on every commit
python -m pytest -q
```

## Workflow

1. Branch from `main`: `feature/<short-name>` or `fix/<short-name>`.
2. Make a focused change with a test. A bug fix needs a test that fails without the fix.
3. Run `ruff check .`, `ruff format .` and `python -m pytest -q`.
4. Update `CHANGELOG.md` (user-visible changes) and the docs if settings or tabs changed.
5. Open a pull request using the template. `main` is protected: CI must pass and one review is required.

Commit messages: imperative, one line under 72 characters, details in the body if needed
(for example `Merge identical outlet queries so size bands are not dropped`).

## Rules for this repository

- **No confidential data.** No Masterframes, codeframes, outlet definitions, client names, internal host names or keys,
  not even in tests. Use invented names and `example.com`.
- **Nothing market-specific in the code.** Word lists are grouped by language in `config/countries/default.json`;
  market settings are detected or saved locally in `data/profiles/`.
- **Never disable TLS verification.** Use the system certificate store (`USE_SYSTEM_CERTS`).
- **Code decides, the model assists.** LLM output is verified in code before it counts.
- **Prompts live in `prompts/llm_prompts.yaml`**, not in Python strings.
- **Every paid call goes through `CreditGuard`.**

## Style

`ruff` enforces formatting (line length 120, single quotes) and correctness rules. Prefer small functions with
plain-language docstrings that say what and why.

## Versioning

Semantic versions. Bump `APP_VERSION` in `app.py`, `version` in `pyproject.toml`, add a `CHANGELOG.md` entry, and tag
the release `vX.Y.Z`.
