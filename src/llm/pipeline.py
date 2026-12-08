"""LLM review of the news evidence: extract + verify one representative article per story, then vote.

Used by tab 4 ("LLM evidence review") and testable without Streamlit. Inputs are the evidence frame
(articles_to_frame + assign_stories) and a context dict; nothing from the Masterframe except public place
names reaches the model, and the NIQ universe direction is used only in direction.compare().
"""

import pandas as pd

from src.core.vocabulary import fold
from src.llm.client import LLMError
from src.llm.context import CaseCard, Story, EgressBlocked
from src.llm.direction import verdict, compare, recommendation, source_tier
from src.llm.extract import extract, verify

RECORD_COLUMNS = [
    'cell_unit',
    'cell_otype',
    'story_id',
    'status',
    'event_type',
    'direction',
    'evidence_quote',
    'place',
    'event_date',
    'store_count',
    'chain',
    'failed_checks',
    'flags',
    'strength',
    'tier',
    'publisher',
    'title',
    'url',
    'context_hash',
    'error',
]


def _first_unit(row):
    for col in ('mbd_target', 'mbd_rollup'):
        v = str(row.get(col) or '').split(',')[0].strip()
        if v:
            return v
    return ''


def pick_stories(articles, max_stories=30, strengths=('STRONG', 'MODERATE')):
    """One article per story (highest score), include_default only, best first."""
    if articles is None or articles.empty:
        return articles
    a = articles[articles.include_default.fillna(False).astype(bool) & articles.evidence_strength.isin(strengths)]
    if a.empty:
        return a
    key = 'story_id' if 'story_id' in a else 'url'
    a = a.sort_values('score', ascending=False).drop_duplicates(key)
    return a.head(max_stories)


def review(articles, ctx, client, max_stories=30, guard=None, budget=None, nue=None, progress=None):
    """(records frame, verdicts frame).

    ctx: country, profile, terms_for(otype) -> list of outlet words, places_for(unit) -> list of place names,
         place_idx (optional), allowlist (optional publisher names).
    nue: optional {(unit, otype): 'up'|'down'|'none'} for the comparison step.
    """
    picked = pick_stories(articles, max_stories)
    rows = []
    if picked is None or picked.empty:
        return pd.DataFrame(columns=RECORD_COLUMNS), pd.DataFrame()
    start, end = ctx['start'], ctx['end']
    for i, (_, a) in enumerate(picked.iterrows(), start=1):
        unit, otype = _first_unit(a), str(a.get('otype_target') or '').strip()
        card = CaseCard(
            ctx['country'],
            unit or ctx['country'],
            ctx['places_for'](unit) if unit else [],
            otype,
            ctx['terms_for'](otype),
            str(start),
            str(end),
            ctx.get('languages', ['en']),
        )
        pub = a.get('published_at')
        story = Story(
            str(a.get('story_id', i)),
            str(a.get('title') or ''),
            str(a.get('snippet') or ''),
            source=str(a.get('source') or ''),
            published=str(pub)[:10] if pub is not None else '',
            url=str(a.get('url') or ''),
            provider=str(a.get('provider') or ''),
        )
        base = {
            'cell_unit': unit,
            'cell_otype': otype,
            'story_id': story.story_id,
            'strength': a.get('evidence_strength'),
            'tier': source_tier(story.provider, story.source, ctx.get('allowlist', ())),
            'publisher': story.source,
            'title': story.title,
            'url': story.url,
        }
        try:
            rec, meta = extract(client, card, story, guard=guard, budget=budget)
        except EgressBlocked as e:  # a confidential value would have been sent: skip this story
            rows.append({**base, 'status': 'BLOCKED', 'error': str(e)})
            continue
        except LLMError as e:
            rows.append({**base, 'status': 'NOT_RUN', 'error': f'{e.kind}: {e}'})
            break
        if rec is None and str(meta.get('error', '')).startswith(('BUDGET', 'AUTH', 'NOT_FOUND', 'NETWORK')):
            rows.append({**base, 'status': 'NOT_RUN', 'error': meta['error']})
            break  # no point calling again: stop and keep what was done
        if rec is None:
            rows.append({**base, 'status': 'RULES_ONLY', 'error': meta['error'], 'context_hash': meta['context_hash']})
            continue
        rule = {
            'store_event': bool(a.get('store_event')),
            'geography_status': a.get('geography_status'),
            'otype_status': a.get('otype_status'),
        }
        v = verify(
            rec,
            card,
            story,
            ctx['profile'],
            place_idx=ctx.get('place_idx'),
            rule=rule,
            injection=meta['injection_flag'],
        )
        rows.append(
            {
                **base,
                **{
                    k: v.get(k)
                    for k in (
                        'status',
                        'event_type',
                        'direction',
                        'evidence_quote',
                        'place',
                        'event_date',
                        'store_count',
                        'chain',
                    )
                },
                'failed_checks': ', '.join(k for k, x in v['checks'].items() if x is False),
                'flags': ', '.join(v['flags']),
                'context_hash': meta['context_hash'],
                'error': '',
            }
        )
        if progress:
            progress(i / len(picked))
    records = pd.DataFrame(rows).reindex(columns=RECORD_COLUMNS)
    cells = []
    for (unit, otype), g in records.groupby(['cell_unit', 'cell_otype'], dropna=False):
        vd = verdict(g.to_dict('records'))
        want = (nue or {}).get((unit, otype)) or (nue or {}).get(('*', '*'))
        cmp_ = compare(vd['direction'], want) if want else ''
        cells.append(
            {
                'unit': unit,
                'otype': otype,
                **vd,
                'niq_change': want or '',
                'comparison': cmp_,
                'recommendation': recommendation(cmp_) if cmp_ else '',
                'stories_reviewed': len(g),
                'counted': int((g.status == 'COUNTED').sum()),
                'review': int((g.status == 'REVIEW').sum()),
                'rejected': int((g.status == 'REJECTED').sum()),
            }
        )
    return records, pd.DataFrame(cells)


def places_lookup(gazetteer, limit=15):
    """unit -> its most important searchable place names (public names only)."""
    if gazetteer is None or gazetteer.empty:
        return lambda unit: []
    g = gazetteer[gazetteer.searchable].sort_values('store_count', ascending=False)
    by_unit = {fold(u): list(dict.fromkeys(x.place.tolist()))[:limit] for u, x in g.groupby('unit')}
    return lambda unit: by_unit.get(fold(unit), [])
