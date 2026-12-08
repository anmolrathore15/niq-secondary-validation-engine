"""Disk cache for provider responses (data/cache/*.json).

An identical query (provider, query text, country, language) inside the TTL is
answered from disk: instant for RSS, and no SerpApi credit is spent.
Set CACHE_TTL_HOURS=0 in .env to disable.
"""

import hashlib
import json
import os
import time
from datetime import datetime
from pathlib import Path

CACHE = Path('data/cache')
CACHE.mkdir(parents=True, exist_ok=True)
RAW_FIELDS = (
    'provider',
    'title',
    'url',
    'source',
    'published_at',
    'snippet',
    'query',
    'language',
    'country',
    'discovered_by',
)


def ttl_hours():
    try:
        return float(os.getenv('CACHE_TTL_HOURS', '24'))
    except ValueError:
        return 24.0


def key_for(provider, query, country, language):
    return hashlib.sha256('|'.join([provider, query, country, language]).encode()).hexdigest()


def get(key, ttl=None):
    ttl = ttl_hours() if ttl is None else ttl
    p = CACHE / f'{key}.json'
    if ttl <= 0 or not p.exists() or time.time() - p.stat().st_mtime > ttl * 3600:
        return None
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def put(key, value):
    if ttl_hours() > 0:
        (CACHE / f'{key}.json').write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')


def dump_articles(articles):
    out = []
    for a in articles:
        d = {f: getattr(a, f) for f in RAW_FIELDS}
        d['published_at'] = a.published_at.isoformat() if a.published_at else None
        out.append(d)
    return out


def load_articles(rows):
    from src.core.models import Article

    out = []
    for d in rows:
        d = dict(d)
        d['published_at'] = datetime.fromisoformat(d['published_at']) if d.get('published_at') else None
        out.append(Article(**d))
    return out
