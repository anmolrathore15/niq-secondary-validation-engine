"""Knowledge-base query builder (country-agnostic).

Packs several places into one Google News query per outlet type / chain /
channel, in each news language of the country profile:

    ("Tanger" OR "Tétouan" OR "Nador") ("hypermarché" OR "grande surface")
"""

import re
from datetime import timedelta

import pandas as pd

from src.knowledge.geography import search_names
from src.knowledge.country_profile import terms_for

FAMILIES = ['format', 'format_event', 'brand', 'channel', 'structural', 'unit_broad', 'national']

FAMILY_HELP = {
    'format': 'towns of the unit + format words (precise; good for modern trade)',
    'format_event': 'towns + format + opening/closure words',
    'brand': 'towns + chains named in the definition',
    'channel': 'towns + channel words (groceries, pharmacies...)',
    'structural': 'towns + markets / relocation / shopping-centre words',
    'unit_broad': 'only the unit name (e.g. Alger) + format and channel words: broader, finds city-level stories',
    'national': 'country name + format, channel and trade-regulation words: national stories, rolled up to units when they name a town',
}


def _q(term):
    term = str(term).strip()
    return f'"{term}"' if re.search(r"[\s\-']", term) or not term.isascii() else term


def group(terms):
    terms = [t for t in dict.fromkeys(terms) if str(t).strip()]
    if not terms:
        return ''
    return _q(terms[0]) if len(terms) == 1 else '(' + ' OR '.join(_q(t) for t in terms) + ')'


def date_suffix(start, end):
    return f'after:{start.isoformat()} before:{(end + timedelta(days=1)).isoformat()}'


def build_kb_queries(
    gazetteer,
    outlet_kb,
    units,
    otypes,
    start,
    end,
    profile,
    families=('format', 'brand'),
    languages=None,
    levels=None,
    places_per_query=5,
    max_groups_per_unit=3,
    terms_per_group=3,
):
    languages = languages or profile.get('news_editions', ['en'])
    kb = outlet_kb[outlet_kb.OTYPE_NM.isin(otypes)] if otypes else outlet_kb.iloc[0:0]
    rows = []
    for lang in languages:
        events = profile.get('event_terms', {}).get(lang, [])[:4]
        structural = profile.get('structural_terms', {}).get(lang, [])[:4]
        for unit in units:
            names = search_names(gazetteer, [unit], language=lang, levels=levels, profile=profile)
            chunks = [names[i : i + places_per_query] for i in range(0, len(names), places_per_query)][
                :max_groups_per_unit
            ]
            for gi, places in enumerate(chunks, start=1):
                pg = group(places)
                base = {
                    'unit': unit,
                    'places': ', '.join(places),
                    'place_group': gi,
                    'language': lang,
                    'geography': unit,
                    'enabled': True,
                }
                for _, k in kb.iterrows():
                    ft = k.terms.get(lang, [])[:terms_per_group]
                    if ft and 'format' in families:
                        rows.append(
                            {
                                **base,
                                'OTYPE_NM': k.OTYPE_NM,
                                'family': 'format',
                                'level': 'OTYPE',
                                'query': f'{pg} {group(ft)}',
                            }
                        )
                    if ft and events and 'format_event' in families:
                        rows.append(
                            {
                                **base,
                                'OTYPE_NM': k.OTYPE_NM,
                                'family': 'format_event',
                                'level': 'OTYPE',
                                'query': f'{pg} {group(ft[:2])} {group(events)}',
                            }
                        )
                    chains = (list(k.brands) + list(k.get('pack_brands', []) or []))[:6]
                    if (
                        chains and 'brand' in families and all(ord(c) < 0x250 for c in places[0])
                    ):  # Latin chain names need Latin places
                        rows.append(
                            {
                                **base,
                                'OTYPE_NM': k.OTYPE_NM,
                                'family': 'brand',
                                'level': 'OTYPE',
                                'query': f'{pg} {group(chains)}',
                            }
                        )
                if 'channel' in families:
                    for channel in sorted(set(kb.channel)):
                        ct = terms_for(profile.get('channel_terms', {}), channel, [lang])[:4]
                        if ct:
                            rows.append(
                                {
                                    **base,
                                    'OTYPE_NM': f'Channel: {channel}',
                                    'family': 'channel',
                                    'level': 'CHANNEL',
                                    'query': f'{pg} {group(ct)}',
                                }
                            )
                if 'structural' in families and structural:
                    rows.append(
                        {
                            **base,
                            'OTYPE_NM': 'Structural',
                            'family': 'structural',
                            'level': 'GEOGRAPHY',
                            'query': f'{pg} {group(structural)}',
                        }
                    )
        if 'unit_broad' in families or 'national' in families:
            rows += _broad_rows(gazetteer, kb, units, lang, families, profile, terms_per_group)
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    out['query_with_dates'] = out['query'] + ' ' + date_suffix(start, end)
    return merge_same_queries(out)


