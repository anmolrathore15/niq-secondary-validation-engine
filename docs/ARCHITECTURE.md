# Architecture

A single Python application with a Streamlit interface. It runs on the analyst's machine; nothing is hosted.

```mermaid
flowchart LR
    MF[Masterframe<br/>xlsx / csv / parquet] --> P[Market profile<br/>units, levels, clean names]
    DEF[Outlet definitions<br/>xlsx / docx / pptx] --> K[Outlet knowledge base]
    P --> Q[Query builder]
    K --> Q
    Q --> PR{{Providers}}
    PR --> RSS[Google News RSS]
    PR --> SER[SerpApi]
    PR --> TAV[Tavily]
    RSS & SER & TAV --> E[Evidence engine<br/>period, place, outlet, score, stories]
    WB[World Bank] --> OUT
    E --> L[LLM review<br/>optional, code-verified]
    E --> OUT[Reviewer pack<br/>CSV / Excel / JSON]
    L --> OUT
```

## Layers

| # | Layer | Responsibility | Code |
|---|---|---|---|
| 1 | Inputs | Read Masterframes and definitions in any layout | `src/core/io.py`, `src/knowledge/definitions_import.py` |
| 2 | Market knowledge | Column roles, reporting unit, levels, place cleaning, languages (CLDR), saved choices, GeoNames | `src/knowledge/` |
| 3 | Query builder | Outlet type x place x language x period; merge identical queries | `src/knowledge/query_builder.py` |
| 4 | Providers | RSS, SerpApi, Tavily, World Bank; cache; credit limits | `src/providers/`, `src/storage/` |
| 5 | Evidence engine | Classify period, place and outlet; score; group into stories | `src/evidence/` |
| 6 | Agentic layer | LLM extraction, code verification, direction | `src/llm/` |
| 7 | Interface | Six tabs, downloads, run reports | `app.py` |

## Design rules

- **Nothing market-specific in the code.** Words are grouped by language in `config/countries/default.json`;
  market settings are detected, or saved locally under `data/profiles/` (git-ignored).
- **Confidential inputs stay local.** Masterframes and definitions are uploaded at run time and never stored in the repository.
- **Code decides, the model assists.** The LLM proposes a structured record; code verifies it and computes the direction.
- **Every paid call is metered.** `CreditGuard` enforces per-run and monthly limits; responses are cached.
- **Prompts are data.** All prompt text lives in `prompts/llm_prompts.yaml` with a version number.

## Stack

Python 3.12, Streamlit, pandas, openpyxl / xlrd, pyarrow, requests, truststore, rapidfuzz, babel (CLDR),
defusedxml, python-docx, python-pptx, PyYAML, python-dotenv; pytest and ruff for tests and linting.
