from datetime import date, datetime, timezone

import pandas as pd

from src.core.models import Article
from src.knowledge.country_profile import load_profile
from tests.conftest import market_profile
from src.knowledge.masterframe_prep import detect_roles
from src.knowledge.geography import clean_place, build_gazetteer, place_index, tag_places, rollup, search_names
from src.knowledge.outlets import build_outlet_kb, size_band
from src.knowledge.query_builder import build_kb_queries, split_dated_query, query_groups
from src.evidence.classify import classify, mask_institutions
from src.evidence.ranking import rank_article
from src.evidence.stories import assign_stories
from src.core.vocabulary import fold

MA = market_profile('MA', 'Morocco')
MF = pd.DataFrame(
    {
        'Std MBD': ['North', 'North', 'Casablanca', 'South', 'North'],
        'DSC Design': ['In Scope'] * 5,
        'Digital Store Count [2026]': [100, 50, 300, 10, 20],
        'PSU': [1001, 1002, 1003, 1004, 1005],
        'RNAME': ['ATLANTIC NORTH', 'EAST', 'ATLANTIC CENTER', 'SOUTH CENTER', 'ATLANTIC CENTER'],
        'PNAME': [
            'WILAYA DE TANGER',
            'PROVINCE DE CHEFCHAOUN',
            'WILAYA DU GRAND CASABLANCA',
            'PROVINCE DE TATA',
            'WILAYA DE TANGER',
        ],
        'ProvincePrefecture': ['TANGER', 'CHEFCHAOUEN', 'CASABLANCA-ANFA', 'TATA', 'FAHS ANJRA'],
        'ANAME': [
            'PREFECTURE DE TANGER',
            'CHEFCHAOUEN',
            'PREFECTURE CASABLANCA-ANFA (Municipalities: ANFA/EL MAARIF)',
            'TATA',
            'KSAR SGHIR',
        ],
        'JTI Commune updated': [
            'Bni Makada (Arrond.)',
            'Chefchaouen (Mun.)',
            'Anfa (Arrond.)',
            'Tata (Mun.)',
            'Ksar Sghir',
        ],
        'PCI custom': ['A', 'B', 'C', 'D', 'E'],
        'BNAME': ['HAY EL BARAKA', 'MARJANE', 'GAUTHIER CENTRE', 'TATA CENTRE', 'DOUAR LAAOUAMA'],
        'Urbanity': ['Urban', 'Urban', 'Urban', 'Rural', 'Rural'],
    }
)
DEFS = pd.DataFrame(
    {
        'OTYPE': [1, 9, 10],
        'OTYPE_NM': ['Hypermarket', 'Pharmacy', 'Petrol Station With Convenience Store'],
        'DEFINITION': [
            'Selling area is 2501+m2. Stores from chains such as Marjane, Carrefour belong to this store type',
            'Pharmacy outlets',
            'Outlet in a petrol station',
        ],
    }
)
G = build_gazetteer(MF, MA)
IDX = place_index(G, MA)


def test_roles_generic():
    r = detect_roles(MF, MA)
    assert r['scope'] == 'DSC Design' and r['weight'] == 'Digital Store Count [2026]' and r['urbanity'] == 'Urbanity'
    assert 'PSU' in r['id'] and 'PCI custom' in r['client'] and 'BNAME' in r['text']


def test_clean_place_generic():
    assert clean_place("WILAYA D'AGADIR", MA) == ['Agadir']
    assert clean_place('KENITRA (Municipalities: MAAMOURA / SAKNIA)', MA) == ['Kenitra', 'Maamoura', 'Saknia']
    assert clean_place('Al Hoceima (Mun.)', MA) == ['Al Hoceima']
    assert clean_place('262 890', MA) == []
    other = load_profile('ID', 'Indonesia')
    assert clean_place('KABUPATEN BOGOR', other) == ['Bogor'] and clean_place('KOTA BANDUNG', other) == ['Bandung']


def test_variants_aliases_and_transliteration():
    row = G[(G.unit == 'North') & G.place.str.startswith('Chefch')].iloc[0]
    assert 'شفشاون' in row.aliases
    assert rollup(tag_places('Nouveau marché à Beni Makada', IDX)) == ['North']


