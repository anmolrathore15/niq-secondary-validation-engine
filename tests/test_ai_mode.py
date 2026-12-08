"""AI Mode source, claim checks, credit guard, source contribution and the feasibility script (offline)."""

from datetime import date, datetime, timezone

import pandas as pd
import pytest

from src.core.models import Article
from src.evidence.ai_claims import build_prompt, claim_dates, parse_claims, verify_claims
from src.evidence.evaluation import provider_contribution, case_metrics, summary, score_labels
from tests.conftest import market_profile
from src.storage.credits import CreditGuard, CreditLimitReached

MA = market_profile('MA')
CASE = {
    'country': 'Morocco',
    'unit': 'Casablanca',
    'places': ['Mohammedia'],
    'otype': 'Supermarket',
    'terms': ['supermarché'],
    'start': '2026-01-01',
    'end': '2026-06-30',
}
CTX = {
    'profile': MA,
    'country': 'Morocco',
    'aliases': ('Morocco', 'Maroc'),
    'brand_map': {},
    'place_idx': None,
    'terms': ['supermarché', 'supermarket'],
    'start': date(2026, 1, 1),
    'end': date(2026, 6, 30),
    'country_code': 'MA',
}
REFS = [
    {
        'title': 'Casablanca : Marjane ouvre un nouveau supermarché à Mohammedia',
        'link': 'https://le360.ma/eco/marjane-mohammedia',
        'snippet': "L'enseigne ouvre 2 supermarchés au Maroc en mars 2026.",
        'source': 'Le360',
    }
]

ANSWER = """Voici ce que j'ai trouvé :
EVENT | 2026-03-12 | opened | Marjane Market (supermarché) | Mohammedia | 2 | https://le360.ma/eco/marjane-mohammedia
EVENT | 2026-02 | opened | Carrefour Market | Mohammedia | Unknown | https://example.com/invented
| EVENT | 2024-05 | closed | Label'Vie | Casablanca | 1 | [Le360](https://le360.ma/eco/marjane-mohammedia) |
Le secteur est en croissance.
"""


def test_prompt_is_neutral_and_formatted():
    p = build_prompt(CASE, MA, ['fr', 'ar', 'en'])
    assert 'Casablanca' in p and 'Mohammedia' in p and 'NO VERIFIED EVENTS' in p and 'French, Arabic, English' in p
    for word in ('increase', 'decrease', 'NUE', 'expected'):
        assert word not in p


def test_parse_claims_lines_tables_links_and_abstention():
    claims, abst = parse_claims(ANSWER)
    assert len(claims) == 3 and not abst
    assert claims[0]['url'] == 'https://le360.ma/eco/marjane-mohammedia' and claims[0]['stores'] == '2'
    assert claims[2]['url'] == 'https://le360.ma/eco/marjane-mohammedia'  # markdown link inside a table row
    table = '| Date | Event | Chain or outlet type | Town | Stores | Source URL |\n|---|---|---|---|---|---|\n| 2026-04 | opened | BIM | Casablanca | 3 | https://x.ma/a |'
    assert len(parse_claims(table)[0]) == 1
    assert parse_claims('NO VERIFIED EVENTS') == ([], True)


def test_claim_dates():
    assert claim_dates('2026-03-12') == (date(2026, 3, 12), date(2026, 3, 12))
    assert claim_dates('2026-02') == (date(2026, 2, 1), date(2026, 2, 28))
    assert claim_dates('12/03/2026') == (date(2026, 3, 12), date(2026, 3, 12))
    assert claim_dates('2025') == (date(2025, 1, 1), date(2025, 12, 31)) and claim_dates('Unknown') is None


def test_verify_claims_guardrails():
    claims, _ = parse_claims(ANSWER)
    news = pd.DataFrame(
        [
            {
                'title': 'Marjane ouvre un nouveau supermarché à Mohammedia',
                'url': 'https://other.ma/x',
                'provider': 'google_rss',
                'include_default': True,
                'story_id': 4,
            }
        ]
    )
    out = {c['outlet']: c for c in verify_claims(claims, REFS, CASE, CTX, news)}
    good = out['Marjane Market (supermarché)']
    assert good['status'] == 'SUPPORTED' and good['numbers_ok'] and good['date_ok'] and good['direction'] == 'opening'
    assert good['corroborated_by'] == 'google_rss'
    assert (
        out['Carrefour Market']['status'] == 'UNSUPPORTED' and not out['Carrefour Market']['ref_found']
    )  # invented link
    old = out["Label'Vie"]
    assert old['status'] == 'UNSUPPORTED' and old['date_ok'] is False and old['direction'] == 'closure'


