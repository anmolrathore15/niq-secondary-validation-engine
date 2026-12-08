"""Chat-completion client for the agentic layer: Azure OpenAI (CIS key) or any OpenAI-compatible server (Qwen).

Backends
  azure             AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY, AZURE_OPENAI_DEPLOYMENT,
                    AZURE_OPENAI_API_VERSION ('v1' = the /openai/v1 route; a date such as
                    '2025-04-01-preview' = the /openai/deployments/<name> route)
  openai_compatible LLM_FALLBACK_BASE_URL (vLLM: http://host:8000/v1, Ollama: http://localhost:11434/v1,
                    Amazon Bedrock: https://bedrock-runtime.<region>.amazonaws.com/openai/v1,
                    DeepInfra: https://api.deepinfra.com/v1/openai),
                    LLM_FALLBACK_MODEL, LLM_FALLBACK_API_KEY (optional), and optional
                    LLM_FALLBACK_REASONING (auto/true/false), LLM_FALLBACK_REASONING_EFFORT (e.g. low),
                    LLM_FALLBACK_JSON_MODE (schema/json_object/prompt), LLM_FALLBACK_MAX_OUTPUT_TOKENS

The client only accepts ContextPacket-built messages (see context.py), never raw strings from the UI.
The API key is never logged or returned.
"""

import json
import os
import re
import time
from dataclasses import dataclass, field

from src.core.http import build_session


REASONING_PREFIXES = ('gpt-5', 'o1', 'o3', 'o4')
REASONING_NAMES = ('amazon.ergo', 'amazon/ergo', 'ergo-1')  # Amazon Ergo always reasons


def is_reasoning_model(model):
    """GPT-5.x, o-series and Amazon Ergo reject temperature and want max_completion_tokens."""
    m = str(model or '').strip().lower()
    return m.startswith(REASONING_PREFIXES) or any(n in m for n in REASONING_NAMES)


def env_flag(name, default='auto'):
    """'true'/'false'/'auto' from .env as True/False/None."""
    v = os.getenv(name, default).strip().lower()
    return True if v in ('1', 'true', 'yes', 'on') else False if v in ('0', 'false', 'no', 'off') else None


THINK = re.compile(r'<think>.*?</think>', re.S | re.I)
FENCE = re.compile(r'^```(?:json)?\s*|\s*```$', re.I)


def clean_json_text(text):
    """Drop <think> blocks and code fences some open models add around their JSON."""
    t = FENCE.sub('', THINK.sub('', text or '').strip()).strip()
    if not t.startswith('{') and '{' in t and t.rstrip().endswith('}'):
        t = t[t.index('{') :]
    return t


def looks_like_gateway(url):
    """True for a company LLM gateway rather than an Azure OpenAI resource URL."""
    host = str(url or '').split('//')[-1].split('/')[0].lower()
    return bool(host) and not host.endswith(
        ('openai.azure.com', 'cognitiveservices.azure.com', 'services.ai.azure.com')
    )


class LLMError(RuntimeError):
    """A failed call with a plain-language reason (`kind`) the check script can print."""

    def __init__(self, kind, message, status=None):
        super().__init__(message)
        self.kind, self.status = kind, status


REASONS = {
    401: ('AUTH', 'Key rejected: expired, revoked, or for a different resource.'),
    403: ('FORBIDDEN', 'Key accepted but access denied (network rule, role, or region).'),
    404: ('NOT_FOUND', 'Endpoint, deployment name or API version is wrong.'),
    408: ('TIMEOUT', 'The service timed out.'),
    429: ('QUOTA', 'Rate limit or quota reached for this deployment.'),
}


@dataclass
class LLMResult:
    text: str
    data: dict | None
    model: str
    latency_s: float
    usage: dict = field(default_factory=dict)
    raw_finish: str = ''


