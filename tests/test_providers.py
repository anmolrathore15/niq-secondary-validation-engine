from src.providers.google_rss import clean_html
from src.providers.serpapi import parse_date, source


def test_html_clean():
    assert clean_html('<a href="x">Title</a> - Source') == 'Title - Source'


def test_iso_date():
    assert parse_date('2026-11-11T12:22:00Z').year == 2026


def test_source_dict():
    assert source({'name': 'Publisher'}) == 'Publisher'


def test_serpapi_empty_note(monkeypatch):
    import src.providers.serpapi as sp

    class R:
        ok = True
        status_code = 200

        def json(self):
            return {
                'search_metadata': {'status': 'Success'},
                'error': "Google News hasn't returned any results for this query.",
            }

    monkeypatch.setattr(sp, 'check_and_record_attempt', lambda *a, **k: None)
    monkeypatch.setattr(sp, 'record_success', lambda: None)
    p = sp.SerpApiProvider(api_key='x')
    monkeypatch.setattr(p.session, 'get', lambda *a, **k: R())
    assert p.search('q', 'MA', 'fr') == [] and 'any results' in p.last_note


def test_rss_cache_skips_network(monkeypatch, tmp_path):
    import src.storage.cache as c
    import src.providers.google_rss as gr

    monkeypatch.setattr(c, 'CACHE', tmp_path)
    xml = b'<rss><channel><item><title>Marjane ouvre - Le360</title><link>https://x/1</link><pubDate>Mon, 02 Mar 2026 10:00:00 GMT</pubDate><source>Le360</source></item></channel></rss>'
    calls = []

    class R:
        content = xml

        def raise_for_status(self):
            pass

    p = gr.GoogleRssProvider()
    monkeypatch.setattr(p.session, 'get', lambda *a, **k: calls.append(1) or R())
    first = p.search('q', 'MA', 'fr', 'fr-MA')
    second = p.search('q', 'MA', 'fr', 'fr-MA')
    assert (
        len(calls) == 1
        and p.from_cache
        and second[0].title == first[0].title
        and second[0].published_at == first[0].published_at
    )


def test_serpapi_cache_uses_no_credit(monkeypatch, tmp_path):
    import src.storage.cache as c
    import src.providers.serpapi as sp

    monkeypatch.setattr(c, 'CACHE', tmp_path)
    credits = []
    monkeypatch.setattr(sp, 'check_and_record_attempt', lambda *a, **k: credits.append(1))
    monkeypatch.setattr(sp, 'record_success', lambda: None)

    class R:
        ok = True
        status_code = 200

        def json(self):
            return {
                'news_results': [
                    {'title': 'A', 'link': 'https://a', 'source': {'name': 'S'}, 'iso_date': '2026-03-01T00:00:00Z'}
                ]
            }

    p = sp.SerpApiProvider(api_key='x')
    monkeypatch.setattr(p.session, 'get', lambda *a, **k: R())
    p.search('q', 'MA', 'fr')
    p.search('q', 'MA', 'fr')
    assert len(credits) == 1 and p.from_cache
