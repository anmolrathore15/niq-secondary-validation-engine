"""Monthly SerpApi ledger (data/cache/provider_usage.json), shared by every SerpApi engine.

Every paid call is recorded before it is sent, so a crash never under-counts. The ledger
also keeps a per-engine breakdown (google_news, google_ai_mode).
"""

import json
import os
from datetime import date
from pathlib import Path

PATH = Path('data/cache/provider_usage.json')


def _load():
    month = date.today().strftime('%Y-%m')
    if PATH.exists():
        try:
            d = json.loads(PATH.read_text())
        except ValueError:
            d = {}
        if d.get('month') == month:
            d.setdefault('by_engine', {})
            return d
    return {'month': month, 'serpapi_attempted_calls': 0, 'serpapi_successful_calls': 0, 'by_engine': {}}


def _save(d):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(json.dumps(d))


def monthly_budget():
    return int(os.getenv('SERPAPI_MONTHLY_BUDGET', '225'))


def check_and_record_attempt(engine='google_news'):
    d = _load()
    if d['serpapi_attempted_calls'] >= monthly_budget():
        raise RuntimeError('Configured monthly SerpApi budget reached (SERPAPI_MONTHLY_BUDGET).')
    d['serpapi_attempted_calls'] += 1
    d['by_engine'][engine] = d['by_engine'].get(engine, 0) + 1
    _save(d)
    return d


def record_success():
    d = _load()
    d['serpapi_successful_calls'] += 1
    _save(d)
    return d


def status():
    return _load()


def check_and_record_provider(provider, budget):
    """Monthly ledger for other paid sources (e.g. Tavily), kept apart from the SerpApi counts.
    Recorded before the call is sent, so a crash never under-counts."""
    d = _load()
    others = d.setdefault('others', {})
    used = int(others.get(provider, 0))
    if used >= int(budget):
        raise RuntimeError(f'Configured monthly {provider} budget reached ({used}/{budget}).')
    others[provider] = used + 1
    _save(d)
    return d


def provider_used(provider):
    return int(_load().get('others', {}).get(provider, 0))
