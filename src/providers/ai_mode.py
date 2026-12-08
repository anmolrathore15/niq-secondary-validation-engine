"""SerpApi Google AI Mode (engine=google_ai_mode): one prompt = one search credit.

Returns the answer text plus the references Google attached to it. The answer is never
used directly as evidence: src/evidence/ai_claims.py checks every claim against these
references and the same rules the news classifier uses.
"""

import json
import os

from src.core.http import build_session
from src.storage import cache
from src.storage.usage import check_and_record_attempt, record_success


def answer_text(body):
    """Markdown answer, or the text blocks joined when no markdown is returned."""
    md = body.get('reconstructed_markdown')
    if isinstance(md, str) and md.strip():
        return md.strip()
    parts = []

    def walk(blocks):
        for b in blocks if isinstance(blocks, list) else []:
            if not isinstance(b, dict):
                continue
            if isinstance(b.get('snippet'), str):
                parts.append(b['snippet'])
            if isinstance(b.get('table'), list):
                for row in b['table']:
                    if isinstance(row, list):
                        parts.append(' | '.join(str(c) for c in row))
            walk(b.get('list'))
            walk(b.get('text_blocks'))

    walk(body.get('text_blocks'))
    return '\n'.join(parts).strip()


def references(body):
    out, seen = [], set()
    for r in body.get('references') or []:
        if isinstance(r, dict) and r.get('link') and r['link'] not in seen:
            seen.add(r['link'])
            out.append(
                {
                    'index': r.get('index', len(out)),
                    'title': r.get('title') or '',
                    'link': r['link'],
                    'snippet': r.get('snippet') or '',
                    'source': r.get('source') or '',
                }
            )
    return out


class AiModeProvider:
    URL = 'https://serpapi.com/search.json'
    ENGINE = 'google_ai_mode'

    def __init__(self, api_key=None, guard=None, timeout=180):
        self.key = api_key or os.getenv('SERPAPI_API_KEY')
        if not self.key:
            raise ValueError('SERPAPI_API_KEY is missing from .env')
        self.guard, self.timeout, self.session = guard, timeout, build_session()
        self.from_cache = False

    def ask(self, prompt, country, language):
        """{'text', 'references', 'error', 'from_cache'} for one prompt."""
        country, language = str(country).strip().lower(), str(language).strip().lower()
        key = cache.key_for(self.ENGINE, prompt, country, language)
        hit = cache.get(key)
        self.from_cache = hit is not None
        if hit is not None:
            return {**hit, 'from_cache': True}
        if self.guard is not None:
            self.guard.charge(self.ENGINE)
        else:
            check_and_record_attempt(self.ENGINE)
        r = self.session.get(
            self.URL,
            params={'engine': self.ENGINE, 'q': prompt, 'gl': country, 'hl': language, 'api_key': self.key},
            timeout=self.timeout,
        )
        try:
            body = r.json()
        except ValueError:
            body = {'error': f'HTTP {r.status_code}: not JSON'}
        if not r.ok or 'error' in body:
            return {
                'text': '',
                'references': [],
                'error': str(body.get('error', f'HTTP {r.status_code}'))[:300],
                'from_cache': False,
            }
        record_success()
        out = {'text': answer_text(body), 'references': references(body), 'error': ''}
        if out['text']:  # do not cache empty answers
            cache.put(key, json.loads(json.dumps(out)))
        return {**out, 'from_cache': False}
