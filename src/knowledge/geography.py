"""Geography knowledge base (gazetteer), country-agnostic.

Built row by row from the Masterframe: every PSU contributes its reporting
unit and the cleaned place names of each geography level. A place therefore
rolls up to the unit(s) its PSUs belong to, even when reporting units cut
across administrative boundaries. All country specifics (admin words, local
aliases, ambiguous names, transliteration rules) come from the country profile.
"""

import re

import pandas as pd
from rapidfuzz.fuzz import ratio
from rapidfuzz.process import extract

from src.core.vocabulary import fold, contains_term
from src.knowledge.masterframe_prep import normalise_columns, detect_roles, infer_levels, level_plan

SCRIPTS = {
    'ar': r'[؀-ۿ]',
    'fa': r'[؀-ۿ]',
    'ur': r'[؀-ۿ]',
    'hi': r'[ऀ-ॿ]',
    'mr': r'[ऀ-ॿ]',
    'th': r'[฀-๿]',
    'ru': r'[Ѐ-ӿ]',
    'uk': r'[Ѐ-ӿ]',
    'zh': r'[一-鿿]',
    'ja': r'[぀-ヿ一-鿿]',
    'ko': r'[가-힯]',
}
NON_LATIN = '|'.join(set(SCRIPTS.values()))


def in_script(name, language):
    pattern = SCRIPTS.get(language)
    if pattern:
        return bool(re.search(pattern, name))
    return not re.search(NON_LATIN, name)


def _words(profile, key):
    return sorted({fold(w) for w in profile.get(key, [])}, key=len, reverse=True)


def clean_place(label, profile):
    """Generic cleaning: admin prefixes, '(Mun.)'-type markers, '(Municipalities: A / B)' lists,
    'X-Cercle de Y' splits, underscores. Returns [main name, *listed sub-names]."""
    s = str(label if label is not None else '').strip()
    if not s or s.lower() in ('nan', 'none', 'null'):
        return []
    markers = profile.get('_parenthetical_set')
    if markers is None:
        markers = {fold(m).strip('.') for m in profile.get('parenthetical_markers', [])}
    drop_words = [fold(w) for w in profile.get('parenthetical_drop_words', []) if str(w).strip()]
    list_words = _words(profile, 'name_list_words')
    inner = []
    for m in re.finditer(r'\(([^()]*)\)', s):
        body = m.group(1)
        if fold(body).strip(' .') in markers or any(w in fold(body) for w in drop_words):
            continue
        body_f = body
        for w in list_words:
            body_f = re.sub(rf'(?i)\b{re.escape(w)}\b\s*:?', ' ', body_f)
        inner += [x for x in re.split(r'/|&|,|;|\bet\b|\band\b', body_f) if x.strip(' :.')]
    s = re.sub(r'\([^()]*\)', ' ', s)
    for marker in profile.get('admin_split_markers', []):
        s = re.split(rf'(?i)-\s*{re.escape(marker)}\b', s)[0]
    prefixes = '|'.join(re.escape(p) for p in sorted(profile.get('admin_prefixes', []), key=len, reverse=True))
    connectors = '|'.join(re.escape(c) for c in profile.get('connector_words', []))
    suffixes = '|'.join(re.escape(x) for x in sorted(profile.get('admin_suffixes', []), key=len, reverse=True))
    out = []
    for part in [s, *inner]:
        part = part.replace('_', ' ').replace('’', "'")
        for _ in range(2):
            stripped = re.sub(rf'(?i)^\s*(?:{prefixes})\b\.?\s*', '', part)
            if stripped != part:  # connectors ('de', 'du', "d'") only follow an admin word
                stripped = re.sub(rf"(?i)^\s*(?:{connectors})(?:\s+|')", '', stripped)
            part = stripped
        if suffixes:  # 'Matzikama NU', 'Kliprand SP' -> the place name
            part = re.sub(rf'(?i)\s+(?:{suffixes})\.?\s*$', '', part)
        part = re.sub(r'\s+', ' ', part).strip(" -.'/:")
        letters = sum(ch.isalpha() for ch in part)
        if len(part) > 1 and letters >= 2 and letters >= 0.6 * len(part.replace(' ', '')):  # drop '262 890'-type codes
            out.append(_title(part) if part.isupper() or part.islower() else part)
    return list(dict.fromkeys(out))


