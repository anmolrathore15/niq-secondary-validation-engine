# Security and data handling

## What must never be committed

- `.env` and any API key (SerpApi, Tavily, Azure, Bedrock, provider keys)
- Masterframes, codeframes and outlet definition files (`Inputs/`, `*.parquet`, `*masterframe*.xlsx`)
- Market settings saved by the app (`data/profiles/`), caches and exports
- Internal host names or certificates

`.gitignore`, the pre-commit secret scan and the CI secret scan are there to catch mistakes, but do not rely on them:
check your diff.

## If a key is exposed

1. Revoke or rotate it at the provider immediately.
2. Remove it from the repository history (the key stays in old commits until history is rewritten).
3. Tell the repository owner.

## How the tool handles data

- Inputs are uploaded at run time and stay on the machine running the app.
- LLM prompts contain only public news text and a case card (place names, outlet type, period). NIQ counts, expected
  directions and client values are blocked by the egress guard.
- Keys are read from the environment and removed from error messages.
- TLS verification is always on.

Before sending any article text to an outside provider, get IT and legal approval.

## Reporting a vulnerability

Do not open a public issue. Contact the repository owner directly.
