"""Tavily Search API (news topic) as an evidence source.

Tavily is a search engine for AI agents. It reads plain-language queries, not Google operators, so the
Google-style query is turned into plain words and the period goes into start_date / end_date.
Its results are open-web pages: they pass the same gates, scoring and story grouping as RSS and SerpApi.

Credits: a basic search costs 1 credit (free plan: 1,000 a month). Every paid call is counted before it is
sent against TAVILY_MONTHLY_BUDGET and the run limit; cached answers (CACHE_TTL_HOURS) cost nothing.
Set TAVILY_API_KEY in .env. TAVILY_INCLUDE_DOMAINS (comma-separated) limits results to trusted publishers.
"""

import os
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

from src.core.http import build_session
from src.core.models import Article
from src.storage import cache
from src.storage.usage import check_and_record_provider

URL = 'https://api.tavily.com/search'
PROVIDER = 'tavily'


def plain_query(query, max_chars=380):
    """'(Tanger OR Tetouan) ("supermarché" OR "grande surface") after:2025-01-01' -> 'Tanger Tetouan supermarché grande surface'."""
    q = re.sub(r'\b(?:after|before):\S+', ' ', str(query))
    q = re.sub(r'\bOR\b', ' ', q)
    q = re.sub(r'[()"]', ' ', q)
    q = ' '.join(q.split())
    if len(q) > max_chars:
        q = q[:max_chars].rsplit(' ', 1)[0]
    return q


def parse_date(value):
    if not value:
        return None
    s = str(value).strip()
    try:
        d = datetime.fromisoformat(s.replace('Z', '+00:00'))
    except ValueError:
        try:
            d = parsedate_to_datetime(s)
        except (TypeError, ValueError):
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def domain(url):
    host = urlparse(str(url)).netloc.lower()
    return host[4:] if host.startswith('www.') else host


class TavilyProvider:
    def __init__(self, api_key=None, timeout=40, max_results=20, include_domains=None):
        self.key = api_key or os.getenv('TAVILY_API_KEY')
        if not self.key:
            raise ValueError('TAVILY_API_KEY is missing from .env')
        env_domains = [d.strip() for d in os.getenv('TAVILY_INCLUDE_DOMAINS', '').split(',') if d.strip()]
        self.include_domains = list(include_domains or env_domains)
        self.timeout, self.max_results = timeout, int(max_results)
        self.session = build_session()
        self.last_note, self.from_cache = '', False

    def body(self, query, start=None, end=None):
        b = {
            'query': plain_query(query),
            'topic': 'news',
            'search_depth': 'basic',
            'max_results': self.max_results,
            'include_answer': False,
        }
        if start:
            b['start_date'] = str(start)[:10]
        if end:
            b['end_date'] = str(end)[:10]
        if self.include_domains:
            b['include_domains'] = self.include_domains
        return b

    def _post(self, body):
        check_and_record_provider(PROVIDER, int(os.getenv('TAVILY_MONTHLY_BUDGET', '900')))  # before sending
        return self.session.post(URL, json=body, headers={'Authorization': f'Bearer {self.key}'}, timeout=self.timeout)

    def search(self, query, country, language, start=None, end=None):
        self.last_note = ''
        body = self.body(query, start, end)
        key = cache.key_for(
            PROVIDER,
            f'{body["query"]}|{body.get("start_date")}|{body.get("end_date")}|{",".join(self.include_domains)}',
            country,
            language,
        )
        hit = cache.get(key)
        self.from_cache = hit is not None
        if hit is not None:
            self.last_note = 'from cache (no credit used)'
            return cache.load_articles(hit)
        r = self._post(body)
        if r.status_code == 400 and ('start_date' in body or 'end_date' in body):
            # date filter not accepted for this request: retry without it; the period gate still applies
            body = {k: v for k, v in body.items() if k not in ('start_date', 'end_date')}
            r = self._post(body)
            self.last_note = 'date filter not accepted; period checked by the app'
        if not r.ok:
            try:
                msg = (
                    (r.json().get('detail') or {}).get('error')
                    if isinstance(r.json().get('detail'), dict)
                    else r.json().get('detail') or r.json().get('error')
                )
            except ValueError:
                msg = ''
            raise RuntimeError(f'Tavily HTTP {r.status_code}: {msg or "provider error"}')
        data = r.json()
        out, seen = [], set()
        for x in data.get('results') or []:
            title, url = str(x.get('title') or '').strip(), str(x.get('url') or '').strip()
            if not title or not url or url in seen:
                continue
            seen.add(url)
            out.append(
                Article(
                    PROVIDER,
                    title,
                    url,
                    domain(url),
                    parse_date(x.get('published_date')),
                    str(x.get('content') or '')[:600],
                    query,
                    language,
                    str(country).upper(),
                    [PROVIDER],
                )
            )
        if not self.last_note.startswith('date filter'):
            self.last_note = '' if out else 'no results'
        cache.put(key, cache.dump_articles(out))
        return out