def _title(text):
    """'MADINET 10TH OF RAMADAN' -> 'Madinet 10th Of Ramadan' (str.title() would give '10Th')."""
    return ' '.join(w[:1].upper() + w[1:].lower() if w[:1].isalpha() else w.lower() for w in text.split(' '))


def _variants(name, rules):
    """Transliteration variants from profile rules, e.g. Bni <-> Beni, Oulad <-> Ouled."""
    f = f' {fold(name)} '
    out = set()
    for a, b in rules:
        fa, fb = f' {fold(a)}', f' {fold(b)}'
        for x, y in ((fa, fb), (fb, fa)):
            if x in f:
                out.add(f.replace(x, y).strip())
    return [v for v in out if v and v != fold(name)]


_CODE_PREFIX = re.compile(r'^\s*\d{1,6}\s+(?=[^\W\d_])')


def _code_prefixed(series, share=0.8):
    """True when most distinct labels of a column start with a numeric code ('70 AL KHEESA').
    Decided per column, so real names that start with a number ('6 October', '15 May') are kept."""
    vals = series.dropna().astype(str).str.strip().unique()
    return len(vals) >= 5 and sum(bool(_CODE_PREFIX.match(v)) for v in vals) >= share * len(vals)


def _strip_code(value):
    return _CODE_PREFIX.sub('', str(value)) if value is not None else value


_SUFFIX_TOKEN = re.compile(r'^[^\W\d_]{1,12}$')


def detect_admin_suffixes(df, columns, min_share=0.08, min_count=3):
    """Words that end many place names of a column ('Fakous Center', 'Matzikama NU', 'Al Amrya 2nd Section'):
    admin labels to strip before searching. Returns [(suffix, share, column)], most frequent first.
    The app shows them for confirmation, because a real name can end the same way ('Nasr City')."""
    found = {}
    for col in columns:
        if col not in df:
            continue
        vals = [fold(v) for v in df[col].dropna().astype(str).str.strip().unique() if str(v).strip()]
        multi = [v.split() for v in vals if len(v.split()) >= 2]
        if len(vals) < 10 or not multi:
            continue
        for n in (2, 1):  # two-word endings first ('center rural'), then one word
            counts = {}
            for w in multi:
                if len(w) > n:
                    end = ' '.join(w[-n:])
                    if all(_SUFFIX_TOKEN.match(x) for x in w[-n:]):
                        counts[end] = counts.get(end, 0) + 1
            for end, c in counts.items():
                share = c / len(vals)
                if c >= min_count and share >= min_share and end not in found:
                    found[end] = (round(share, 3), col)
    return sorted(((k, v[0], v[1]) for k, v in found.items()), key=lambda x: -x[1])


