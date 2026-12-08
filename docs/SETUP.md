# Setup and run guide — v0.9.1

Follow the steps in order. Commands are for Windows PowerShell on the office laptop, run from the repository
folder (`niq-secondary-validation-revised`). Each step ends with a check, so you know it worked before moving on.

---

## Step 1. Install or upgrade

1. Clone the repository (`git clone <repository URL>`), or unzip `niq-secondary-validation-v0.9.1.zip` into a **new** folder, for example `C:\NIQ\repos\niq-secondary-validation-v0.9.1`.
   The zip has one top folder; open it so that `app.py` sits directly in your working folder.
   If you have an older copy, keep your old `.env` file: copy it into the new folder in step 2.
2. Create the virtual environment and install the packages (PyYAML is new in this version):
   ```powershell
   py -3.12 -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
3. Run the tests:
   ```powershell
   python -m pytest -q
   ```
   **Check:** `115 passed`. If you see a smaller number, you are in an old folder.

Behind the corporate proxy, set `HTTPS_PROXY`, `REQUESTS_CA_BUNDLE` and `SSL_CERT_FILE` in `.env` (step 2)
to the approved values. Never use `verify=False`.

## Step 2. Settings and keys (`.env`)

1. `Copy-Item .env.example .env`, or reuse your old `.env` and add the new lines from `.env.example`
   (everything under "Agentic layer").
2. Fill in:
   | Setting | Value |
   |---|---|
   | `SERPAPI_API_KEY` | A **new** SerpApi key. The old one was inside a zip that left the laptop, so rotate it in the SerpApi dashboard. |
   | `AZURE_OPENAI_ENDPOINT` | The CIS Azure resource URL, for example `https://<resource>.openai.azure.com` |
   | `AZURE_OPENAI_API_KEY` | The CIS key |
   | `AZURE_OPENAI_DEPLOYMENT` | The deployment name (default `gpt-5.6-luna`) |
   | `AZURE_OPENAI_API_VERSION` | Leave `v1`; step 4 tells you if another value is needed |
   | `LLM_FALLBACK_BASE_URL`, `LLM_FALLBACK_MODEL` | Only if you run Qwen locally (step 5) |
   | `LLM_MAX_TOKENS_PER_RUN` | Hard cap per LLM run (default 400,000) |
3. Never zip, email or commit `.env`. Share the repository with `git` or with a zip made without `.env`.

## Step 3. Put the input files in a protected folder

Masterframes, codeframes and outlet definitions are NIQ-confidential. Keep them **outside** the repository, for example
`C:\NIQ\Inputs`. Nothing market-specific is stored in the repository: you upload the files in the app each time.

Convert large Masterframes to Parquet once, so the app loads them in seconds:
```powershell
python tools/prepare_masterframe.py "C:\NIQ\Inputs\<large masterframe>.xlsx"
```
**Check:** it prints the sheet, rows and columns and writes a `.parquet` file next to the workbook.

## Step 4. Connect an LLM (optional)

The LLM review is optional; everything else works without it. Choose one route, fill its `.env` lines, then run
`python tools/check_llm.py --backend fallback` (or with no `--backend` for Azure). `ALL PASSED` = ready.
The check sends only four invented test stories, never NIQ data.

| Route | `.env` lines | Cost |
|---|---|---|
| CIS Azure / company gateway | `AZURE_OPENAI_*` or `LLM_FALLBACK_*` | company key (the Hackfest key has expired) |
| **Amazon Ergo on Amazon Bedrock** | Preset A in `.env.example` | AWS Free Tier credits ($100 at sign-up, up to $200, 6 months) |
| **Ornith 1.5 on a hosted provider** | Preset B in `.env.example` | paid per token; no permanent free tier found |
| Qwen on the laptop (Ollama) | step 5 | free, if IT allows the download |

Amazon Ergo always reasons: keep `LLM_FALLBACK_REASONING_EFFORT=low` and `LLM_FALLBACK_MAX_OUTPUT_TOKENS=8192`.
If a host rejects strict JSON schema, the client retries with `json_object` and the check tells you to set
`LLM_FALLBACK_JSON_MODE=json_object`. Before sending any real article text to an outside provider, get IT / legal
approval: the app sends only public news text and the case card (place names, outlet type, period), never NIQ counts.

## Step 5. Optional: Qwen on the laptop (tests whether open models are allowed)

1. Install Ollama from https://ollama.com/download. If the installer is blocked, open-source model tools are not allowed on this laptop, so stop here and ask IT.
2. Download and try a small model:
   ```powershell
   ollama pull qwen3.5:4b
   ollama run qwen3.5:4b "Reply with OK"
   ```
3. In `.env` set `LLM_FALLBACK_BASE_URL=http://localhost:11434/v1` and `LLM_FALLBACK_MODEL=qwen3.5:4b`, then:
   ```powershell
   python tools/check_llm.py --backend fallback
   ```
