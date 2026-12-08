import re

from src.core.vocabulary import fold, contains_term, brand_hits, brand_otypes, PackOTypes, retail_terms
from src.knowledge.geography import tag_places, rollup

_PLACE_RX = r'[^\W\d_]+(?: [^\W\d_]+)?'


def mask_institutions(folded_text, profile):
    """Blank out phrases where a place name is part of an institution ('bourse de casablanca',
    'raja casablanca', 'port of tanger') so they don't count as the place. Returns (text, hits)."""
    hits = []
    for pattern in (profile or {}).get('institution_patterns', []):
        rx = re.compile(r'(?<!\w)' + fold(pattern).replace('{p}', _PLACE_RX) + r'(?!\w)')
        for m in rx.finditer(folded_text):
            hits.append(m.group(0))
        folded_text = rx.sub(' ', folded_text)
    return folded_text, hits


def _has_any(text, terms):
    return any(contains_term(text, t) for t in terms if t)


def classify(
    article,
    country,
    geography,
    otype_terms,
    start_date,
    end_date,
    country_aliases=(),
    brand_map=None,
    target_otype=None,
    place_idx=None,
    target_units=None,
    profile=None,
):
    """Set period/country/geography/OTYPE statuses, reason codes and include_default.

    Geography (knowledge-base mode): every Masterframe place in the text is tagged and rolled up to
    its reporting unit; GEOGRAPHY_IN_SCOPE when one of the target units is reached.
    OTYPE: MATCH (format named) / CONTEXT (chain from this format's definition, or generic retail
    words) / MISMATCH. Institution phrases and corporate-finance stories are flagged.
    """
    article.otype_target = str(target_otype or '').strip()
    article.mbd_target = ', '.join(str(x) for x in (target_units or []))
    raw = f'{article.title} {article.snippet or ""}'
    text, institutions = mask_institutions(fold(raw), profile)
    details = [f'INSTITUTION:{h}' for h in institutions]

    if place_idx is not None:
        places = [p for p in tag_places(text, place_idx) if fold(p['place']) not in (brand_map or {})]
        units = rollup(places)
        targets = {fold(u) for u in (target_units or [])}
        article.places = ', '.join(dict.fromkeys(f'{p["place"]} ({p["level"]})' for p in places))
        article.mbd_rollup = ', '.join(units)
        geo_hit = bool(places)
        if targets & {fold(u) for u in units}:
            article.geography_status = 'GEOGRAPHY_IN_SCOPE'
        elif units:
            article.geography_status = 'GEOGRAPHY_OTHER'
            details += [f'OTHER_UNIT:{u}' for u in units]
        else:
            article.geography_status = 'GEOGRAPHY_UNKNOWN'
    else:
        geo_hit = bool(fold(geography)) and contains_term(text, geography)
        article.geography_status = 'GEOGRAPHY_EXACT' if geo_hit else 'GEOGRAPHY_UNKNOWN'

    if _has_any(text, [country, *country_aliases]):
        article.country_status = 'COUNTRY_MATCH'
    elif geo_hit:
        article.country_status = 'COUNTRY_VIA_GEOGRAPHY'
    else:
        article.country_status = 'COUNTRY_UNKNOWN'

    if _has_any(text, otype_terms):
        article.otype_status = 'OTYPE_MATCH'
    else:
        hits = brand_hits(text, brand_map or {})
        targets = {n.strip() for n in str(target_otype or '').split(' | ') if n.strip()}
        own = [b for b in hits if targets & set(brand_otypes(brand_map[b]))]
        other = [b for b in hits if b not in own and not isinstance(brand_map[b], PackOTypes)]
        if own:
            article.otype_status = 'OTYPE_CONTEXT'
            details += [f'BRAND:{b}' for b in own]
        elif other:
            article.otype_status = 'OTYPE_MISMATCH'
            details += [f'OTHER_FORMAT_BRAND:{b}->{"/".join(sorted(brand_otypes(brand_map[b])))}' for b in other]
        elif _has_any(text, retail_terms(profile)):
            article.otype_status = 'OTYPE_CONTEXT'
            details.append('RETAIL_TERM')
        else:
            article.otype_status = 'OTYPE_MISMATCH'

    events = [t for words in (profile or {}).get('event_terms', {}).values() for t in words]
    article.store_event = _has_any(text, events)
    if not article.store_event:
        details.append('NO_STORE_EVENT')
    if _has_any(text, (profile or {}).get('corporate_terms', [])):
        details.append('CORPORATE_FINANCE')

    if article.published_at is None:
        article.period_status = 'DATE_UNKNOWN'
    elif start_date <= article.published_at.date() <= end_date:
        article.period_status = 'INSIDE_PERIOD'
    else:
        article.period_status = 'OUTSIDE_PERIOD'
    article.reason_codes = [
        article.country_status,
        article.geography_status,
        article.otype_status,
        article.period_status,
        *details,
    ]
    article.include_default = (
        article.period_status == 'INSIDE_PERIOD'
        and article.otype_status in ('OTYPE_MATCH', 'OTYPE_CONTEXT')
        and article.country_status != 'COUNTRY_UNKNOWN'
        and article.geography_status != 'GEOGRAPHY_OTHER'
    )
    return article
