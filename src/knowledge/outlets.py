"""Outlet-type / channel knowledge base from any country's OTYPE definitions.

Channel is inferred from the (English) OTYPE name and definition; search terms
come from the profile's multilingual format/channel vocabulary; size band and
chains are parsed from the definition text.
"""

import re

import pandas as pd

from src.core.vocabulary import fold, definition_brands, expand_otype_terms, format_key, _pack_alias_ok

CHANNEL_RULES = [
    ('Other specialist', ['petrol', 'gas station', 'fuel', 'filling station']),
    (
        'Modern trade',
        ['hypermarket', 'supermarket', 'minimarket', 'superette', 'convenience', 'discounter', 'cash and carry'],
    ),
    ('Health & beauty', ['para pharmac', 'parapharmac', 'pharmac', 'drug', 'chemist', 'perfum', 'cosmetic', 'beauty']),
    (
        'Food service',
        [
            'restaurant',
            'fast food',
            'cafeteria',
            'cafe',
            'coffee',
            'bakery',
            'bakeries',
            'patisserie',
            'bar ',
            'canteen',
        ],
    ),
    ('Wholesale', ['wholesal']),
    (
        'Traditional grocery',
        [
            'grocery',
            'kiosk',
            'dairy',
            'dried fruit',
            'spice',
            'household',
            'dhs',
            'diaper',
            'provision',
            'sari sari',
            'warung',
            'bodega',
            'kirana',
            'general store',
            'mom and pop',
        ],
    ),
    ('Other specialist', ['petrol', 'gas station', 'tobacco', 'phone', 'auto', 'stationar', 'librar', 'hardware']),
]


def channel_of(name, definition=''):
    n = f' {fold(name)} '
    for channel, keys in CHANNEL_RULES:
        if any(k in n for k in keys):
            return channel
    d = fold(definition)
    for channel, keys in CHANNEL_RULES:
        if any(k in d for k in keys):
            return channel
    return 'Other specialist'


def size_band(definition):
    d = str(definition or '').replace('²', '2').replace('sq. m', 'm2').replace('sqm', 'm2')
    rng = re.search(r'between\s*(\d[\d,.]*)\s*(?:-|and|to)\s*(\d[\d,.]*)\s*m', d, re.I) or re.search(
        r'(\d[\d,.]*)\s*-\s*(\d[\d,.]*)\s*m2', d
    )
    if rng:
        return f'{rng.group(1)}-{rng.group(2)} m2'
    up = re.search(r'(?:up to|under|less than|below|maximum of)\s*(\d[\d,.]*)\s*m', d, re.I) or re.search(
        r'<\s*(\d+)\s*m', d
    )
    if up:
        return f'<= {up.group(1)} m2'
    plus = re.search(r'(\d[\d,.]*)\s*\+\s*m2', d) or re.search(
        r'(?:more than|over|above|at least)\s*(\d[\d,.]*)\s*m', d, re.I
    )
    if plus:
        return f'{plus.group(1)}+ m2'
    return ''


_SIZE = re.compile(
    r'(?i)\(([^()]*\d[^()]*)\)|\b(?:up\s*to|upto|less than|more than|over)?\s*\d[\d,. ]*\+?\s*'
    r'(?:(?:-|–|to)\s*\d[\d,. ]*)?\s*(?:m2|m²|sqm|sq\.? ?m)\+?'
)


def search_label(name):
    """OTYPE name as a search word: 'Supermarkets 401-2500m2' -> 'Supermarkets',
    'Independent Large Supermarket (1001-2500m2)' -> 'Independent Large Supermarket'."""
    s = _SIZE.sub(' ', str(name))
    s = re.sub(r'\s+', ' ', s).strip(' -–:/,')
    return s or str(name).strip()


def build_outlet_kb(shoptypes, profile, languages=None):
    if shoptypes is None or shoptypes.empty:
        return pd.DataFrame()
    languages = languages or list(dict.fromkeys([*profile.get('news_editions', []), 'en']))
    rows = []
    for _, r in shoptypes.dropna(subset=['OTYPE_NM']).iterrows():
        name = str(r['OTYPE_NM']).strip()
        label = search_label(name)
        definition = r.get('DEFINITION', '')
        terms = {}
        fk = format_key(label, profile)
        # 'Large Groceries' adds nothing beyond the grocery words (news never says "large grocery"), and keeping it
        # would split outlet types that share a format into separate, near-identical searches
        own_label = not fk or fold(label).rstrip('s') == fold(fk).rstrip('s')
        for lang in languages:
            t = expand_otype_terms([label], profile, [lang])[1:]
            latin = lang not in ('ar', 'fa', 'ur', 'hi', 'th', 'ru', 'zh', 'ja', 'ko')
            if own_label and (lang == 'en' or (latin and fold(label) in ('hypermarket', 'supermarket', 'minimarket'))):
                t = [label, *t]
            if not t and latin:
                t = [label]  # no local word known yet: search the OTYPE name itself
            terms[lang] = list(dict.fromkeys(t))
        own = definition_brands(definition)
        pack = []  # country-pack chains for this format, one display name each (Latin first: brand queries are Latin)
        fkey = format_key(name, profile) or ''
        traditional = fkey in ('grocery', 'kiosk', 'tobacco')  # OSM 'chains' here are schemes/co-ops, not store brands
        for chain in [] if traditional else profile.get('brands_by_format', {}).get(fkey, []):
            names = [n for n in (chain if isinstance(chain, list) else [chain]) if _pack_alias_ok(n)]
            latin = [n for n in names if all(ord(c) < 0x250 for c in n)]
            if names and fold((latin or names)[0]) not in {fold(b) for b in own + pack}:
                pack.append((latin or names)[0])
        rows.append(
            {
                'OTYPE': r.get('OTYPE'),
                'OTYPE_NM': name,
                'channel': channel_of(name, definition),
                'size_band': size_band(definition) or size_band(name),
                'brands': own,
                'pack_brands': pack[:8],
                'terms': terms,
            }
        )
    kb = pd.DataFrame(rows)
    return kb.drop_duplicates(subset=['OTYPE_NM', 'channel', 'size_band']).reset_index(drop=True)
