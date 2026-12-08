from datetime import date, datetime, timezone
from src.core.models import Article
from src.core.queries import clean_otype_name
from src.core.vocabulary import expand_otype_terms, country_aliases, fold, contains_term
from src.evidence.classify import classify
from src.evidence.ranking import rank_article
from tests.conftest import market_profile

MA = market_profile('MA', 'Morocco')

P = (date(2026, 1, 1), date(2026, 12, 31))


def run(title, otype='Hypermarket'):
    a = Article('google_rss', title, 'u', 'Le360', datetime(2026, 5, 2, tzinfo=timezone.utc), title, 'q', 'fr', 'MA')
    terms = expand_otype_terms(clean_otype_name(otype), MA)
    classify(a, 'Morocco', 'Casablanca', terms, *P, country_aliases=tuple(country_aliases('Morocco', MA)), profile=MA)
    rank_article(a, 'Morocco Casablanca Hypermarket', 'Casablanca', terms, *P)
    return a


def test_fold_accents():
    assert fold('Hypermarché') == 'hypermarche' and fold('Supérette') == 'superette'


def test_french_hypermarket_matches():
    a = run('Marjane ouvre un nouvel hypermarché à Casablanca')
    assert a.otype_status == 'OTYPE_MATCH' and a.include_default and a.evidence_strength != 'EXCLUDE'


def test_unaccented_and_plural():
    assert run('Les hypermarches de Casablanca au Maroc').otype_status == 'OTYPE_MATCH'


def test_country_via_geography():
    a = run('Nouvel hypermarché à Casablanca')
    assert a.country_status == 'COUNTRY_VIA_GEOGRAPHY' and a.include_default


def test_maroc_alias():
    assert run('Maroc: les grandes surfaces progressent').country_status == 'COUNTRY_MATCH'


def test_whole_word_only():
    assert not contains_term(fold('supermarketing tips'), 'supermarket')


def test_still_rejects_other_formats():
    a = run('Football à Casablanca au Maroc')
    assert a.otype_status == 'OTYPE_MISMATCH' and not a.include_default


def test_minimarket_superette():
    assert 'supérette' in expand_otype_terms(clean_otype_name('Minimarket / Self Service (101-400m2)'), MA)
