# News evidence, source contribution and the feasibility test


**Sources and their roles**

| Source | Cost | Role |
|---|---|---|
| Google News RSS | free | First pass for every run: broad discovery |
| SerpApi Google News | 1 credit / query | Precise dated queries, gaps where RSS returns nothing or hits its ~100 cap |
| SerpApi Google AI Mode | 1 credit / prompt | Checks a shortlist of unit x outlet-type cases; answers only count after the checks below |

**AI Mode checks** (`src/evidence/ai_claims.py`). The prompt is neutral (no NUE direction) and asks for one line per
event: `EVENT | date | opened/closed | chain or outlet | place | stores | source URL`, or `NO VERIFIED EVENTS`.
Each claim is then checked in code:
1. its link must be one of the references Google returned (or match one on chain + place words);
2. the reference's own title + snippet must pass the same classifier as news (country, place roll-up, outlet type,
   store-event words);
3. the date must be inside the period and not contradicted by a different year in the reference;
4. a claimed store count must appear in the reference text;
5. the place must roll up to the reference unit;
6. corroboration: the same story in the RSS / SerpApi news results.
SUPPORTED = all pass · PARTIAL = real reference but not fully confirmed · UNSUPPORTED = no reference, wrong date or place.
Prose without the event format is ignored. Only public place names and outlet words are sent.

**In the app (tab 4)**: "What each source contributed" shows, per source, the STRONG/MODERATE stories it found and the
stories *only* it found. "AI Mode check" runs selected units x outlet types with a hard per-run prompt limit.

**Credit safety**: every paid call (news or AI Mode) goes through `CreditGuard`: run limit, the live balance from
SerpApi's free Account API (minus a safety margin), and `SERPAPI_MONTHLY_BUDGET`. Cached answers (24 h) are free.

**Feasibility test** (decides whether to budget for SerpApi):
```
python tools/feasibility_test.py --cases tools/feasibility_cases_example.csv --dry-run     # plan + credits, no searches
python tools/feasibility_test.py --cases my_cases.csv --credit-limit 150                     # real run, hard stop at 150
python tools/feasibility_test.py --score data/exports/feasibility_<stamp>/labels_template.csv  # after labelling
```
Cases file: `case_id, country_iso2, unit, otype, start, end, expected_direction (up/down/none)` and optionally
`places` (`;`-separated), `masterframe` + `unit_column`, `definitions`. Include a few `none` (no-change) control units.
Outputs in `data/exports/feasibility_<stamp>/`: `report.md`, `metrics.json`, `provider_contribution.csv`,
`cases_summary.csv`, `articles.csv`, `ai_claims.csv`, raw `ai_answers/`, `run_log.csv`, `labels_template.csv`.

Metrics: case hit rate, control false-evidence rate, direction agreement (openings vs closures against the NUE
change), AI supported / unsupported / abstention rates, AI-supported events not in news, credits used and credits per
useful piece of evidence; after labelling: precision@5 and the made-up claim rate after checks.
