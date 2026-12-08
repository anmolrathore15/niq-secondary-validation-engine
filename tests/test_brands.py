from datetime import date, datetime, timezone
import pandas as pd
from src.core.models import Article
from src.core.queries import clean_otype_name
from src.core.vocabulary import build_brand_map, expand_otype_terms, country_aliases, definition_brands
from src.evidence.classify import classify
from src.evidence.ranking import rank_article
from tests.conftest import market_profile

MA = market_profile('MA', 'Morocco')

P = (date(2026, 1, 1), date(2026, 12, 31))
DEFS = pd.DataFrame(
    {
        'OTYPE': [1, 2, 23],
        'OTYPE_NM': ['Hypermarket ', 'Supermarket', 'Fast Food International'],
        'DEFINITION': [
            'Selling area is 2501+m2. Such stores sell electronics as well. Stores from chains such as Marjane, Carrefour belong to this store type',
            'Selling area 401-2500m2. Stores from chains such as Acima, Label Vie/Carrefour market, Aswak Assalam belong to this store type',
            "Chains such as McDonald's, KFC, Subway are few examples of these",
        ],
    }
)
BM = build_brand_map(DEFS, MA)


def run(title, otype='Hypermarket '):
    a = Article('google_rss', title, 'u', 'Le360', datetime(2026, 5, 2, tzinfo=timezone.utc), title, 'q', 'fr', 'MA')
    terms = expand_otype_terms(clean_otype_name(otype), MA)
    classify(
        a,
        'Morocco',
        'Casablanca',
        terms,
        *P,
        country_aliases=tuple(country_aliases('Morocco', MA)),
        brand_map=BM,
        target_otype=otype,
        profile=MA,
    )
    rank_article(a, 'Morocco Casablanca Hypermarket', 'Casablanca', terms, *P)
    return a


def test_brands_parsed_only_after_chains_such_as():
    assert definition_brands(DEFS.DEFINITION[0]) == ['Marjane', 'Carrefour']
    assert BM['carrefour market'] == 'Supermarket' and BM['mcdonald s'] == 'Fast Food International'


def test_own_brand_is_context_and_review():
    a = run('Marjane ouvre un nouveau magasin à Casablanca')
    assert a.otype_status == 'OTYPE_CONTEXT' and 'BRAND:marjane' in a.reason_codes
    assert a.include_default and a.evidence_strength in ('REVIEW', 'EXCLUDE') and a.score <= 0.54


def test_longer_brand_of_other_format_wins():
    a = run('Carrefour Market inaugure un point de vente à Casablanca')
    assert a.otype_status == 'OTYPE_MISMATCH' and any('OTHER_FORMAT_BRAND' in r for r in a.reason_codes)


def test_labelvie_alias_for_supermarket():
    assert run('LabelVie ouvre à Casablanca', otype='Supermarket').otype_status == 'OTYPE_CONTEXT'


def test_retail_term_context():
    assert run('Grande distribution: nouvelle enseigne à Casablanca').otype_status == 'OTYPE_CONTEXT'


def test_named_format_still_strong():
    assert run('Marjane ouvre un hypermarché à Casablanca').evidence_strength == 'STRONG'


def test_unrelated_still_excluded():
    a = run('Raja Casablanca remporte le derby au Maroc')
    assert a.otype_status == 'OTYPE_MISMATCH' and not a.include_default