def test_false_places_blocked():
    assert tag_places('Marjane annonce ses résultats', IDX) == [] or all(
        p['level'] != 'level5' for p in tag_places('Marjane annonce', IDX)
    )
    assert tag_places('Tata Motors sale event', IDX) == []


def test_search_names_and_internal():
    names = search_names(G, ['North'], profile=MA)
    assert 'North' not in names and 'Tanger' in names


def test_outlet_kb_channels_and_size():
    kb = build_outlet_kb(DEFS, MA)
    assert kb.loc[0, 'channel'] == 'Modern trade' and kb.loc[0, 'brands'] == ['Marjane', 'Carrefour']
    assert kb.loc[2, 'channel'] == 'Other specialist'
    assert 'Hypermarket' not in kb.loc[0, 'terms']['ar']
    assert size_band('Selling area is up to 20m2') == '<= 20 m2' and size_band('usually under 10 m²') == '<= 10 m2'


def test_kb_queries_and_split():
    kb = build_outlet_kb(DEFS, MA)
    q = build_kb_queries(
        G, kb, ['North'], ['Hypermarket'], date(2026, 1, 1), date(2026, 12, 31), MA, families=('format', 'brand')
    )
    assert set(q.family) == {'format', 'brand'} and set(q.language) == {'fr', 'ar'}
    assert len(split_dated_query(q.query_with_dates[0], date(2026, 1, 1), date(2026, 12, 31), 4)) == 4
    assert query_groups('(A OR "B c") X')[0] == ['A', 'B c']


def _art(title, when=datetime(2026, 3, 1, tzinfo=timezone.utc)):
    return Article('r', title, 'u' + title, 'src', when, '', 'q', 'fr', 'MA')


def _run(title, target='North', otype='Hypermarket'):
    a = _art(title)
    terms = ['Hypermarket', 'hypermarché', 'grande surface']
    classify(
        a,
        'Morocco',
        target,
        terms,
        date(2026, 1, 1),
        date(2026, 12, 31),
        country_aliases=tuple(MA['country_aliases']),
        brand_map={'marjane': 'Hypermarket'},
        target_otype=otype,
        place_idx=IDX,
        target_units=[target],
        profile=MA,
    )
    rank_article(a, '(Tanger OR Tetouan) (hypermarché)', target, terms, date(2026, 1, 1), date(2026, 12, 31))
    return a


def test_institution_masked():
    text, hits = mask_institutions(fold('Bourse de Casablanca : Retail Holding'), MA)
    assert hits and 'casablanca' not in text
    a = _run('Bourse de Casablanca : feu vert pour Retail Holding', target='Casablanca')
    assert a.geography_status != 'GEOGRAPHY_IN_SCOPE'


def test_strong_needs_store_event():
    assert _run('Marjane ouvre un nouvel hypermarché à Tanger').evidence_strength == 'STRONG'
    a = _run("L'hypermarché de Tanger recrute des bouchers")
    assert a.evidence_strength != 'STRONG' and 'NO_STORE_EVENT' in a.reason_codes


def test_corporate_capped():
    a = _run('Marjane: chiffre d affaires en hausse, hypermarché Tanger')
    assert a.score <= 0.54 and 'CORPORATE_FINANCE' in a.reason_codes


def test_other_unit_excluded():
    a = _run('Nouvel hypermarché inauguré à Casablanca', target='North')
    assert a.geography_status == 'GEOGRAPHY_OTHER' and not a.include_default


def test_story_clustering():
    df = pd.DataFrame(
        {
            'title': [
                'Bourse de Casablanca: Retail Holding obtient le visa de l AMMC - A',
                'Retail Holding s apprête à entrer à la Bourse de Casablanca - B',
                'Marjane ouvre à Tanger - C',
                'Marjane ouvre à Tétouan - D',
            ],
            'places': ['', '', 'Tanger (level1)', 'Tetouan (level1)'],
            'source': list('ABCD'),
            'published_at': [datetime(2026, 11, 27, tzinfo=timezone.utc)] * 4,
        }
    )
    s = assign_stories(df)
    assert s.story_id[0] == s.story_id[1] and s.story_id[2] != s.story_id[3]


