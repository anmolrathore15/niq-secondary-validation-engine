"""Shared news-evaluation step (used by the app and tools/feasibility_test.py)."""

from src.core.queries import clean_otype_name
from src.core.vocabulary import expand_otype_terms
from src.evidence.classify import classify
from src.evidence.ranking import rank_article
from src.knowledge.country_profile import terms_for
from src.knowledge.geography import tag_places, rollup


OTYPE_SEP = ' | '


def split_otypes(name):
    """'Large Groceries | Small Groceries' -> both names (one query can serve several outlet types)."""
    return [n.strip() for n in str(name or '').split(OTYPE_SEP) if n.strip()]


def terms_for_row(name, family, profile, outlet_kb=None):
    """Words that count as the outlet type for one query row."""
    if OTYPE_SEP in str(name):
        return list(dict.fromkeys(t for n in split_otypes(name) for t in terms_for_row(n, family, profile, outlet_kb)))
    langs = list(dict.fromkeys([*profile.get('news_editions', []), 'en']))
    if family in ('structural_context', 'structural') or name == 'Structural':
        return [t for l in langs for k in ('structural_terms', 'trade_terms') for t in profile.get(k, {}).get(l, [])]
    if name.startswith('Channel: '):
        return terms_for(profile.get('channel_terms', {}), name[9:], langs)
    terms = expand_otype_terms(clean_otype_name(name), profile)
    if outlet_kb is not None and not outlet_kb.empty and name in set(outlet_kb.OTYPE_NM):
        k = outlet_kb[outlet_kb.OTYPE_NM == name].iloc[0]
        terms = list(dict.fromkeys([*terms, *[t for v in k.terms.values() for t in v]]))
    return terms


def target_units(row, place_idx):
    if place_idx is None:
        return None
    cell = str(row.get('unit', '') or '').strip()
    return (
        [u.strip() for u in cell.split(',') if u.strip()]
        if cell
        else rollup(tag_places(str(row['geography']), place_idx))
    )


def evaluate(found, row, query_text, ctx):
    """classify + rank every article found for one query row. ctx keys: profile, country, aliases,
    brand_map, outlet_kb, place_idx, start, end."""
    name = str(row['OTYPE_NM']).strip()
    terms = terms_for_row(name, row.get('family', ''), ctx['profile'], ctx.get('outlet_kb'))
    targets = target_units(row, ctx.get('place_idx'))
    for article in found:
        classify(
            article,
            ctx['country'],
            row['geography'],
            terms,
            ctx['start'],
            ctx['end'],
            country_aliases=ctx.get('aliases', ()),
            brand_map=ctx.get('brand_map'),
            target_otype=name,
            place_idx=ctx.get('place_idx') if targets else None,
            target_units=targets,
            profile=ctx['profile'],
        )
        rank_article(article, query_text, row['geography'], terms, ctx['start'], ctx['end'])
    return found