def test_wrong_place_and_missing_number_are_not_supported():
    c = [
        {
            'date': '2026-03',
            'event': 'opened',
            'outlet': 'Marjane',
            'place': 'Agadir',
            'stores': '2',
            'source': '',
            'url': REFS[0]['link'],
            'line': 'x',
        }
    ]
    assert verify_claims(c, REFS, CASE, CTX)[0]['status'] == 'UNSUPPORTED'
    c[0].update(place='Mohammedia', stores='7')
    assert verify_claims(c, REFS, CASE, CTX)[0]['status'] == 'PARTIAL'  # 7 not in the reference text


def test_credit_guard_limits(monkeypatch):
    g = CreditGuard(150, searches_left=20, safety_margin=5)
    assert g.limit == 15
    g = CreditGuard(2)
    g.charge('google_news')
    g.charge('google_ai_mode')
    with pytest.raises(CreditLimitReached):
        g.charge('google_news')
    assert g.used == 2 and g.by_engine == {'google_news': 1, 'google_ai_mode': 1}


def test_monthly_ledger_also_stops(monkeypatch):
    monkeypatch.setenv('SERPAPI_MONTHLY_BUDGET', '1')
    g = CreditGuard(10)
    g.charge('google_news')
    with pytest.raises(RuntimeError):
        g.charge('google_news')


class FakeResp:
    ok, status_code = True, 200

    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body


def test_ai_mode_provider_charges_once_then_cache(monkeypatch):
    from src.providers import ai_mode

    monkeypatch.setattr(ai_mode, 'record_success', lambda: None)
    g = CreditGuard(5)
    p = ai_mode.AiModeProvider(api_key='k', guard=g)
    calls = []
    body = {'reconstructed_markdown': ANSWER, 'references': [{**REFS[0], 'index': 0}]}
    monkeypatch.setattr(p.session, 'get', lambda *a, **k: calls.append(k['params']) or FakeResp(body))
    a1 = p.ask('prompt', 'MA', 'fr')
    a2 = p.ask('prompt', 'MA', 'fr')
    assert len(calls) == 1 and g.used == 1 and a2['from_cache'] and a1['references'][0]['link'] == REFS[0]['link']
    assert calls[0]['engine'] == 'google_ai_mode' and calls[0]['hl'] == 'fr' and calls[0]['gl'] == 'ma'


def test_provider_contribution_counts_unique_stories():
    df = pd.DataFrame(
        [
            {
                'title': 'a',
                'evidence_strength': 'STRONG',
                'include_default': True,
                'story_id': 1,
                'discovered_by': ['google_rss'],
            },
            {
                'title': 'b',
                'evidence_strength': 'MODERATE',
                'include_default': True,
                'story_id': 1,
                'discovered_by': ['serpapi_google_news'],
            },
            {
                'title': 'c',
                'evidence_strength': 'STRONG',
                'include_default': True,
                'story_id': 2,
                'discovered_by': ['serpapi_google_news'],
            },
            {
                'title': 'd',
                'evidence_strength': 'REVIEW',
                'include_default': True,
                'story_id': 3,
                'discovered_by': ['google_rss'],
            },
        ]
    )
    claims = [
        {'status': 'SUPPORTED', 'corroborated_by': ''},
        {'status': 'SUPPORTED', 'corroborated_by': 'google_rss'},
        {'status': 'UNSUPPORTED', 'corroborated_by': ''},
    ]
    t = provider_contribution(df, claims).set_index('source')
    assert t.loc['Google News RSS (free)', 'strong_moderate_stories'] == 1
    assert t.loc['Google News RSS (free)', 'stories_only_this_source'] == 0
    assert t.loc['SerpApi Google News', 'stories_only_this_source'] == 1
    assert t.loc['SerpApi Google AI Mode', 'stories_only_this_source'] == 1


