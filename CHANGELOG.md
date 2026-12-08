# Changelog

## v0.9.1 (2026-12-07)
Hosted open models for the LLM review (Amazon Ergo on Bedrock, Ornith on an OpenAI-compatible host).

- `LLM_FALLBACK_REASONING`, `LLM_FALLBACK_REASONING_EFFORT`, `LLM_FALLBACK_JSON_MODE`, `LLM_FALLBACK_MAX_OUTPUT_TOKENS`.
- Amazon Ergo is detected as a reasoning model: `max_completion_tokens` (default 8,192), no temperature.
- Hosts that reject strict JSON schema are retried once with `json_object`; the schema is then stated in the prompt.
  `<think>` blocks and code fences around JSON are removed before parsing. Code still verifies every field.
- `.env.example` presets A (Ergo on Bedrock) and B (Ornith); `check_llm.py` prints the settings it used.
- 115 tests.
- Repository: code formatted with ruff; documentation moved to `docs/` (setup, architecture, markets, evidence, LLM);
  CI (lint, format, tests, secret scan), pre-commit, issue and PR templates, CONTRIBUTING and SECURITY; removed a stale
  backup module and an internal host name from the tests.

## v0.9.0 (2026-12-03)
One platform for any market; outlet types that share a search are no longer dropped.

- **Groceries fix**: Large / Medium / Small Groceries (or any outlet types with the same search words) used to collapse
  into the first type, because their queries were identical. They now share one query whose results count for each
  type, and size-banded names ("Large Groceries") are no longer added as search words.
- **No market presets**: removed every per-country file (`config/countries/<ISO2>.json`, the generated packs and
  `tools/build_country_packs.py`) and the bundled definitions. Words are kept in `default.json`, grouped by language.
  News languages and country names are derived from CLDR at runtime. Nothing is preselected in the app.
- **Your choices, saved locally**: tab 1 shows client columns, notes columns, the scope filter, the store-count column,
  the reporting unit, levels and admin words to strip; "Remember these choices" saves them to
  `data/profiles/<ISO2>.json` (git-ignored). GeoNames spellings also go to `data/profiles/geonames/`.
- **Generic detection**: client tags in column names (`...(CCI)`), a wider list of client names, notes/check columns,
  yes/no scope columns (off by default when they would drop over half the frame), a reporting-unit guess that skips
  two-way splits and code columns, admin words detected per column, bracket notes that repeat another place.
- **Definitions in any layout uploaded in tab 2**: xlsx, xls, csv, docx, pptx (including decks with an embedded
  workbook); codes matched from a code sheet when present; notes shown for missing codes and duplicates.
- Also in this version (from the v0.8 patches): CIS gateway support, keys hidden in error messages, Windows certificate
  store for the NIQ VPN, Tavily and the compare mode with cost columns, the missing-date fix.

## v0.8.0 (2026-12-03)
Inputs from nine countries, LLM review in the app.

- **Masterframes of any layout**: sheet picker (biggest sheet first) and automatic header-row detection
  (`src/core/io.py`), so Egypt's CODEFRAME sheet with a banner row loads. `tools/prepare_masterframe.py`
  converts big workbooks (South Africa: 90k rows) to Parquet once.
- **Column roles**: profile keys `unit_column`, `weight_column`, `scope_column` (`""` disables the filter) and
  `ignore_column_patterns` (comments, checks, waves...); word-aware client-column matching; yes/no scope columns;
  1/2 urban-rural codes; code-like text columns treated as IDs; levels identical to the unit skipped.
- **Place names**: column-wide numeric code prefixes removed ("70 AL KHEESA" -> "Al Kheesa"), profile
  `admin_suffixes` ("Fakous Center" -> "Fakous", "Matzikama NU" -> "Matzikama"), `parenthetical_drop_words`
  ("(... previously)"), title-casing that keeps "10th"; composite check about 25% faster.
- **Country files**: curated settings for EG, ZA, QA, KW, DZ, MA updated; new OM (Oman) starter profile.
- **Outlet definitions**: `tools/import_definitions.py` converts xlsx / docx / pptx (including DCIM manuals with
  embedded workbooks) to the standard table and matches codes safely (wholesaler != semi-wholesaler,
  local != international). Converted files for MA, DZ, EG, ZA, SA, KW, QA, OM, AE in `data/reference/definitions/`;
  tab 2 offers them as "Bundled definitions".
- **Outlet search words**: plural names map to formats ("Large Groceries" -> grocery), more synonyms
  (co-op, jirak, grocer, hyper market...), selling-area sizes removed from search words.
- **LLM evidence review in tab 4**: one article per STRONG/MODERATE story is extracted by the LLM (CIS Azure or
  Qwen), verified in code, and voted into INCREASE / DECREASE / INCONCLUSIVE per unit x outlet type, with an
  optional comparison to the NIQ change and a recommendation (`src/llm/pipeline.py`).
- Tests: 111 (was 96).

## v0.7.0 (2026-12-03)
Agentic layer preview: `src/llm` (client, context, extraction + verification, direction vote), prompts in
`prompts/llm_prompts.yaml`, `tools/check_llm.py` for the CIS key and Qwen.

## v0.6.0
AI Mode check, source contribution table, feasibility test, credit guard.