def build_gazetteer(df, profile, plan=None, roles=None):
    """One row per (place, level, unit) with weights, aliases and search/tag flags."""
    data = normalise_columns(df)
    roles = roles or detect_roles(data, profile)
    if plan is None:
        plan = level_plan(data, roles, infer_levels(data, roles))
    if roles.get('scope') and roles.get('scope_value'):
        data = data[data[roles['scope']].astype(str) == roles['scope_value']]
    weight = (
        pd.to_numeric(data[roles['weight']], errors='coerce').fillna(0)
        if roles.get('weight')
        else pd.Series(1, index=data.index)
    )
    urb = data[roles['urbanity']].astype(str) if roles.get('urbanity') else pd.Series('', index=data.index)
    unit_col = plan[0][1]
    data = data.assign(_w=weight.values, _u=urb.values)
    cache = {}

    def cleaned(value):  # each distinct raw label is cleaned once
        if value not in cache:
            cache[value] = clean_place(value, profile)
        return cache[value]

    rows = []
    coded = {c: _code_prefixed(data[c]) for _, c, _ in plan if c in data}
    # bracket notes that repeat another place of the frame ('Giza (Cairo)') are notes, not aliases
    known = {fold(v).strip(' .') for _, c, _ in plan if c in data for v in data[c].dropna().astype(str).unique()}
    profile = {
        **profile,
        '_parenthetical_set': {fold(m).strip('.') for m in profile.get('parenthetical_markers', [])} | known,
    }
    for level_no, (label, col, searchable) in enumerate(plan):
        cols = [unit_col] if col == unit_col else [unit_col, col]
        grouped = (
            data.dropna(subset=cols)
            .groupby(cols, sort=False)
            .agg(_w=('_w', 'sum'), _n=('_w', 'size'), _u=('_u', lambda s: '/'.join(sorted(set(map(str, s))))))
        )
        for keys, agg_row in grouped.iterrows():
            unit_raw = keys if col == unit_col else keys[0]
            raw = keys if col == unit_col else keys[1]
            unit_names = cleaned(_strip_code(unit_raw) if coded.get(unit_col) else unit_raw)
            unit = unit_names[0] if unit_names else ''
            for name in cleaned(_strip_code(raw) if coded.get(col) else raw):
                rows.append((name, label, level_no, col, searchable, unit, agg_row._u, agg_row._w, agg_row._n))
    g = pd.DataFrame(
        rows,
        columns=[
            'place',
            'level',
            'level_no',
            'source_column',
            'level_searchable',
            'unit',
            'urbanity',
            'store_count',
            'psu_rows',
        ],
    )
    if g.empty:
        return g
    g['key'] = g['place'].map(fold)
    agg = g.groupby(['key', 'level', 'unit'], as_index=False).agg(
        place=('place', 'first'),
        level_no=('level_no', 'first'),
        source_column=('source_column', 'first'),
        level_searchable=('level_searchable', 'first'),
        urbanity=('urbanity', lambda s: '/'.join(sorted(set(map(str, s))))),
        store_count=('store_count', 'sum'),
        psu_count=('psu_rows', 'sum'),
    )
    agg = agg.sort_values('store_count', ascending=False).reset_index(drop=True)
    agg['aliases'] = [[] for _ in range(len(agg))]
    keep, buckets = [], {}
    for i, row in agg.iterrows():
        bucket = (row.level, row.unit, row.key[:3])
        target = (
            None
            if not row.level_searchable
            else next((j for j in buckets.get(bucket, []) if ratio(agg.at[j, 'key'], row.key) >= 88), None)
        )
        if target is None:
            keep.append(i)
            buckets.setdefault(bucket, []).append(i)
        else:
            agg.at[target, 'aliases'].append(row.place)
            agg.at[target, 'store_count'] += row.store_count
            agg.at[target, 'psu_count'] += row.psu_count
    agg = agg.loc[keep].reset_index(drop=True)

    city = {fold(k): v for k, v in profile.get('city_aliases', {}).items()}
    geo = profile.get('geonames_aliases', {})
    rules = profile.get('transliteration_rules', [])
    internal_words = set(_words(profile, 'internal_zone_words'))
    ambiguous = set(_words(profile, 'ambiguous_places'))
    generic = re.compile(r'\b(' + '|'.join(re.escape(w) for w in _words(profile, 'generic_place_words')) + r'|\d+)\b')
    estate_rx = (
        re.compile(r'\b(' + '|'.join(re.escape(w) for w in _words(profile, 'estate_words')) + r')\b')
        if profile.get('estate_words')
        else re.compile(r'(?!x)x')
    )
    all_keys = set(agg.key)
    key_list = list(all_keys)
    long_keys = {k for k in all_keys if len(k) >= 5}
    non_public = {fold(u) for u in profile.get('non_public_units', [])}
    flags = []
    for i, row in agg.iterrows():
        extra = city.get(row.key) or next((v for k, v in city.items() if ratio(k, row.key) >= 90), [])
        geo_extra = geo.get(row.key, [])  # GeoNames: exact folded match only
        aliases = list(
            dict.fromkeys(
                [*row.aliases, *[a for a in [*extra, *geo_extra] if fold(a) != row.key], *_variants(row.place, rules)]
            )
        )
        agg.at[i, 'aliases'] = aliases
        tokens = set(row.key.split())
        internal = (bool(tokens) and tokens <= internal_words) or row.key in non_public
        parts = [p.strip() for p in re.split(r'\s-\s|-|/|&', row.key) if len(p.strip()) >= 4]
        composite = False
        if len(parts) >= 2:  # 'A - B' where both parts are known places (C-speed fuzzy lookup)

            def known(part, own=row.key):
                hits = extract(part, key_list, scorer=ratio, score_cutoff=88, limit=2)
                return any(h[0] != own for h in hits)

            composite = sum(known(p) for p in parts) >= 2
        words = row.key.split()
        if not composite and len(words) >= 4:  # contains another known name as a word sequence
            grams = {' '.join(words[a:b]) for a in range(len(words)) for b in range(a + 1, len(words) + 1)}
            composite = bool((grams - {row.key}) & long_keys)
        is_amb = row.key in ambiguous or len(row.key) < 4
        estate = bool(re.search(r'\d', row.key)) or bool(estate_rx.search(row.key))  # 'Cite Des 102 Logements'
        finest_generic = (not row.level_searchable) and (len(row.key) < 5 or bool(generic.search(row.key)))
        flags.append(
            {
                'internal': internal,
                'composite': composite,
                'ambiguous': is_amb,
                'searchable': bool(row.level_searchable)
                and not internal
                and not composite
                and not is_amb
                and not estate,
                'taggable': not internal and not finest_generic,
            }
        )
    agg = pd.concat([agg, pd.DataFrame(flags)], axis=1)
    return agg.sort_values(['unit', 'level_no', 'store_count'], ascending=[True, True, False]).reset_index(drop=True)


