import os
from datetime import datetime, timezone
from src.core.http import build_session
from src.core.models import Article
from src.storage import cache
from src.storage.usage import check_and_record_attempt, record_success

VALID = {'ar', 'de', 'en', 'es', 'fr', 'it', 'nl', 'pt', 'tr'}


def parse_date(v):
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace('Z', '+00:00'))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def source(v):
    return (v.get('name') or v.get('title')) if isinstance(v, dict) else (str(v) if v else None)


class SerpApiProvider:
    URL = 'https://serpapi.com/search.json'

    def __init__(self, api_key=None, timeout=30, guard=None):
        self.guard = guard
        self.key = api_key or os.getenv('SERPAPI_API_KEY')
        self.last_note = ''
        self.from_cache = False
        self.timeout = timeout
        self.session = build_session()
        if not self.key:
            raise ValueError('SERPAPI_API_KEY is missing from .env')

    def search(self, query, country, language):
        language = language.strip().lower()
        country = country.strip().lower()
        if language not in VALID:
            raise ValueError('Use a valid short language code such as en, fr, or ar.')
        if len(country) != 2 or not country.isalpha():
            raise ValueError('Google country code must contain two letters.')
        key = cache.key_for('serpapi', query, country, language)
        hit = cache.get(key)
        self.from_cache = hit is not None
        if hit is not None:
            self.last_note = 'from cache (no credit used)'
            return cache.load_articles(hit)
        if self.guard is not None:
            self.guard.charge('google_news')
        else:
            check_and_record_attempt('google_news')
        r = self.session.get(
            self.URL,
            params={'engine': 'google_news', 'q': query, 'gl': country, 'hl': language, 'api_key': self.key},
            timeout=self.timeout,
        )
        if not r.ok:
            try:
                msg = r.json().get('error', 'Provider error')
            except ValueError:
                msg = 'Provider error'
            raise RuntimeError(f'SerpApi HTTP {r.status_code}: {msg}')
        record_success()
        out = []
        seen = set()
        body = r.json()
        results = body.get('news_results') or []
        meta = body.get('search_metadata') or {}
        self.last_note = body.get('error') or ('' if results else f'no news_results (status {meta.get("status", "?")})')
        for x in results:
            if not isinstance(x, dict):
                continue
            candidates = x.get('stories') if isinstance(x.get('stories'), list) else [x]
            for y in candidates:
                title = str(y.get('title') or '').strip()
                url = str(y.get('link') or '').strip()
                if not title or not url or (title.casefold(), url) in seen:
                    continue
                seen.add((title.casefold(), url))
                out.append(
                    Article(
                        'serpapi_google_news',
                        title,
                        url,
                        source(y.get('source') or x.get('source')),
                        parse_date(y.get('iso_date') or x.get('iso_date')),
                        y.get('snippet') or y.get('date'),
                        query,
                        language,
                        country.upper(),
                        ['serpapi_google_news'],
                    )
                )
        cache.put(key, cache.dump_articles(out))
        return out
