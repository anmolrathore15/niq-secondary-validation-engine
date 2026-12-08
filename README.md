# NIQ Secondary-Data Validation

[![CI](https://github.com/anmolrathore15/niq-secondary-validation-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/anmolrathore15/niq-secondary-validation-engine/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![Status: proof of concept](https://img.shields.io/badge/status-proof%20of%20concept-orange)

Checks retail universe changes against **secondary evidence**: public news about store openings, closures and
conversions, plus macro indicators. For a chosen market, period and outlet type it builds targeted searches, collects
articles from several sources, scores and groups them, and produces a reviewer pack that says whether the outside
evidence **supports, contradicts or is silent on** the change. An optional LLM step reads each story, and code verifies
every field it returns.

> **Confidential data.** Masterframes, codeframes and outlet definitions are never stored in this repository.
> Upload them in the app at run time. See [SECURITY.md](SECURITY.md).

## Features

- **Any market, no presets.** Reporting unit, levels, client columns and place names are detected from the uploaded
  Masterframe; outlet definitions are read from xlsx, xls, csv, docx or pptx.
- **Several news sources.** Google News RSS (free), SerpApi Google News and AI Mode, Tavily, with caching and hard credit limits.
- **Evidence you can audit.** Period, place and outlet checks with reason codes; STRONG / MODERATE / REVIEW / EXCLUDE scores;
  articles grouped into stories.
- **Verified LLM review (optional).** Strict JSON output, quotes checked word for word, direction computed in code,
  egress guard, token budget. Works with Azure OpenAI, a company gateway, Amazon Ergo on Bedrock, Ornith, or a local Qwen.
- **Indicators.** World Bank series with unit, freshness and annual change.
- **Source comparison.** Articles, unique stories and cost per useful story for each provider.

## Quick start

Windows PowerShell, Python 3.12:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env      # then add your keys; never commit .env
python -m pytest -q              # 115 tests
streamlit run app.py
```

macOS / Linux: `python3.12 -m venv .venv && source .venv/bin/activate`, then the same `pip`, `cp .env.example .env`,
`pytest` and `streamlit` commands.

Full walkthrough, including keys, inputs and each tab: [docs/SETUP.md](docs/SETUP.md).

## Documentation

| Document | Contents |
|---|---|
| [docs/SETUP.md](docs/SETUP.md) | Step-by-step install, keys, inputs, running each tab, troubleshooting |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Layers, data flow, design rules, stack |
| [docs/MARKETS.md](docs/MARKETS.md) | How Masterframes and definitions are read; how queries are built |
| [docs/EVIDENCE.md](docs/EVIDENCE.md) | News sources, AI Mode checks, credit safety, the feasibility test |
| [docs/LLM.md](docs/LLM.md) | LLM extraction, hallucination controls, model routes (Azure, Ergo, Ornith, Qwen) |
| [docs/NIQ_Secondary_Validation_End_to_End_v0.9.1.docx](docs/NIQ_Secondary_Validation_End_to_End_v0.9.1.docx) | End-to-end write-up: problem, architecture, trials, roadmap |
| [CHANGELOG.md](CHANGELOG.md) | Release notes |

## Project layout

```
app.py                     Streamlit app (6 tabs)
src/
  core/                    file reading, HTTP session, periods, planning
  knowledge/               Masterframe profiling, geography, outlets, query builder, market profiles
  providers/               Google News RSS, SerpApi, Tavily, World Bank, GeoNames
  evidence/                classification, scoring, stories, AI Mode checks, evaluation
  llm/                     client, context, extraction, direction, pipeline
  storage/                 cache and credit ledger
config/countries/          global word lists grouped by language (no per-country files)
prompts/llm_prompts.yaml   all LLM prompt text, versioned
tools/                     check_llm.py, prepare_masterframe.py, import_definitions.py, feasibility_test.py
tests/                     pytest suite
docs/                      documentation
```

## Configuration

All settings are environment variables, read from `.env` (see [.env.example](.env.example)). Keys: `SERPAPI_API_KEY`,
`TAVILY_API_KEY`, and either `AZURE_OPENAI_*` or `LLM_FALLBACK_*` for the LLM. Corporate networks: leave
`USE_SYSTEM_CERTS=true`; TLS verification is never disabled.

## Development

```bash
pip install -r requirements-dev.txt
ruff check .          # lint
ruff format .         # format
python -m pytest -q   # tests
```

Contribution rules: [CONTRIBUTING.md](CONTRIBUTING.md). CI runs lint, format check and tests on every pull request.

## Status and roadmap

Proof of concept (v0.9.1). Open items: an approved LLM key or route, licensed news providers, central-bank indicators,
semantic re-ranking, publisher allowlists, a labelled gold set, and a shared deployment. Details in the
[end-to-end document](docs/NIQ_Secondary_Validation_End_to_End_v0.9.1.docx).

## License

Proprietary, internal use. No license is granted to third parties until the owner states one.
