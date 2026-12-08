from src.core.vocabulary import fold, contains_term
from src.knowledge.query_builder import query_groups


def rank_article(article, query, geography, otype_terms, start_date, end_date):
    """Score 0-1 and band. Caps keep weak evidence out of the top bands:
    wrong unit or wrong format <= 0.30; unknown country <= 0.45; format only by chain/retail words or
    corporate-finance story without a store event <= 0.54 (REVIEW); no store-change event <= 0.74 (never STRONG)."""
    text = fold(f'{article.title} {article.snippet or ""}')
    groups = query_groups(query)
    relevance = (sum(1 for g in groups if any(contains_term(text, a) for a in g)) / len(groups)) if groups else 0.0
    geo = 1.0 if article.geography_status in ('GEOGRAPHY_EXACT', 'GEOGRAPHY_IN_SCOPE') else 0.2
    brand = any(str(r).startswith('BRAND:') for r in article.reason_codes)
    ot = {'OTYPE_MATCH': 1.0, 'OTYPE_CONTEXT': 0.6 if brand else 0.4}.get(article.otype_status, 0.0)
    event = 1.0 if getattr(article, 'store_event', False) else 0.25
    temporal = {'INSIDE_PERIOD': 1.0, 'DATE_UNKNOWN': 0.15, 'OUTSIDE_PERIOD': 0.0}[article.period_status]
    source = 0.6 if article.source else 0.3
    score = 0.25 * relevance + 0.25 * geo + 0.20 * ot + 0.10 * event + 0.10 * temporal + 0.10 * source
    codes = set(article.reason_codes)
    if article.country_status == 'COUNTRY_UNKNOWN':
        score = min(score, 0.45)
    if article.otype_status == 'OTYPE_MISMATCH' or article.geography_status == 'GEOGRAPHY_OTHER':
        score = min(score, 0.30)
    if article.otype_status == 'OTYPE_CONTEXT' or ('CORPORATE_FINANCE' in codes and 'NO_STORE_EVENT' in codes):
        score = min(score, 0.54)
    if 'NO_STORE_EVENT' in codes:
        score = min(score, 0.74)
    article.score = round(min(1.0, score), 4)
    article.evidence_strength = (
        'STRONG' if score >= 0.75 else 'MODERATE' if score >= 0.55 else 'REVIEW' if score >= 0.35 else 'EXCLUDE'
    )
    return article