@dataclass
class LLMConfig:
    backend: str
    base_url: str
    model: str
    api_key: str = ''
    api_version: str = 'v1'
    timeout: float = 90
    max_output_tokens: int = 1500
    send_temperature: bool = False  # reasoning models (GPT-5.x) reject temperature; Qwen accepts 0
    auth: str = 'bearer'  # fallback/gateway auth header: 'bearer' (Authorization: Bearer) or 'api-key'
    reasoning: bool = False  # send max_completion_tokens (+ reasoning_effort) instead of max_tokens
    reasoning_effort: str = ''  # e.g. 'low' for Amazon Ergo ('none' is rejected by Ergo)
    json_mode: str = 'schema'  # 'schema' (strict json_schema), 'json_object', or 'prompt' (schema in prompt)

    @classmethod
    def azure(cls):
        return cls(
            'azure',
            os.getenv('AZURE_OPENAI_ENDPOINT', '').rstrip('/'),
            os.getenv('AZURE_OPENAI_DEPLOYMENT', 'gpt-5.6-luna'),
            os.getenv('AZURE_OPENAI_API_KEY', ''),
            os.getenv('AZURE_OPENAI_API_VERSION', 'v1'),
        )

    @classmethod
    def fallback(cls):
        """Any OpenAI-compatible server: a local Qwen (vLLM / Ollama) or a company LLM gateway."""
        model = os.getenv('LLM_FALLBACK_MODEL', '')
        flag = env_flag('LLM_FALLBACK_REASONING')
        reasoning = is_reasoning_model(model) if flag is None else flag
        default_out = '8192' if reasoning else '1500'  # reasoning tokens share the output budget
        mode = os.getenv('LLM_FALLBACK_JSON_MODE', 'schema').strip().lower() or 'schema'
        return cls(
            'openai_compatible',
            os.getenv('LLM_FALLBACK_BASE_URL', '').rstrip('/'),
            model,
            os.getenv('LLM_FALLBACK_API_KEY', ''),
            timeout=float(os.getenv('LLM_FALLBACK_TIMEOUT', '120')),
            max_output_tokens=int(os.getenv('LLM_FALLBACK_MAX_OUTPUT_TOKENS', default_out)),
            send_temperature=not reasoning,
            auth=os.getenv('LLM_FALLBACK_AUTH', 'bearer').strip().lower() or 'bearer',
            reasoning=reasoning,
            reasoning_effort=os.getenv('LLM_FALLBACK_REASONING_EFFORT', '').strip().lower(),
            json_mode=mode if mode in ('schema', 'json_object', 'prompt') else 'schema',
        )

    def missing(self):
        need = {'base_url': self.base_url, 'model': self.model}
        if self.backend == 'azure':
            need['api_key'] = self.api_key
        return [k for k, v in need.items() if not v]


