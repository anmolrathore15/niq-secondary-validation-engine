"""v0.8.0: reading real-world Masterframe layouts and NIQ definition files."""

import json
import sys
from pathlib import Path

import pandas as pd

from src.core.io import find_header_row, read_uploaded, sheet_names
from src.core.vocabulary import format_key
from src.knowledge.country_profile import load_profile
from src.knowledge.geography import build_gazetteer, clean_place, _code_prefixed
from src.knowledge.masterframe_prep import detect_roles, infer_levels, _matches
from src.llm.client import LLMConfig
from src.llm.pipeline import review, pick_stories, places_lookup

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import import_definitions as imp  # noqa: E402


# ---- file reading -------------------------------------------------------------------------
def test_header_row_skips_banner_row(tmp_path):
    rows = [
        ['Updated', None, 'Updated', 'OLD', 'Updated'],
        ['BLOCKID', 'PSU', 'REGION_NM', 'OLD', 'STD_MBD'],
        [1, 1, 'Cairo', 'x', 'East Cairo'],
    ]
    path = tmp_path / 'f.xlsx'
    with pd.ExcelWriter(path) as w:
        pd.DataFrame([['a']]).to_excel(w, sheet_name='Notes', header=False, index=False)
        pd.DataFrame(rows + [[i, i, 'Giza', 'x', 'West Cairo'] for i in range(2, 30)]).to_excel(
            w, sheet_name='CODEFRAME', header=False, index=False
        )
    assert sheet_names(str(path))[0] == 'CODEFRAME'
    assert find_header_row(pd.read_excel(path, sheet_name='CODEFRAME', header=None)) == 1
    df = read_uploaded(str(path), sheet='CODEFRAME')
    assert list(df.columns)[:3] == ['BLOCKID', 'PSU', 'REGION_NM'] and len(df) == 29


# ---- place names --------------------------------------------------------------------------
def test_column_wide_code_prefix_is_stripped_but_real_numbers_kept():
    coded = pd.Series(['70 AL KHEESA', '74 AL KHOR', '58 ABU HAMOUR', '81 ABU NAKHLA', '96 AL AAMRIYA'])
    named = pd.Series(['6 October', '15 May', 'Cairo', 'Giza', 'Tanta', 'Luxor'])
    assert _code_prefixed(coded) and not _code_prefixed(named)
    df = pd.DataFrame({'MUNINM': ['AL KHOR'] * 5, 'AREANM': coded, 'BLOCKNM': [f'B{i} X' for i in range(5)]})
    prof = load_profile('QA', 'Qatar', 'QAT')
    gz = build_gazetteer(df, prof, plan=[('unit', 'MUNINM', True), ('level1', 'AREANM', True)])
    assert {'Al Kheesa', 'Abu Hamour'} <= set(gz.place) and gz[gz.level == 'level1'].searchable.all()


def test_admin_suffixes_detected_and_stripped_and_bracket_notes_dropped():
    from src.knowledge.geography import detect_admin_suffixes

    names = [
        'Fakous Center',
        'Belbeis Center',
        'Minya Center',
        'Abou Homos Center Rural',
        'Kafr Saad Center Rural',
        'Delingat Center Rural',
        'Nasr City',
        'Al Amrya 2nd Section',
        'Tanta',
        'Giza (Cairo)',
        'Cairo',
        'Luxor',
        'Aswan',
        'Damietta',
    ]
    df = pd.DataFrame({'GOV': ['G'] * len(names), 'CITY': names})
    found = {s for s, _, _ in detect_admin_suffixes(df, ['CITY'])}
    assert {'center', 'center rural'} <= found
    prof = {**load_profile('EG', 'Egypt'), 'admin_suffixes': ['center rural', 'center']}
    gz = build_gazetteer(df, prof, plan=[('unit', 'GOV', True), ('level1', 'CITY', True)])
    places = set(gz.place)
    assert {'Fakous', 'Abou Homos', 'Nasr City', 'Giza'} <= places and 'Fakous Center' not in places
    giza = gz[gz.place == 'Giza'].iloc[0]
    assert 'Cairo' not in giza.aliases  # '(Cairo)' repeats another place of the frame: a note, not an alias
    assert clean_place('MADINET 10TH OF RAMADAN', prof) == ['Madinet 10th Of Ramadan']