def test_non_morocco_frame_end_to_end():
    prof = load_profile('ID', 'Indonesia')
    base = [
        ('Java West', 'PROVINSI JAWA BARAT', 'KABUPATEN BOGOR'),
        ('Java West', 'PROVINSI JAWA BARAT', 'KOTA BANDUNG'),
        ('Sumatra North', 'PROVINSI SUMATERA UTARA', 'KOTA MEDAN'),
    ] * 4  # several PSUs per regency
    mf = pd.DataFrame(base, columns=['Region Std', 'Province', 'Regency'])
    mf['Desa'] = [f'Desa Sukamaju {i}' for i in range(len(mf))]
    mf['Store Count'] = range(10, 10 + len(mf))
    mf['Status'] = 'In Scope'
    g = build_gazetteer(mf, prof)
    assert {'Bogor', 'Bandung', 'Medan'} <= set(g.place)
    assert rollup(tag_places('Indomaret opens new store in Bandung', place_index(g, prof))) == ['Java West']


def test_dz_profile_and_large_frame_speed():
    import time

    prof = market_profile('DZ', 'Algeria')
    assert prof['iso3'] == 'DZA' and prof['news_editions'] == ['fr', 'ar'] and prof['news_country'] == 'DZ'
    assert clean_place('DAIRA DE BIRTOUTA', prof) == ['Birtouta'] and clean_place("WILAYA D'ORAN", prof) == ['Oran']
    plan = {'North West': ['ORAN', 'TLEMCEN'], 'North Center': ['BLIDA', 'TIPAZA']}
    rows = [
        (r, f"WILAYA D'{w}", f'COMMUNE DE {w} {chr(65 + i % 20)}')
        for i in range(7500)
        for r, ws in plan.items()
        for w in ws
    ]
    mf = pd.DataFrame(rows, columns=['Region Std', 'Wilaya', 'Commune'])
    mf['Store Count'] = 5
    t = time.time()
    g = build_gazetteer(mf, prof)
    assert time.time() - t < 5 and len(mf) == 30000
    assert set(g[g.place == 'Oran'].unit) == {'North West'} and set(g[g.place == 'Blida'].unit) == {'North Center'}


def test_broad_families_and_estate_names():
    prof = market_profile('DZ', 'Algeria')
    rows = [
        (u, w, c)
        for _ in range(5)
        for u, w, c in [
            ('Alger', "WILAYA D'ALGER", 'HUSSEIN DEY'),
            ('Alger', "WILAYA D'ALGER", 'CITE DES 102 LOGEMENTS'),
            ('Alger', "WILAYA D'ALGER", 'HYDRA'),
            ('North West', "WILAYA D'ORAN", 'ES SENIA'),
            ('North West', "WILAYA D'ORAN", 'BIR EL DJIR'),
        ]
    ]
    mf = pd.DataFrame(rows, columns=['Region Std', 'Wilaya', 'Commune'])
    mf['Store Count'] = 5
    g = build_gazetteer(mf, prof)
    assert 'Cite Des 102 Logements' not in search_names(g, ['Alger'], profile=prof)
    defs = pd.DataFrame(
        {
            'OTYPE': [5, 1],
            'OTYPE_NM': ['Large Grocery', 'Cooperatives'],
            'DEFINITION': ['small grocery', 'state stores'],
        }
    )
    kb = build_outlet_kb(defs, prof)
    assert kb.loc[1, 'terms']['fr'] and kb.loc[1, 'terms']['ar'] == ['تعاونية']
    q = build_kb_queries(
        g,
        kb,
        ['Alger', 'North West'],
        ['Large Grocery'],
        date(2026, 1, 1),
        date(2026, 12, 31),
        prof,
        families=('unit_broad', 'national'),
    )
    ub = q[q.family == 'unit_broad']
    assert set(ub.unit) == {'Alger'}  # 'North West' is an internal label: no unit-level query
    assert ub['query'].str.startswith('(Alger OR Algiers').any()
    nat = q[(q.family == 'national') & (q.language == 'fr')]
    assert nat['query'].str.contains('Algérie').all() and nat['query'].str.contains('CNRC').any()
    assert (q[(q.family == 'national') & (q.language == 'ar')]['query'].str.contains('الجزائر')).all()
