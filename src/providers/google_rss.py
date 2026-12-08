import os
import time
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from defusedxml import ElementTree as ET
from src.core.http import build_session
from src.core.models import Article
from src.storage import cache


class Strip(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, d):
        self.parts.append(d)


def clean_html(v):
    p = Strip()
    p.feed(v or '')
    return ' '.join(' '.join(p.parts).split())


class GoogleRssProvider:
    URL = 'https://news.google.com/rss/search'

    def __init__(self, timeout=30):
        self.timeout = timeout
        self.session = build_session()
        self.last = 0.0
        self.from_cache = False

    def search(self, query, country, language, locale):
        key = cache.key_for('google_rss', query, f'{country}|{locale}', language)
        hit = cache.get(key)
        self.from_cache = hit is not None
        if hit is not None:
            return cache.load_articles(hit)
        wait = float(os.getenv('RSS_MIN_INTERVAL_SECONDS', '1.5')) - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        r = self.session.get(
            self.URL,
            params={'q': query, 'hl': locale, 'gl': country, 'ceid': f'{country}:{language}'},
            timeout=self.timeout,
        )
        self.last = time.monotonic()
        r.raise_for_status()
        root = ET.fromstring(r.content)
        out = []
        for item in root.findall('./channel/item'):
            src = item.find('source')
            pub = item.findtext('pubDate')
            dt = None
            if pub:
                try:
                    dt = parsedate_to_datetime(pub)
                except (TypeError, ValueError):
                    pass
            out.append(
                Article(
                    'google_rss',
                    item.findtext('title', '').strip(),
                    item.findtext('link', '').strip(),
                    src.text.strip() if src is not None and src.text else None,
                    dt,
                    clean_html(item.findtext('description')),
                    query,
                    language,
                    country,
                    ['google_rss'],
                )
            )
        cache.put(key, cache.dump_articles(out))
        return out
