from datetime import date, datetime, timezone
from src.core.queries import clean_otype_name, generate_queries, definition_terms
from src.core.periods import quarter_period, month_range
from src.core.models import Article
from src.evidence.classify import classify
from src.evidence.ranking import rank_article


def art(title, datev=None):
    return Article('x', title, 'u', 's', datev, None, 'q', 'en', 'MA')


def test_q3():
    assert tuple(map(str, quarter_period(2026, 3))) == ('2026-07-01', '2026-09-30')


def test_range():
    assert tuple(map(str, month_range(2025, 1, 2025, 9))) == ('2025-01-01', '2025-09-30')


def test_clean():
    assert clean_otype_name('Minimarket / Self Service (101-400m2)') == ['Minimarket', 'Self Service']


def test_country_query():
    assert generate_queries(
        'Supermarket (401-2500m2)', 'food self service', 'Casablanca', date(2026, 1, 1), date(2026, 12, 31), 'Morocco'
    )[0]['query'].startswith('Morocco Casablanca Supermarket')


def test_definition_used():
    assert definition_terms('Food dominant self service outlet')


def test_period_inside():
    a = art('Morocco Casablanca supermarket', datetime(2026, 5, 1, tzinfo=timezone.utc))
    classify(a, 'Morocco', 'Casablanca', ['supermarket'], date(2026, 1, 1), date(2026, 12, 31))
    assert a.period_status == 'INSIDE_PERIOD'


def test_period_unknown():
    a = art('Morocco Casablanca supermarket')
    classify(a, 'Morocco', 'Casablanca', ['supermarket'], date(2026, 1, 1), date(2026, 12, 31))
    assert a.period_status == 'DATE_UNKNOWN'


def test_otype_mismatch_cap():
    a = art('Morocco Casablanca football', datetime(2026, 5, 1, tzinfo=timezone.utc))
    classify(a, 'Morocco', 'Casablanca', ['supermarket'], date(2026, 1, 1), date(2026, 12, 31))
    rank_article(
        a, 'Morocco Casablanca supermarket', 'Casablanca', ['supermarket'], date(2026, 1, 1), date(2026, 12, 31)
    )
    assert a.score <= 0.30