def place_index(gazetteer, profile=None):
    """{folded name: [rows]}; each row carries its own ambiguity flag (aliases like 'Salé' -> 'sale')."""
    ambiguous = set(_words(profile or {}, 'ambiguous_places'))
    idx = {}
    for _, row in gazetteer.iterrows():
        if not row.taggable:
            continue
        for name in [row.place, *row.aliases]:
            f = fold(name)
            if len(f) < 3:
                continue
            item = row.to_dict()
            item['matched'] = name
            item['ambiguous'] = bool(row.ambiguous) or f in ambiguous or len(f) < 4
            item['finest'] = not bool(row.level_searchable)
            idx.setdefault(f, []).append(item)
    return idx


def tag_places(text, index, max_tokens=6):
    """Places in text; longest match wins; ambiguous and finest-level names need a firm place in the same unit."""
    tokens = fold(text).split()
    found, i = [], 0
    while i < len(tokens):
        hit = None
        for n in range(min(max_tokens, len(tokens) - i), 0, -1):
            key = ' '.join(t.strip('.,;:!?()"«»') for t in tokens[i : i + n])
            if key in index:
                hit = (n, index[key])
                break
        if hit:
            found.extend(hit[1])
            i += hit[0]
        else:
            i += 1
    firm = [r for r in found if not r['ambiguous'] and not r['finest']]
    units = {r['unit'] for r in firm}
    extra = [r for r in found if (r['ambiguous'] or r['finest']) and r['unit'] in units]
    seen, out = set(), []
    for r in firm + extra:
        k = (r['place'], r['level'], r['unit'])
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


def rollup(places):
    return list(dict.fromkeys(r['unit'] for r in places if r.get('unit')))


def search_names(gazetteer, units, language='fr', levels=None, top_n=None, profile=None):
    """Public names to search for the chosen units, strongest store count first."""
    g = gazetteer[gazetteer.unit.isin(units) & gazetteer.searchable]
    if levels:
        g = g[g.level.isin(levels)]
    g = g.sort_values(['level_no', 'store_count'], ascending=[True, False])
    unit_rows = g[g.level == 'unit']
    rest = g[g.level != 'unit'].sort_values('store_count', ascending=False)
    ambiguous = set(_words(profile or {}, 'ambiguous_places'))
    chosen = []

    def add(name, curated=False):
        f = fold(name)
        covered = any(contains_term(f, fold(c)) for c in chosen)
        if f and (curated or f not in ambiguous) and not covered and all(ratio(f, fold(c)) < 90 for c in chosen):
            chosen.append(name)

    for _, row in pd.concat([unit_rows, rest]).iterrows():
        if row.level == 'unit':
            parts = [a for a in row.aliases if fold(a) != row.key and contains_term(row.key, fold(a))]
            cands = parts if len(parts) >= 2 else [row.place, *row.aliases]  # 'Rabat_Sale' -> 'Rabat', 'Salé'
            for a in [c for c in cands if in_script(c, language)][:2]:
                add(a, curated=True)
            continue
        cands = [a for a in [row.place, *row.aliases] if in_script(a, language)]
        if cands:
            add(cands[0])
    return chosen[:top_n] if top_n else chosen