def test_case_metrics_direction_and_summary():
    arts = pd.DataFrame(
        [
            {
                'title': 'Marjane ouvre un supermarché à Casablanca',
                'snippet': '',
                'evidence_strength': 'STRONG',
                'include_default': True,
                'story_id': 1,
            }
        ]
    )
    up = case_metrics({'case_id': 'A', 'expected_direction': 'up'}, arts, [], False, MA)
    ctrl = case_metrics({'case_id': 'B', 'expected_direction': 'none'}, arts.iloc[0:0], [], True, MA)
    assert up['direction_agrees'] is True and up['openings'] == 1 and ctrl['direction_agrees'] is True
    s = summary([up, ctrl], credits_used=6)
    assert (
        s['case_hit_rate'] == 1.0
        and s['control_false_evidence_rate'] == 0.0
        and s['credits_per_useful_evidence'] == 6.0
    )


def test_score_labels():
    lab = pd.DataFrame(
        [
            {'kind': 'article', 'case_id': 'A', 'status': 'STRONG', 'label': 1},
            {'kind': 'article', 'case_id': 'A', 'status': 'STRONG', 'label': 0},
            {'kind': 'claim', 'case_id': 'A', 'status': 'SUPPORTED', 'label': 1},
            {'kind': 'claim', 'case_id': 'A', 'status': 'UNSUPPORTED', 'label': 0},
        ]
    )
    s = score_labels(lab)
    assert s['precision_at_5'] == 0.5 and s['supported_claims_confirmed'] == 1.0 and s['made_up_claim_rate'] == 0.5


def test_feasibility_script_end_to_end_respects_credit_limit(monkeypatch, tmp_path):
    import tools.feasibility_test as ft
    from src.providers import google_rss, serpapi, ai_mode

    when = datetime(2025, 3, 2, tzinfo=timezone.utc)

    class Rss:
        from_cache = False

        def search(self, q, country, lang, locale):
            return [
                Article(
                    'google_rss',
                    'Marjane ouvre un nouveau supermarché à Casablanca',
                    'https://a.ma/1',
                    'Le360',
                    when,
                    'ouverture',
                    q,
                    lang,
                    country,
                    ['google_rss'],
                )
            ]

    class Serp:
        def __init__(self, guard=None):
            self.guard = guard
            self.last_note = ''
            self.from_cache = False

        def search(self, q, country, lang):
            self.guard.charge('google_news')
            return [
                Article(
                    'serpapi_google_news',
                    'BIM ouvre un supermarché à Mohammedia',
                    'https://b.ma/2',
                    'Médias24',
                    when,
                    'ouverture',
                    q,
                    lang,
                    country,
                    ['serpapi_google_news'],
                )
            ]

    class Ai:
        def __init__(self, guard=None):
            self.guard = guard

        def ask(self, prompt, country, lang):
            self.guard.charge('google_ai_mode')
            return {'text': 'NO VERIFIED EVENTS', 'references': [], 'error': '', 'from_cache': False}

    monkeypatch.setattr(google_rss, 'GoogleRssProvider', Rss)
    monkeypatch.setattr(serpapi, 'SerpApiProvider', Serp)
    monkeypatch.setattr(ai_mode, 'AiModeProvider', Ai)
    cases = tmp_path / 'cases.csv'
    pd.DataFrame(
        [
            {
                'case_id': f'C{i}',
                'country_iso2': 'MA',
                'unit': 'Casablanca',
                'otype': 'Supermarket',
                'start': '2025-01-01',
                'end': '2025-12-31',
                'expected_direction': 'up',
                'places': 'Casablanca;Mohammedia',
            }
            for i in range(3)
        ]
    ).to_csv(cases, index=False)
    ft.main(
        [
            '--cases',
            str(cases),
            '--credit-limit',
            '5',
            '--news-per-case',
            '2',
            '--ai-per-case',
            '1',
            '--offline',
            '--out',
            str(tmp_path),
        ]
    )
    out = next(tmp_path.glob('feasibility_*'))
    m = pd.read_json(out / 'metrics.json', typ='series')
    assert m['credits_used'] == 5  # 3 cases x 3 paid calls planned, hard stop at 5
    log = pd.read_csv(out / 'run_log.csv')
    assert log.note.fillna('').str.startswith('SKIPPED').sum() == 4
    contrib = pd.read_csv(out / 'provider_contribution.csv')
    assert set(contrib.source) >= {'Google News RSS (free)', 'SerpApi Google News'}
    for f in ('articles.csv', 'ai_claims.csv', 'cases_summary.csv', 'labels_template.csv', 'report.md'):
        assert (out / f).exists()
