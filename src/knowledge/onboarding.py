"""Country onboarding: which Google News editions actually return retail news, and saving choices.

The probe uses the free RSS provider (cached), so it costs no SerpApi credit. For each
candidate language and edition country it runs a few short queries built from the profile
(country name in that script + a retail word in that language) and counts results and how
many mention the country. The best editions can be saved as the market's news languages (data/profiles/<ISO2>.json).
"""

from pathlib import Path

import pandas as pd

from src.core.vocabulary import fold, contains_term
from src.knowledge.geography import in_script

CONFIG_DIR = Path(__file__).resolve().parents[2] / 'config' / 'countries'
PROBE_FORMATS = ('supermarket', 'grocery', 'pharmacy')


def probe_queries(profile, language, per_language=2):
    """Short queries in one language: '<country name> <retail word>'."""
    names = [a for a in profile.get('country_aliases', []) if in_script(a, language)] or profile.get(
        'country_aliases', []
    )[:1]
    words = []
    for key in PROBE_FORMATS:
        words += profile.get('format_terms', {}).get(key, {}).get(language, [])[:1]
    words += (
        profile.get('retail_terms', {}).get(language, [])[:1] if isinstance(profile.get('retail_terms'), dict) else []
    )
    words = list(dict.fromkeys(w for w in words if w))[:per_language] or ['retail']
    return [f'{names[0]} {w}' for w in words] if names else []


def candidate_editions(profile):
    langs = list(dict.fromkeys([*profile.get('news_editions', []), 'en']))
    countries = list(
        dict.fromkeys([profile.get('news_country') or profile.get('iso2'), *profile.get('news_fallback_countries', [])])
    )
    return [(lang, c) for lang in langs for c in countries if c]


def coverage_probe(profile, provider, editions=None, per_language=2, progress=None):
    """DataFrame: language, edition, query, results, mention_country, sample, error."""
    aliases = [fold(a) for a in profile.get('country_aliases', [])]
    rows = []
    editions = editions or candidate_editions(profile)
    jobs = [(lang, c, q) for lang, c in editions for q in probe_queries(profile, lang, per_language)]
    for i, (lang, country, query) in enumerate(jobs):
        try:
            arts = provider.search(query, country, lang, f'{lang}-{country}')
            err = ''
        except Exception as e:  # network/proxy errors are shown, not raised
            arts, err = [], str(e)[:120]
        mention = sum(any(contains_term(fold(f'{a.title} {a.snippet or ""}'), x) for x in aliases) for a in arts)
        rows.append(
            {
                'language': lang,
                'edition': country,
                'query': query,
                'results': len(arts),
                'mention_country': mention,
                'sample': arts[0].title if arts else '',
                'error': err,
            }
        )
        if progress:
            progress((i + 1) / max(len(jobs), 1))
    return pd.DataFrame(rows)


def recommend(probe, min_results=5):
    """(languages, edition country) ranked by country mentions; languages below min_results are dropped."""
    if probe is None or probe.empty:
        return [], None
    g = probe.groupby(['language', 'edition'])[['results', 'mention_country']].sum().reset_index()
    g = g[g.results >= min_results].sort_values(['mention_country', 'results'], ascending=False)
    if g.empty:
        return [], None
    edition = g.groupby('edition').mention_country.sum().idxmax()
    langs = g[g.edition == edition].language.tolist()
    return langs, edition


def save_curated(iso2, updates):
    """Kept for older callers: saves to data/profiles/<ISO2>.json (see country_profile.save_market)."""
    from src.knowledge.country_profile import save_market

    return save_market(iso2, updates)
