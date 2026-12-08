"""AI Mode answers -> checked claims.

Guardrails (all deterministic, applied after the answer):
1. Reference link: each claim must point to a link Google returned in `references`
   (or, failing a URL, match one reference's title/snippet on its chain and place words).
2. Same rules as news: the reference's own title + snippet go through classify() for the
   case's country, reporting unit, outlet type and store-event words.
3. Date: the claimed date must fall inside the period; a different year in the reference text
   contradicts it.
4. Numbers: a claimed store count must appear in the reference text.
5. Place: the claimed town/district must roll up to the target reporting unit.
6. Corroboration: the same story in the RSS / SerpApi news results (by URL or title).
'NO VERIFIED EVENTS' is a valid answer (abstention). Prose without the event format is ignored.
No client columns, store-level rows or NUE figures are ever put in the prompt.
"""

import re
from datetime import date, datetime, timezone

from rapidfuzz.fuzz import token_set_ratio

from src.core.dedupe import url_key
from src.core.models import Article
from src.core.vocabulary import fold, contains_term
from src.evidence.classify import classify
from src.knowledge.geography import tag_places, rollup

NO_EVENTS = 'NO VERIFIED EVENTS'
URL_RX = re.compile(r'https?://[^\s|)\]>"]+')
MD_LINK = re.compile(r'\[([^\]]*)\]\((https?://[^)\s]+)\)')
LANG_NAMES = {'en': 'English', 'fr': 'French', 'ar': 'Arabic', 'hi': 'Hindi', 'es': 'Spanish', 'pt': 'Portuguese'}
STATUSES = ['SUPPORTED', 'PARTIAL', 'UNSUPPORTED']


def build_prompt(case, profile, languages):
    """Neutral question for one case. `case`: country, unit, places, otype, terms, start, end.
    The NUE direction is deliberately not included, so the model cannot just confirm it."""
    langs = ', '.join(LANG_NAMES.get(l, l) for l in languages)
    terms = [t for t in case.get('terms', []) if t][:6]
    fmt = case['otype'] + (f' ({", ".join(t for t in terms if fold(t) != fold(case["otype"]))})' if terms else '')
    places = [p for p in case.get('places', []) if fold(p) != fold(case['unit'])][:8]
    where = case['unit'] + (f' (including {", ".join(places)})' if places else '')
    return (
        'You are checking retail market changes for a market-research audit.\n'
        f'Question: between {case["start"]} and {case["end"]}, were any {fmt} outlets opened, closed or relocated in '
        f'{where}, {case["country"]}? Check local news in {langs}.\n'
        'Rules:\n'
        '- Report only specific events that a source reports: a dated opening, closure or relocation, or a published '
        'count of such outlets.\n'
        '- Do not estimate or generalise ("the sector is growing" is not an event). Do not invent dates, numbers, '
        'chains or places.\n'
        f'- If nothing can be verified, answer exactly: {NO_EVENTS}\n'
        '- One line per event, in exactly this format:\n'
        'EVENT | date (YYYY-MM-DD or YYYY-MM) | opened/closed/relocated/other | chain or outlet type | town or district '
        '| number of stores or Unknown | source URL'
    )


def _cells(line):
    cells = [c.strip() for c in line.strip().strip('|').split('|')]
    if cells and fold(cells[0]).strip('*: ') in ('event', 'evenement', 'حدث'):
        cells = cells[1:]
    return cells


def parse_claims(text):
    """(claims, abstained). Each claim: date, event, outlet, place, stores, source, url, line."""
    claims = []
    abstained = NO_EVENTS.casefold() in str(text or '').casefold()
    for raw in str(text or '').splitlines():
        line = raw.strip().lstrip('-*0123456789. ').strip()
        if line.count('|') < 4:
            continue
        cells = _cells(line)
        if not cells or all(set(c) <= set('-: ') for c in cells):
            continue  # markdown separator row
        head = ' '.join(fold(c) for c in cells)
        if 'source url' in head or head.startswith('date') or 'chain or outlet' in head:
            continue  # header row
        cells += [''] * (6 - len(cells))
        links = MD_LINK.findall(line)
        urls = [u for _, u in links] or URL_RX.findall(line)
        claims.append(
            {
                'date': cells[0],
                'event': cells[1],
                'outlet': cells[2],
                'place': cells[3],
                'stores': cells[4],
                'source': ' '.join(cells[5:]).strip(),
                'url': urls[0].rstrip('.,;') if urls else '',
                'line': raw.strip(),
            }
        )
    return claims, abstained and not claims


def claim_dates(value):
    """(first day, last day) of the claimed date, or None."""
    v = str(value or '')
    m = re.search(r'(20\d\d)-(\d{1,2})-(\d{1,2})', v)
    if m:
        try:
            d = date(int(m[1]), int(m[2]), int(m[3]))
            return d, d
        except ValueError:
            pass
    m = re.search(r'(\d{1,2})/(\d{1,2})/(20\d\d)', v)
    if m:
        try:
            d = date(int(m[3]), int(m[2]), int(m[1]))
            return d, d
        except ValueError:
            pass
    m = re.search(r'(20\d\d)-(\d{1,2})\b', v)
    if m and 1 <= int(m[2]) <= 12:
        y, mo = int(m[1]), int(m[2])
        end = date(y + (mo == 12), mo % 12 + 1, 1)
        return date(y, mo, 1), date.fromordinal(end.toordinal() - 1)
    m = re.search(r'\b(20\d\d)\b', v)
    if m:
        return date(int(m[1]), 1, 1), date(int(m[1]), 12, 31)
    return None