class LLMClient:
    def __init__(self, config, session=None):
        self.cfg = config
        self.session = session or build_session()
        self.tokens_in = self.tokens_out = 0
        self.schema_downgraded = False

    # -- request shaping (pure, unit-tested) -------------------------------------------------
    def url(self):
        c = self.cfg
        if c.backend == 'azure':
            if c.api_version in ('', 'v1'):
                return f'{c.base_url}/openai/v1/chat/completions'
            return f'{c.base_url}/openai/deployments/{c.model}/chat/completions?api-version={c.api_version}'
        return f'{c.base_url}/chat/completions'

    def headers(self):
        h = {'Content-Type': 'application/json'}
        if self.cfg.backend == 'azure' or (self.cfg.api_key and self.cfg.auth == 'api-key'):
            h['api-key'] = self.cfg.api_key
        elif self.cfg.api_key:
            h['Authorization'] = f'Bearer {self.cfg.api_key}'
        return h

    def body(self, messages, schema=None, schema_name='result'):
        # GPT-5.x (Azure or a gateway) wants max_completion_tokens; vLLM/Ollama servers read max_tokens
        c = self.cfg
        reasoning = c.backend == 'azure' or c.reasoning or is_reasoning_model(c.model)
        key = 'max_completion_tokens' if reasoning else 'max_tokens'
        if schema is not None and c.json_mode != 'schema':
            messages = with_schema_note(messages, schema)
        b = {'messages': messages, key: c.max_output_tokens}
        if reasoning and c.reasoning_effort:
            b['reasoning_effort'] = c.reasoning_effort
        if self.cfg.backend != 'azure' or self.cfg.api_version in ('', 'v1'):
            b['model'] = self.cfg.model
        if self.cfg.send_temperature:
            b['temperature'] = 0
        if schema is not None and c.json_mode == 'schema':
            b['response_format'] = {
                'type': 'json_schema',
                'json_schema': {'name': schema_name, 'schema': schema, 'strict': True},
            }
        elif schema is not None and c.json_mode == 'json_object':
            b['response_format'] = {'type': 'json_object'}
        return b

    # -- call --------------------------------------------------------------------------------
    def chat(self, messages, schema=None, schema_name='result', budget=None):
        """One call. `budget` (optional TokenBudget) is charged after the call and refuses once spent."""
        if budget is not None:
            budget.check()
        t0 = time.monotonic()
        try:
            r = self.session.post(
                self.url(),
                headers=self.headers(),
                timeout=self.cfg.timeout,
                data=json.dumps(self.body(messages, schema, schema_name)),
            )
        except Exception as e:  # SSL, proxy, DNS
            raise LLMError('NETWORK', f'{type(e).__name__}: {str(e)[:200]} (check proxy and CA bundle)') from e
        latency = time.monotonic() - t0
        if (
            r.status_code == 400
            and schema is not None
            and self.cfg.json_mode == 'schema'
            and self.cfg.backend != 'azure'
        ):
            # Some hosts (Bedrock, small vLLM builds) reject strict json_schema: retry once with json_object.
            self.cfg.json_mode = 'json_object'
            self.schema_downgraded = True
            return self.chat(messages, schema, schema_name, budget)
        if not r.ok:
            kind, why = REASONS.get(r.status_code, ('HTTP', f'HTTP {r.status_code}'))
            detail = ''
            try:
                err = r.json().get('error', {})
                detail = f' [{err.get("code", "")}] {str(err.get("message", ""))[:200]}'
            except ValueError:
                pass
            raise LLMError(kind, why + detail, r.status_code)
        body = r.json()
        choice = (body.get('choices') or [{}])[0]
        text = ((choice.get('message') or {}).get('content') or '').strip()
        usage = body.get('usage') or {}
        self.tokens_in += int(usage.get('prompt_tokens', 0) or 0)
        self.tokens_out += int(usage.get('completion_tokens', 0) or 0)
        if budget is not None:
            budget.charge(usage)
        data = None
        if schema is not None:
            try:
                data = json.loads(clean_json_text(text))
            except ValueError as e:
                raise LLMError('SCHEMA', f'Response is not valid JSON: {text[:120]!r}') from e
        return LLMResult(
            text, data, body.get('model', self.cfg.model), round(latency, 2), usage, choice.get('finish_reason', '')
        )


def with_schema_note(messages, schema):
    """For hosts without strict JSON schema: state the schema in the system message.
    Code still verifies every field afterwards (extract.verify), so this only shapes the output."""
    note = '\n\nReply with one JSON object only, no other text, matching this JSON schema:\n' + json.dumps(
        schema, ensure_ascii=False
    )
    out = [dict(m) for m in messages]
    for m in out:
        if m.get('role') == 'system':
            m['content'] = str(m.get('content', '')) + note
            return out
    return [{'role': 'system', 'content': note.strip()}] + out


class TokenBudget:
    """Hard per-run token cap for LLM calls (the CreditGuard idea applied to tokens)."""

    def __init__(self, max_tokens):
        self.max_tokens, self.used = int(max_tokens), 0

    @classmethod
    def from_env(cls):
        return cls(int(os.getenv('LLM_MAX_TOKENS_PER_RUN', '400000')))

    def check(self):
        if self.used >= self.max_tokens:
            raise LLMError('BUDGET', f'Run token budget of {self.max_tokens:,} reached.')

    def charge(self, usage):
        self.used += int(
            usage.get('total_tokens') or (usage.get('prompt_tokens', 0) or 0) + (usage.get('completion_tokens', 0) or 0)
        )
