"""Article extraction (LLM) + verification (code).

The LLM returns one record per story under a strict JSON schema. verify() then checks every field
against the story text, the gazetteer and the period. Only a record that passes every check COUNTS
toward the majority direction (src/llm/direction.py); anything uncertain goes to REVIEW.
"""

import re
from datetime import date

from src.core.vocabulary import fold, contains_term
from src.evidence.ai_claims import claim_dates
from src.knowledge.geography import tag_places, rollup
from src.llm.client import LLMError
from src.llm.context import extract_messages, context_hash, injection_flag

EVENTS = ['opened', 'closed', 'relocated', 'format_change', 'announced_only', 'none']
COUNTABLE = {'opened', 'closed', 'format_change'}


def _nullable(kind, **extra):
    return {'type': [kind, 'null'], **extra}


EXTRACT_SCHEMA = {
    'type': 'object',
    'additionalProperties': False,
    'required': [
        'event_type',
        'evidence_quote',
        'outlet',
        'chain',
        'place',
        'event_date',
        'store_count',
        'format_before',
        'format_after',
        'confidence',
    ],
    'properties': {
        'event_type': {'type': 'string', 'enum': EVENTS},
        'evidence_quote': {'type': 'string', 'description': 'verbatim span from the story, max 300 chars'},
        'outlet': _nullable('string'),
        'chain': _nullable('string'),
        'place': _nullable('string', description='place words exactly as written in the story'),
        'event_date': _nullable('string', description='date words as written, or YYYY-MM-DD / YYYY-MM'),
        'store_count': _nullable('integer'),
        'format_before': _nullable('string'),
        'format_after': _nullable('string'),
        'confidence': {'type': 'string', 'enum': ['high', 'medium', 'low']},
    },
}


def extract(client, card, story, guard=None, budget=None, retries=1):
    """(record or None, meta). On repeated failure returns None so the caller keeps rule-based labels."""
    msgs = extract_messages(card, story, guard)
    meta = {
        'story_id': story.story_id,
        'context_hash': context_hash(msgs),
        'model': client.cfg.model,
        'injection_flag': injection_flag(f'{story.title} {story.snippet} {story.body}'),
        'error': '',
    }
    for attempt in range(retries + 1):
        try:
            res = client.chat(msgs, schema=EXTRACT_SCHEMA, schema_name='store_event', budget=budget)
            meta.update(latency_s=res.latency_s, usage=res.usage, attempts=attempt + 1)
            return res.data, meta
        except LLMError as e:
            meta['error'] = f'{e.kind}: {e}'
            if e.kind not in ('SCHEMA', 'TIMEOUT'):
                break
    return None, meta


def _period(card):
    return date.fromisoformat(card.start), date.fromisoformat(card.end)


def _has_any(text, terms):
    return any(contains_term(text, t) for t in terms if t)


def verify(record, card, story, profile, place_idx=None, rule=None, injection=False):
    """Checks + status for one extracted record.

    status: COUNTED (passes all checks, countable event) | NOT_EVENT (no event, quote valid)
            | REVIEW (something unconfirmed or rules disagree) | REJECTED (quote not in the story).
    """
    rec = dict(record or {})
    story_txt = fold(story.text())
    quote = fold(rec.get('evidence_quote', ''))
    out = {**rec, 'story_id': story.story_id, 'checks': {}, 'flags': []}
    ck = out['checks']

    ck['quote_ok'] = bool(quote) and len(rec.get('evidence_quote', '')) <= 320 and quote in story_txt
    if not ck['quote_ok']:
        out['status'] = 'REJECTED'
        out['direction'] = 0
        return out

    ev = rec.get('event_type', 'none')
    dterms = profile.get('direction_terms', {})
    words = {
        'opened': [w for ws in dterms.get('opening', {}).values() for w in ws],
        'closed': [w for ws in dterms.get('closure', {}).values() for w in ws],
    }
    any_event = [w for ws in profile.get('event_terms', {}).values() for w in ws] + words['opened'] + words['closed']
    stem_hit = lambda txt, ws: any(contains_term(txt, w) or (len(fold(w)) >= 5 and fold(w) in txt) for w in ws if w)
    ck['event_ok'] = stem_hit(quote, words.get(ev, any_event)) if ev not in ('none', 'announced_only') else True

    place = rec.get('place') or ''
    if place:
        in_story = contains_term(story_txt, place)
        if place_idx is not None:
            units = {fold(u) for u in rollup(tag_places(place, place_idx))}
            ck['place_ok'] = in_story and fold(card.unit) in units
        else:
            names = {fold(card.unit), *[fold(p) for p in card.places]}
            ck['place_ok'] = in_story and any(n and (n in fold(place) or fold(place) in n) for n in names)
    else:
        ck['place_ok'] = None  # not stated: the rule-based place tag decides

    start, end = _period(card)
    span = claim_dates(rec.get('event_date')) if rec.get('event_date') else None
    if span is None and story.published:
        span = claim_dates(story.published[:10])
    ck['date_ok'] = None if span is None else (span[0] <= end and span[1] >= start)
    years = set(re.findall(r'\b20\d\d\b', story_txt))
    if span and years and str(span[0].year) not in years and rec.get('event_date'):
        ck['date_ok'] = False

    n = rec.get('store_count')
    ck['count_ok'] = True if n in (None, '') else bool(re.search(rf'(?<!\d){int(n)}(?!\d)', quote))

    target_terms = [card.otype, *card.format_terms]
    ck['otype_ok'] = _has_any(story_txt, target_terms) or _has_any(fold(rec.get('outlet') or ''), target_terms)

    if rule is not None:  # deterministic classifier disagrees -> review, never silent
        if ev in COUNTABLE and rule.get('store_event') is False:
            out['flags'].append('RULES_NO_EVENT')
        if rule.get('geography_status') == 'GEOGRAPHY_OTHER':
            out['flags'].append('RULES_OTHER_UNIT')
        if rule.get('otype_status') == 'OTYPE_MISMATCH':
            out['flags'].append('RULES_OTHER_FORMAT')
    if injection:
        out['flags'].append('INJECTION_TEXT')
    if rec.get('confidence') == 'low':
        out['flags'].append('LOW_CONFIDENCE')

    out['direction'] = story_direction(rec, card)
    if ev in ('none', 'announced_only', 'relocated'):
        out['status'] = 'NOT_EVENT'
        out['direction'] = 0
    elif all(v is not False for v in ck.values()) and ck['date_ok'] is True and ck['otype_ok'] and not out['flags']:
        out['status'] = 'COUNTED'
    else:
        out['status'] = 'REVIEW'
    return out


def story_direction(rec, card):
    ev = rec.get('event_type')
    if ev == 'opened':
        return 1
    if ev == 'closed':
        return -1
    if ev == 'format_change':
        terms = [card.otype, *card.format_terms]
        if _has_any(fold(rec.get('format_after') or ''), terms):
            return 1
        if _has_any(fold(rec.get('format_before') or ''), terms):
            return -1
    return 0