# ---- column roles -------------------------------------------------------------------------
def test_pattern_matching_is_word_aware():
    assert _matches('CCIMBDNM(CCI)', ['cci']) and _matches('SAB_Region', ['sab'])
    assert _matches('BAT custom', ['bat ']) and not _matches('Batna', ['bat '])
    assert _matches('RRES_WAVE', ['wave']) and not _matches('ProvinceName', ['vince'])


def frame():
    n = 60
    return pd.DataFrame(
        {
            'BLOCKID': range(n),
            'Comment': ['in scope only green'] * 2 + [None] * (n - 2),
            'CENSUS_SCOPE': ['Yes', 'No'] * (n // 2),
            'STD_MBD': ['East Cairo'] * 30 + ['West Delta'] * 30,
            'REGION_NM': ['East Cairo'] * 30 + ['West Delta'] * 30,
            'HENKMBDNM(HENKEL)': ['H1', 'H2', 'H3'] * 20,
            'GOVERN_NM PROV': ['Cairo'] * 30 + ['Beheira'] * 30,
            'AREA_NAME CITY': [f'Area {i % 10}' if i < 30 else f'Zone {i % 10}' for i in range(n)],
            'URB_RUR': [1, 2] * (n // 2),
        }
    )


def test_generic_roles_client_tags_notes_scope_and_saved_unit():
    prof = load_profile('EG', 'Egypt', 'EGY')  # no saved settings: generic detection only
    roles = detect_roles(frame(), prof)
    assert 'HENKMBDNM(HENKEL)' in roles['client']  # name ends in a client tag
    assert 'Comment' in roles['ignored'] and roles['scope'] == 'CENSUS_SCOPE' and roles['urbanity'] == 'URB_RUR'
    saved = {**prof, 'unit_column': ['STD_MBD'], 'not_client_columns': ['HENKMBDNM(HENKEL)']}
    roles2 = detect_roles(frame(), saved)
    assert roles2['unit_hint'] == 'STD_MBD' and 'HENKMBDNM(HENKEL)' not in roles2['client']
    inf = infer_levels(frame(), roles2)
    assert inf['unit'] == 'STD_MBD' and inf['excluded']['REGION_NM'] == 'same grouping as the unit'


def test_no_market_settings_ship_with_the_code():
    folder = ROOT / 'config' / 'countries'
    assert sorted(p.name for p in folder.glob('*.json')) == ['default.json', 'iso3166.json']
    assert not (folder / 'generated').exists() and not (ROOT / 'data' / 'reference').exists()
    d = json.loads((folder / 'default.json').read_text(encoding='utf-8'))
    assert 'unit_column' not in d and 'city_aliases' in d and not d['city_aliases']


def test_market_derived_from_cldr():
    p = load_profile('MA', 'Morocco')
    assert p['news_editions'][:2] == ['ar', 'fr'] and p['iso3'] == 'MAR' and 'Maroc' in p['country_aliases']
    assert load_profile('ZA')['news_editions'] == ['en'] and load_profile('KW')['iso3'] == 'KWT'


# ---- definitions --------------------------------------------------------------------------
def test_plural_outlet_names_map_to_formats():
    p = load_profile('SA', 'Saudi Arabia', 'SAU')
    assert format_key('Large Groceries', p) == 'grocery' and format_key('Pharmacies', p) == 'pharmacy'
    assert format_key('Key Accounts / Hyper markets', p) == 'hypermarket'
    assert format_key('Semi-Wholesalers', p) == 'semi wholesaler'


def test_definitions_xlsx_with_code_sheet(tmp_path):
    path = tmp_path / 'defs.xlsx'
    with pd.ExcelWriter(path) as w:
        pd.DataFrame(
            [
                [None, 'Outlet Type', 'Definitions'],
                [None, ' -Hypermarkets: ', 'Big. 2501+m2'],
                [None, ' - Wholesaler:  ', 'Sells to retailers only'],
                [None, ' -Semi-Wholesaler: ', 'Both'],
                [None, ' -Restaurant - Local Arabic Asian: ', 'Arabic food'],
                [None, 'RESTAURANTS INTERNATIONAL:', 'Chinese, Mexican'],
                [None, 'BAR/LONGUE', 'Drinks'],
            ]
        ).to_excel(w, sheet_name='Defs', header=False, index=False)
        pd.DataFrame(
            {
                'OTYPE': [2, 8, 9, 30, 31],
                'Outlet Type': [
                    'Hypermarket (2501m2+)',
                    'Wholesaler',
                    'Semi wholesaler',
                    'Restaurant ( Local / Arabic)',
                    'Restaurant ( International)',
                ],
            }
        ).to_excel(w, sheet_name='Codes', index=False)
    defs, unmatched = imp.convert([str(path)])
    code = dict(zip(defs.OTYPE_NM, defs.OTYPE))
    assert code['Hypermarkets'] == '2' and code['Wholesaler'] == '8' and code['Semi-Wholesaler'] == '9'
    assert code['Restaurant - Local Arabic Asian'] == '30' and code['RESTAURANTS INTERNATIONAL'] == '31'
    assert code['BAR/LONGUE'] == '' and unmatched.empty


def test_definitions_docx_keeps_english_and_skips_arabic(tmp_path):
    import docx

    d = docx.Document()
    for t in [
        'Definition of Groceries Outlets',
        'Supermarkets: Self-service food stores.',
        'Please note that discounters are covered.',
        'السوبر ماركت: عبارة عن محلات',
        'Kiosks: Small stands.',
    ]:
        d.add_paragraph(t)
    path = tmp_path / 'eg.docx'
    d.save(path)
    defs, _ = imp.convert([str(path)])
    assert list(defs.OTYPE_NM) == ['Supermarkets', 'Kiosks']
    assert 'discounters' in defs.DEFINITION.iloc[0] and 'السوبر' not in ' '.join(defs.DEFINITION)


def test_definitions_pptx_one_slide_per_outlet(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    for title, body in [
        ('Independent Supermarket (501-1000m2)', 'Self-service with pay points.'),
        ('Tavern', 'Liquor on-consumption.'),
    ]:
        s = prs.slides.add_slide(prs.slide_layouts[6])
        s.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1)).text_frame.text = title
        tbl = s.shapes.add_table(1, 1, Inches(1), Inches(2), Inches(4), Inches(1)).table
        tbl.cell(0, 0).text = body
    path = tmp_path / 'za.pptx'
    prs.save(path)
    defs, _ = imp.convert([str(path)])
    assert list(defs.OTYPE_NM) == ['Independent Supermarket (501-1000m2)', 'Tavern']
    assert defs.DEFINITION.iloc[1] == 'Liquor on-consumption.'


def test_definitions_upload_any_format(tmp_path):
    from src.knowledge.definitions_import import convert_upload

    csv = 'Notes,,\nOutlet Type,Definitions,OTYPE\nHypermarkets 2501+ m2,Big stores,2\nSmall Groceries,Up to 20 m2,15\n'

    class Up:
        name = 'defs.csv'

        def getvalue(self):
            return csv.encode('utf-8')

    defs, _ = convert_upload(Up())
    assert list(defs.OTYPE) == ['2', '15'] and defs.SOURCE.iloc[0] == 'defs.csv'


# ---- LLM review pipeline ------------------------------------------------------------------
class FakeLLM:
    """Returns a closure record quoting the snippet, like a well-behaved model."""

    def __init__(self):
        self.cfg = LLMConfig('openai_compatible', 'http://x/v1', 'fake')
        self.calls = 0

    def chat(self, messages, schema=None, schema_name='', budget=None):
        self.calls += 1
        text = messages[1]['content']
        quote = text.split('<<<STORY')[1].split('STORY>>>')[0].strip().split('\n')[-1]
        rec = {
            'event_type': 'opened',
            'evidence_quote': quote,
            'outlet': 'supermarket',
            'chain': None,
            'place': 'Casablanca',
            'event_date': None,
            'store_count': None,
            'format_before': None,
            'format_after': None,
            'confidence': 'high',
        }
        return type('R', (), {'data': rec, 'latency_s': 0.0, 'usage': {}})()


def arts(n=4):
    return pd.DataFrame(
        [
            {
                'story_id': i,
                'title': f'Story {i}',
                'snippet': f'Chain {i} opened a new supermarket in Casablanca',
                'source': f'Paper {i % 2}',
                'provider': 'google_rss',
                'url': f'https://x/{i}',
                'score': 0.8,
                'published_at': pd.Timestamp('2025-05-01'),
                'include_default': True,
                'evidence_strength': 'STRONG',
                'mbd_target': 'Casablanca',
                'mbd_rollup': 'Casablanca',
                'otype_target': 'Supermarket',
                'store_event': True,
                'geography_status': 'GEOGRAPHY_IN_SCOPE',
                'otype_status': 'OTYPE_MATCH',
            }
            for i in range(n)
        ]
    )


def test_llm_review_counts_and_votes():
    from datetime import date

    ctx = {
        'country': 'Morocco',
        'profile': load_profile('MA', 'Morocco', 'MAR'),
        'start': date(2025, 1, 1),
        'end': date(2025, 12, 31),
        'terms_for': lambda o: ['supermarket', 'supermarché'],
        'places_for': lambda u: ['Casablanca'],
        'place_idx': None,
    }
    recs, cells = review(arts(4), ctx, FakeLLM(), max_stories=10, nue={('*', '*'): 'up'})
    assert (recs.status == 'COUNTED').all() and len(recs) == 4
    row = cells.iloc[0]
    assert row.direction == 'INCREASE' and row.comparison == 'SUPPORTS' and row.recommendation == 'Proceed'


def test_pick_stories_one_per_story_and_strength_filter():
    a = pd.concat([arts(3), arts(1).assign(score=0.9)], ignore_index=True)
    a.loc[2, 'evidence_strength'] = 'REVIEW'
    p = pick_stories(a)
    assert sorted(p.story_id) == [0, 1] and p[p.story_id == 0].score.iloc[0] == 0.9


def test_places_lookup_uses_searchable_places_only():
    gz = pd.DataFrame(
        {
            'unit': ['Casablanca'] * 3,
            'place': ['Casablanca', 'Ain Sebaa', 'Block 7'],
            'searchable': [True, True, False],
            'store_count': [10, 5, 1],
        }
    )
    assert places_lookup(gz)('casablanca') == ['Casablanca', 'Ain Sebaa']


def test_search_label_drops_selling_area():
    from src.knowledge.outlets import search_label

    assert search_label('Supermarkets 401-2500m2') == 'Supermarkets'
    assert search_label('Independent Large Supermarket (1001-2500m2)') == 'Independent Large Supermarket'
    assert search_label('Hypermarkets 2501+ m2') == 'Hypermarkets'
    assert search_label('5 DHS Shops') == '5 DHS Shops'


def test_outlet_types_with_the_same_search_words_share_one_query():
    from datetime import date
    from src.knowledge.outlets import build_outlet_kb
    from src.knowledge.query_builder import build_kb_queries

    p = load_profile('MA', 'Morocco')
    kb = build_outlet_kb(
        pd.DataFrame(
            {
                'OTYPE': ['1', '2', '3', '4'],
                'OTYPE_NM': ['Large Groceries', 'Medium Groceries', 'Small Groceries', 'Supermarket'],
                'DEFINITION': ['grocery 51-100 m2', 'grocery 21-50 m2', 'grocery up to 20 m2', 'self service'],
            }
        ),
        p,
    )
    gz = build_gazetteer(
        pd.DataFrame({'REG': ['North'] * 3, 'CITY': ['Tanger', 'Tetouan', 'Nador']}),
        p,
        plan=[('unit', 'REG', True), ('level1', 'CITY', True)],
    )
    q = build_kb_queries(
        gz, kb, ['North'], list(kb.OTYPE_NM), date(2025, 1, 1), date(2025, 12, 31), p, families=('format',)
    )
    grocery = q[q.OTYPE_NM.str.contains('Groceries')]
    assert set(grocery.OTYPE_NM) == {'Large Groceries | Medium Groceries | Small Groceries'}
    assert (q.OTYPE_NM == 'Supermarket').any() and not q.duplicated(['query', 'language']).any()


def test_shared_query_results_count_for_each_outlet_type():
    from src.evidence.pipeline import terms_for_row

    p = load_profile('MA', 'Morocco')
    one = set(terms_for_row('Small Groceries', 'format', p))
    both = set(terms_for_row('Small Groceries | Supermarket', 'format', p))
    assert one < both and set(terms_for_row('Supermarket', 'format', p)) <= both