def direction(text, profile):
    t = fold(text)
    terms = profile.get('direction_terms', {})
    hit = lambda kind: any(contains_term(t, fold(w)) or fold(w) in t for ws in terms.get(kind, {}).values() for w in ws)
    opening, closure = hit('opening'), hit('closure')
    return (
        'opening'
        if opening and not closure
        else 'closure'
        if closure and not opening
        else 'mixed'
        if opening
        else 'other'
    )


def _match_reference(claim, refs):
    if claim['url']:
        u = url_key(claim['url'])
        for r in refs:
            ru = url_key(r['link'])
            if u == ru or (u and ru and (u.startswith(ru) or ru.startswith(u))):
                return r, 'url'
    words = {w for w in fold(f'{claim["outlet"]} {claim["place"]}').split() if len(w) >= 4 and w != 'unknown'}
    best, score = None, 0.0
    for r in refs:
        txt = fold(f'{r["title"]} {r["snippet"]}')
        s = sum(contains_term(txt, w) for w in words) / len(words) if words else 0
        if s > score:
            best, score = r, s
    return (best, 'text') if best is not None and score >= 0.6 else (None, '')


def verify_claims(claims, refs, case, ctx, news=None):
    """Checked claims as dicts. ctx: profile, country, aliases, brand_map, place_idx, terms, start, end."""
    prof, start, end = ctx['profile'], ctx['start'], ctx['end']
    unit = case['unit']
    unit_names = {fold(unit), *[fold(p) for p in case.get('places', [])]}
    out = []
    for c in claims:
        row = {**c, 'reference_title': '', 'reference_link': '', 'matched_by': ''}
        ref, how = _match_reference(c, refs)
        row['ref_found'] = ref is not None
        if ref is not None:
            row.update(reference_title=ref['title'], reference_link=ref['link'], matched_by=how)
        # date
        span = claim_dates(c['date'])
        row['date_ok'] = None if span is None else (span[0] <= end and span[1] >= start)
        ref_text = fold(f'{ref["title"]} {ref["snippet"]}') if ref else ''
        ref_years = set(re.findall(r'\b20\d\d\b', ref_text))
        row['date_contradicted'] = bool(span and ref_years and str(span[0].year) not in ref_years)
        # numbers
        nums = re.findall(r'\d+', str(c['stores'] or ''))
        row['numbers_ok'] = None if not nums or not ref else all(re.search(rf'\b{n}\b', ref_text) for n in nums)
        # place
        claim_place = fold(c['place'])
        if ctx.get('place_idx') is not None and claim_place:
            units = {fold(u) for u in rollup(tag_places(claim_place, ctx['place_idx']))}
            row['place_ok'] = (fold(unit) in units) if units else any(n and n in claim_place for n in unit_names)
        else:
            row['place_ok'] = (
                any(n and (n in claim_place or claim_place in n) for n in unit_names) if claim_place else None
            )
        # same rules as news, on the reference text alone
        row['ref_passes'] = False
        if ref is not None:
            art = Article(
                'google_ai_mode',
                ref['title'],
                ref['link'],
                ref['source'] or None,
                datetime.combine(span[0], datetime.min.time(), tzinfo=timezone.utc) if span else None,
                ref['snippet'],
                'ai_mode',
                '',
                ctx.get('country_code', ''),
            )
            classify(
                art,
                ctx['country'],
                unit,
                ctx['terms'],
                start,
                end,
                country_aliases=ctx.get('aliases', ()),
                brand_map=ctx.get('brand_map'),
                target_otype=case['otype'],
                place_idx=ctx.get('place_idx'),
                target_units=[unit] if ctx.get('place_idx') is not None else None,
                profile=prof,
            )
            row['ref_codes'] = ', '.join(map(str, art.reason_codes))
            row['ref_passes'] = (
                art.geography_status != 'GEOGRAPHY_OTHER'
                and art.otype_status != 'OTYPE_MISMATCH'
                and bool(art.store_event)
                and (
                    art.country_status != 'COUNTRY_UNKNOWN'
                    or art.geography_status in ('GEOGRAPHY_EXACT', 'GEOGRAPHY_IN_SCOPE')
                )
            )
        # corroboration by the news pipeline
        row['corroborated_by'] = ''
        if news is not None and not news.empty and ref is not None:
            inc = (
                news[news.get('include_default', True).fillna(False).astype(bool)]
                if 'include_default' in news
                else news
            )
            for _, n in inc.iterrows():
                nt, rt = fold(n['title']), fold(ref['title'])
                shared = {w for w in nt.split() if len(w) >= 4} & {w for w in rt.split() if len(w) >= 4}
                if url_key(n['url']) == url_key(ref['link']) or (len(shared) >= 3 and token_set_ratio(nt, rt) >= 80):
                    row['corroborated_by'] = str(n.get('provider', 'news'))
                    row['story_id'] = n.get('story_id')
                    break
        row['direction'] = direction(f'{c["event"]} {c["line"]}', prof)
        # a number missing from a short snippet is 'not verified' (PARTIAL), not a contradiction
        bad = not row['ref_found'] or row['date_ok'] is False or row['date_contradicted'] or row['place_ok'] is False
        good = (
            row['ref_found']
            and row['ref_passes']
            and row['date_ok'] is True
            and row['place_ok'] is not False
            and row['numbers_ok'] is not False
        )
        row['status'] = 'UNSUPPORTED' if bad else 'SUPPORTED' if good else 'PARTIAL'
        out.append(row)
    return out
