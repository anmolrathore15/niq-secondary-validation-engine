"""Hard credit limits for SerpApi (google_news and google_ai_mode both cost 1 search per call).

Three independent stops, checked before every paid call:
1. the run limit (e.g. --credit-limit 150 in the feasibility script, or the app's per-run box);
2. the monthly ledger limit (SERPAPI_MONTHLY_BUDGET in .env);
3. the live account balance from SerpApi's free Account API, read once at start.
Cached answers never reach the guard, so they are free.
"""

import os

from src.core.http import build_session
from src.storage.usage import check_and_record_attempt, record_success

ACCOUNT_URL = 'https://serpapi.com/account.json'


class CreditLimitReached(RuntimeError):
    pass


def account_status(api_key=None, session=None, timeout=20):
    """Plan and remaining searches from the free Account API (does not use a search).
    The API key in the response is dropped so it is never logged."""
    key = api_key or os.getenv('SERPAPI_API_KEY')
    if not key:
        raise ValueError('SERPAPI_API_KEY is missing from .env')
    r = (session or build_session()).get(ACCOUNT_URL, params={'api_key': key}, timeout=timeout)
    r.raise_for_status()
    body = r.json()
    keep = (
        'plan_name',
        'searches_per_month',
        'plan_searches_left',
        'extra_credits',
        'total_searches_left',
        'this_month_usage',
        'this_hour_searches',
        'account_rate_limit_per_hour',
    )
    return {k: body.get(k) for k in keep}


class CreditGuard:
    """Counts paid calls in this run and refuses the call that would exceed the limit."""

    def __init__(self, limit, searches_left=None, safety_margin=0):
        self.limit = int(limit)
        if searches_left is not None:
            self.limit = max(0, min(self.limit, int(searches_left) - int(safety_margin)))
        self.used = 0
        self.by_engine = {}

    @property
    def remaining(self):
        return max(0, self.limit - self.used)

    def charge(self, engine):
        """Call right before a paid request. Raises instead of spending past any limit."""
        if self.used >= self.limit:
            raise CreditLimitReached(f'Run credit limit reached ({self.used}/{self.limit}); no further SerpApi calls.')
        check_and_record_attempt(engine)  # monthly ledger stop
        self.used += 1
        self.by_engine[engine] = self.by_engine.get(engine, 0) + 1

    @staticmethod
    def success():
        record_success()
