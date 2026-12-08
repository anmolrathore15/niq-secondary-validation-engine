"""Results-pipeline helpers for the News Evidence tab.

Kept outside app.py so the counting, filtering and column ordering
can be unit-tested without Streamlit.
"""

from dataclasses import asdict

import pandas as pd

STRENGTHS = ['STRONG', 'MODERATE', 'REVIEW', 'EXCLUDE']
DEFAULT_STRENGTHS = ['STRONG', 'MODERATE', 'REVIEW']

SCORE_BAND_CAPTION = (
    'Score bands: STRONG >= 0.75 | MODERATE >= 0.55 | REVIEW >= 0.35 | '
    'EXCLUDE < 0.35. A MODERATE or STRONG score is not automatically direct '
    'validation evidence: OUTSIDE_PERIOD, DATE_UNKNOWN, OTYPE_MISMATCH, or '
    'unknown country and geography set include_default = False.'
)

PREFERRED_COLUMNS = [
    'publication_date',
    'evidence_strength',
    'score',
    'include_default',
    'period_status',
    'country_status',
    'geography_status',
    'otype_status',
    'mbd_rollup',
    'otype_target',
    'story_id',
    'story_size',
    'story_sources',
    'places',
    'title',
    'source',
    'url',
    'reason_codes',
    'provider',
    'discovered_by',
    'query',
    'snippet',
    'language',
    'country',
    'published_at',
]

REASON_DIMENSIONS = {
    'Unit roll-up': 'mbd_rollup',
    'Period': 'period_status',
    'Country': 'country_status',
    'Geography': 'geography_status',
    'OTYPE': 'otype_status',
}

_STAT_KEYS = [
    'raw_retrieved',
    'after_deduplication',
    'inside_period',
    'outside_period',
    'date_unknown',
    'strong',
    'moderate',
    'review',
    'exclude',
    'include_default',
]


def _iso_date(value):
    try:
        if value is None or pd.isna(value):  # None, NaN and NaT
            return ''
    except (TypeError, ValueError):
        pass
    try:
        return value.date().isoformat()
    except AttributeError:
        return str(value)[:10]


def _join(value):
    if isinstance(value, (list, tuple, set)):
        return ', '.join(map(str, value))
    return '' if value is None else str(value)


def articles_to_frame(articles):
    """Convert Article objects into the evidence DataFrame used by the UI."""
    df = pd.DataFrame([asdict(a) for a in articles])
    if df.empty:
        return pd.DataFrame(columns=PREFERRED_COLUMNS)
    df['publication_date'] = df['published_at'].map(_iso_date)
    return df


def retrieval_stats(df, raw_count):
    stats = dict.fromkeys(_STAT_KEYS, 0)
    stats['raw_retrieved'] = int(raw_count)
    if df is None or df.empty:
        return stats
    period = df['period_status'].value_counts().to_dict()
    strength = df['evidence_strength'].value_counts().to_dict()
    stats.update(
        {
            'after_deduplication': len(df),
            'inside_period': int(period.get('INSIDE_PERIOD', 0)),
            'outside_period': int(period.get('OUTSIDE_PERIOD', 0)),
            'date_unknown': int(period.get('DATE_UNKNOWN', 0)),
            'strong': int(strength.get('STRONG', 0)),
            'moderate': int(strength.get('MODERATE', 0)),
            'review': int(strength.get('REVIEW', 0)),
            'exclude': int(strength.get('EXCLUDE', 0)),
            'include_default': int(df['include_default'].fillna(False).astype(bool).sum()),
        }
    )
    return stats


def reason_counts(df):
    """Long table of status counts per dimension (Period/Country/Geography/OTYPE)."""
    rows = []
    if df is not None and not df.empty:
        for label, column in REASON_DIMENSIONS.items():
            if column not in df.columns:
                continue
            values = df[column][df[column].astype(str).str.strip() != '']
            for status, count in values.value_counts().items():
                rows.append({'dimension': label, 'status': status, 'articles': int(count)})
    return pd.DataFrame(rows, columns=['dimension', 'status', 'articles'])


def prepare_display(df, strengths, show_context):
    """Apply the display gates, sort by score and order the columns."""
    if df is None or df.empty:
        return pd.DataFrame(columns=PREFERRED_COLUMNS)
    out = df[df['evidence_strength'].isin(strengths)]
    if not show_context:
        out = out[out['include_default'].fillna(False).astype(bool)]
    out = out.sort_values(['score', 'publication_date'], ascending=[False, False]).copy()
    for column in ('reason_codes', 'discovered_by'):
        if column in out.columns:
            out[column] = out[column].map(_join)
    ordered = [c for c in PREFERRED_COLUMNS if c in out.columns]
    extra = [c for c in out.columns if c not in ordered]
    return out[ordered + extra].reset_index(drop=True)


def no_results_message(stats, strengths, show_context):
    """Explain why the visible table is empty instead of showing a blank grid."""
    if not stats or stats.get('raw_retrieved', 0) == 0:
        return (
            'No articles were returned by the provider. Check the query text, locale and connectivity before rerunning.'
        )
    hidden = []
    if not show_context:
        hidden.append(
            f'{stats.get("outside_period", 0)} outside period, '
            f'{stats.get("date_unknown", 0)} with unknown date, and others failing '
            'the country/geography/OTYPE gates are hidden by include_default'
        )
    missing = [s for s in STRENGTHS if s not in strengths]
    if missing:
        hidden.append('strength filter excludes ' + ', '.join(missing))
    detail = '; '.join(hidden) if hidden else 'all retained records were filtered'
    return (
        f'{stats.get("after_deduplication", 0)} articles were retained after '
        f'deduplication, but none are visible ({detail}). Do not rerun the '
        'provider: tick "Include outside-period and unknown-date context" and '
        'add EXCLUDE to inspect the retained records and the reason counts above.'
    )
