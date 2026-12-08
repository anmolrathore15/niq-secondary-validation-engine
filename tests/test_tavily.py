import pytest

from src.providers import tavily as tv


def test_plain_query_strips_google_operators():
    q = '(Tanger OR Tetouan OR "Sidi Kacem") ("supermarché" OR "grande surface") after:2025-01-01 before:2026-01-01'
    assert tv.plain_query(q) == 'Tanger Tetouan Sidi Kacem supermarché grande surface'


def test_dates_and_domains():
    assert tv.parse_date('2025-03-12T10:00:00Z').year == 2025
    assert tv.parse_date('Wed, 12 Mar 2025 10:00:00 GMT').month == 3
    assert tv.parse_date('garbage') is None
    assert tv.domain('https://www.le360.ma/economie/x') == 'le360.ma'


class Resp:
    ok, status_code = True, 200

    def json(self):
        return {
            'results': [
                {
                    'title': 'Marjane opens in Tanger',
                    'url': 'https://www.le360.ma/a',
                    'content': 'Marjane opened a hypermarket in Tanger',
                    'published_date': '2025-05-01',
                },
                {'title': 'dup', 'url': 'https://www.le360.ma/a'},
            ]
        }


class Sess:
    def __init__(self):
        self.calls = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((url, json, headers))
        return Resp()


def test_search_builds_news_request_counts_credit_and_caches(tmp_path, monkeypatch):
    monkeypatch.setattr(tv.cache, 'CACHE', tmp_path)
    monkeypatch.setattr('src.storage.usage.PATH', tmp_path / 'usage.json')
    monkeypatch.setenv('TAVILY_API_KEY', 'tvly-test')
    p = tv.TavilyProvider(include_domains=['le360.ma'])
    p.session = Sess()
    out = p.search('(Tanger) hypermarché after:2025-01-01', 'ma', 'fr', '2025-01-01', '2025-12-31')
    assert len(out) == 1 and out[0].source == 'le360.ma' and out[0].provider == 'tavily'
    _, body, headers = p.session.calls[0]
    assert body['topic'] == 'news' and body['start_date'] == '2025-01-01' and body['include_domains'] == ['le360.ma']
    assert headers['Authorization'] == 'Bearer tvly-test' and 'after:' not in body['query']
    from src.storage.usage import provider_used

    assert provider_used('tavily') == 1
    again = p.search('(Tanger) hypermarché after:2025-01-01', 'ma', 'fr', '2025-01-01', '2025-12-31')
    assert p.from_cache and len(again) == 1 and len(p.session.calls) == 1 and provider_used('tavily') == 1


def test_monthly_budget_stops_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(tv.cache, 'CACHE', tmp_path)
    monkeypatch.setattr('src.storage.usage.PATH', tmp_path / 'usage.json')
    monkeypatch.setenv('TAVILY_API_KEY', 'k')
    monkeypatch.setenv('TAVILY_MONTHLY_BUDGET', '0')
    p = tv.TavilyProvider()
    p.session = Sess()
    with pytest.raises(RuntimeError, match='budget'):
        p.search('x', 'ma', 'fr')
    assert p.session.calls == []


def test_stories_handle_articles_without_dates():
    import pandas as pd
    from src.evidence.stories import assign_stories

    df = pd.DataFrame(
        {
            'title': [
                'Marjane opens hypermarket in Tanger',
                'Marjane opens new hypermarket in Tanger',
                'Carrefour closes store in Rabat',
            ],
            'published_at': [pd.Timestamp('2025-05-01', tz='UTC'), pd.NaT, pd.Timestamp('2025-06-01', tz='UTC')],
            'places': ['Tanger', 'Tanger', 'Rabat'],
            'source': ['a', 'b', 'c'],
        }
    )
    out = assign_stories(df)
    assert out.story_id.nunique() == 2