Download only from the official Ollama library page (https://ollama.com/library/qwen3.5) or the official
Qwen organisation on Hugging Face (https://huggingface.co/Qwen).

## Step 6. Run the app

```powershell
streamlit run app.py
```
The browser opens at http://localhost:8501. The page header shows `v0.8.0`.

### Tab 1: Market & Masterframe
1. Pick the market. Nothing is preset: news languages and the country's names come from CLDR.
2. Recommended once per market: **GeoNames** (Market onboarding, step 2) adds local spellings of the places, so Arabic
   or French searches use local place names. Optionally run the **news coverage test** and save the languages that work.
3. Upload the Masterframe (any layout; pick the sheet if asked; the header row is found automatically).
4. In "Knowledge-base preprocessing" confirm:
   - **Client / confidential columns**: found from client tags and words like custom. Remove a column from the list only
     if it holds public place names you want searched.
   - **Notes / check columns**, the **scope filter** (off by default when it would drop more than half the rows) and the
     **store-count column**.
   - **Reporting unit** and **geography levels** (coarse to fine).
   - **Admin words to strip** from the end of place names (detected; remove any that belong to real names).
5. Click **Build geography knowledge base**, then **Remember these choices** so the next upload for this market starts
   from them (saved on this machine in `data/profiles/`).

### Tab 2: Shoptypes
1. Choose **Upload definitions file** and upload the market's outlet definitions in any layout: a workbook or CSV, a Word
   document ("Name: definition"), or a deck (one slide per outlet, or an embedded workbook).
2. Read the notes (missing codes, duplicates) and fill any missing OTYPE codes in the table.
3. **Check:** the outlet knowledge base lists each outlet type with a channel and its search words.

### Tab 3: Period & Queries
1. Set the period, pick reporting units and outlet types, keep the default families, pick the languages.
2. Click **Generate knowledge-base queries**. **Check:** the query count and the per-unit table appear.

### Tab 4: News Evidence
1. Provider `rss` first (free). Use `hybrid` only with a SerpApi budget, and keep `Max SerpApi calls` small.
2. Click **Run enabled queries**. Read the metrics, "What each source contributed" and "Evidence by reporting unit".
3. **LLM evidence review (preview)**: pick the model (Azure or Qwen), the number of stories (start with 10), and
   optionally the NIQ change direction, then click **Run LLM review**.
   **Check:** a table per unit x outlet type with INCREASE / DECREASE / INCONCLUSIVE, the comparison, the recommendation,
   and a story-level table (COUNTED / REVIEW / REJECTED with the failed checks). Download the CSV for the review pack.
4. AI Mode check: optional, it costs 1 SerpApi credit per prompt.

### Tabs 5 and 6
Tab 5 fetches World Bank indicators (country-level context only). Tab 6 shows whether the keys and CA bundle are set.

## Step 7. Build the gold set and measure quality

1. Write a cases file like `tools/feasibility_cases_example.csv`: one row per unit x outlet type x period, with the
   expected direction from the NUE, plus at least 6 `none` control units.
2. Dry run first (no credit used): `python tools/feasibility_test.py --cases my_cases.csv --dry-run`
3. Real run with a hard credit stop: `python tools/feasibility_test.py --cases my_cases.csv --credit-limit 150`
4. Label `labels_template.csv` (1 = relevant or true, 0 = not), then
   `python tools/feasibility_test.py --score data/exports/feasibility_<stamp>/labels_template.csv`.
5. Targets proposed in the design doc: quote validity ≥ 98%, event precision ≥ 85%, control false-evidence ≤ 10%.

## Step 8. Any other market

There is nothing to add to the code. Pick the market, upload its Masterframe and definitions, confirm the choices in tab 1
and click **Remember these choices**. To share choices with a colleague, send them the market's file from `data/profiles/`.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Masterframe columns are "Unnamed: 1, 2..." | Wrong sheet chosen | Pick the data sheet in tab 1 |
| Reporting unit is a client grouping | A client column was not recognised | Add it to the client list in tab 1, pick the unit, click Remember |
| Upload is slow (over 30 s) | Large workbook | Convert it with `tools/prepare_masterframe.py` |
| 0 articles on RSS | Wrong language for the edition, or a proxy problem | Use the profile's languages; run the coverage test; check tab 6 |
| LLM review stops at the first story | Key, network or token cap | Read the `error` column; run `tools/check_llm.py` |
| Many REVIEW stories | Checks failed (place outside the unit, date outside the period) | Expected for loose matches; read `failed_checks` |

## What is still open after v0.9.1
- RES codes where the definition files have none (fill them in tab 2).
- Publisher allowlists per country (`publisher_allowlist` in the country JSON raises the source tier).
- IMF / central-bank indicators provider, Tavily and aggregator providers, the gold set, the cloud move, and the
  legal and cybersecurity answers listed in the design doc.