def merge_same_queries(df, keys=('query', 'language')):
    """Outlet types that share the same search words (Large / Medium / Small Groceries all search
    'grocery') get ONE query whose OTYPE_NM lists all of them, so the search runs once and its results
    count for every one of those outlet types. Before, only the first type was kept."""
    if df is None or df.empty or 'OTYPE_NM' not in df:
        return df
    keys = [k for k in keys if k in df]
    names = df.groupby(keys, sort=False)['OTYPE_NM'].agg(
        lambda s: ' | '.join(dict.fromkeys(n for v in s for n in str(v).split(' | ') if n))
    )
    first = df.drop_duplicates(subset=keys).set_index(keys)
    first['OTYPE_NM'] = names
    return first.reset_index()[list(df.columns)].reset_index(drop=True)


def _script_ok(term, lang):
    arabic = bool(re.search(r'[\u0600-\u06FF]', term))
    return arabic == (lang in ('ar', 'fa', 'ur'))


def _broad_rows(gazetteer, kb, units, lang, families, profile, terms_per_group):
    """Fewer, wider queries: unit name only, or the country name, with format/channel/trade words."""
    from src.knowledge.geography import search_names as _names

    out = []
    term_sets = []
    for _, k in kb.iterrows():
        ft = k.terms.get(lang, [])[:terms_per_group]
        if ft:
            term_sets.append((k.OTYPE_NM, 'OTYPE', ft))
    for channel in sorted(set(kb.channel)):
        ct = terms_for(profile.get('channel_terms', {}), channel, [lang])[:4]
        if ct:
            term_sets.append((f'Channel: {channel}', 'CHANNEL', ct))
    trade = profile.get('trade_terms', {}).get(lang, [])[:4]
    if trade:
        term_sets.append(('Structural', 'GEOGRAPHY', trade))
    if 'unit_broad' in families:
        for unit in units:
            unit_names = _names(gazetteer, [unit], language=lang, levels=['unit'], profile=profile)
            if not unit_names:
                continue  # internal unit label (e.g. 'North West'): nothing public to search
            pg = group(unit_names[:3])
            for name, level, terms in term_sets:
                out.append(
                    {
                        'unit': unit,
                        'places': ', '.join(unit_names[:3]),
                        'place_group': 0,
                        'language': lang,
                        'geography': unit,
                        'enabled': True,
                        'OTYPE_NM': name,
                        'family': 'unit_broad',
                        'level': level,
                        'query': f'{pg} {group(terms)}',
                    }
                )
    if 'national' in families:
        country = [
            a
            for a in profile.get('country_aliases', [])
            if _script_ok(a, lang) and a[:1].isupper() or (lang == 'ar' and _script_ok(a, lang))
        ][:2]
        if country:
            for name, level, terms in term_sets:
                out.append(
                    {
                        'unit': ', '.join(units),
                        'places': ', '.join(country),
                        'place_group': 0,
                        'language': lang,
                        'geography': ', '.join(units),
                        'enabled': True,
                        'OTYPE_NM': name,
                        'family': 'national',
                        'level': level,
                        'query': f'{group(country)} {group(terms)}',
                    }
                )
    return out


def split_dated_query(query, start, end, parts=4):
    base = re.sub(r'\s*after:\S+\s*before:\S+', '', query).strip()
    days = (end - start).days + 1
    step = max(1, -(-days // parts))
    out, s = [], start
    while s <= end:
        e = min(end, s + timedelta(days=step - 1))
        out.append(f'{base} {date_suffix(s, e)}')
        s = e + timedelta(days=1)
    return out


def query_groups(query):
    q = re.sub(r'(after|before):\S+', '', query)
    groups = [[a.strip().strip('"') for a in g.split(' OR ')] for g in re.findall(r'\(([^()]*)\)', q)]
    rest = re.sub(r'\([^()]*\)', ' ', q)
    groups += [[w] for w in re.findall(r'"[^"]+"|\S+', rest) if w.strip('"')]
    return [[a.strip('"') for a in g if a.strip('"')] for g in groups if g]
