# Agentic layer: LLM extraction with code verification

`src/llm/` adds an LLM step that reads each story and returns a structured event record. Code checks every
field before it counts. The verdict (increase / decrease / inconclusive) is computed in code, never by the model.

| File | Role |
|---|---|
| `prompts/llm_prompts.yaml` | All prompt text, versioned; a missing key fails loudly |
| `src/llm/client.py` | Azure OpenAI (CIS key) or any OpenAI-compatible server (Qwen on vLLM/Ollama); JSON-schema output; token budget |
| `src/llm/context.py` | Case card + story rendered from the prompt file; story text treated as untrusted; egress guard blocks client values |
| `src/llm/extract.py` | Strict schema; `verify()` checks quote, event words, place roll-up, period, store count, outlet type, rules agreement |
| `src/llm/direction.py` | Weighted story vote -> INCREASE / DECREASE / INCONCLUSIVE; compare with the NIQ change; recommendation |
| `tools/check_llm.py` | Smoke test for the CIS key and the Qwen fallback, on fictional stories only |

Check a connection (fill the matching `.env` lines first):
```
python tools/check_llm.py                 # Azure only
python tools/check_llm.py --backend both  # Azure + Qwen fallback
```
Failure reasons are printed in plain words: AUTH (key expired or wrong resource), NOT_FOUND (deployment name or
API version; the script retries the other route), QUOTA, NETWORK (proxy / CA bundle).

## Model routes

One client (`src/llm/client.py`) speaks the OpenAI-compatible chat API, so a route is only a set of `.env` lines.

| Route | `.env` lines | Notes |
|---|---|---|
| Azure OpenAI resource | `AZURE_OPENAI_*` | `AZURE_OPENAI_API_VERSION=v1` or a dated version |
| Company LLM gateway (LiteLLM) | `LLM_FALLBACK_*` | Bearer auth; GPT-5.x needs `max_completion_tokens` (handled) |
| Amazon Ergo on Amazon Bedrock | Preset A in `.env.example` | Always reasons: `LLM_FALLBACK_REASONING_EFFORT=low`, 8,192+ output tokens |
| Ornith 1.5 on a hosted provider | Preset B in `.env.example` | `LLM_FALLBACK_JSON_MODE=json_object` if the host rejects strict schema |
| Qwen on the laptop (Ollama / vLLM) | `LLM_FALLBACK_BASE_URL=http://localhost:11434/v1` | Free; needs IT approval to install |

If a host rejects strict JSON schema, the client retries once with `json_object` and states the schema in the prompt.
`<think>` blocks and code fences around the JSON are removed before parsing. Code still verifies every field.

## Safety design

| Control | Where |
|---|---|
| Case card never contains the NIQ count or the expected direction | `src/llm/context.py` |
| Confidential values cannot leave in a prompt (egress guard) | `src/llm/context.py` |
| Article text is untrusted data; injection phrases are flagged | `src/llm/context.py` |
| Strict output schema; the evidence quote must appear word for word in the article | `src/llm/extract.py` |
| Place, date, count and outlet checks; rule and LLM disagreements flagged | `src/llm/extract.py` |
| Direction computed in code from weighted, deduplicated stories | `src/llm/direction.py` |
| Hard token budget per run (`LLM_MAX_TOKENS_PER_RUN`) | `src/llm/client.py` |
| Secrets removed from every error message; TLS always verified | `src/core/http.py` |
