from datetime import date, datetime, timezone
from src.core.models import Article
from src.evidence.classify import classify
from src.evidence.ranking import rank_article
from src.evidence.summary import (
    articles_to_frame,
    retrieval_stats,
    reason_counts,
    prepare_display,
    no_results_message,
    PREFERRED_COLUMNS,
)

P = (date(2025, 1, 1), date(2025, 12, 31))


def mk(title, when, url):
    a = Article('google_rss', title, url, 'Le Matin', when, None, 'q', 'fr', 'MA')
    classify(a, 'Morocco', 'Casablanca', ['hypermarket'], *P, country_aliases=('Maroc',))
    rank_article(a, 'Morocco Casablanca hypermarket', 'Casablanca', ['hypermarket'], *P)
    return a


def sample():
    return articles_to_frame(
        [
            mk('Maroc: ouverture hypermarket Casablanca', datetime(2025, 5, 2, tzinfo=timezone.utc), 'u1'),
            mk('Maroc hypermarket Casablanca expansion', datetime(2023, 5, 2, tzinfo=timezone.utc), 'u2'),
            mk('Maroc hypermarket Casablanca', None, 'u3'),
        ]
    )


def test_publication_date_and_stats():
    df = sample()
    assert list(df.publication_date) == ['2025-05-02', '2023-05-02', '']
    s = retrieval_stats(df, 5)
    assert (s['raw_retrieved'], s['inside_period'], s['outside_period'], s['date_unknown'], s['include_default']) == (
        5,
        1,
        1,
        1,
        1,
    )


def test_empty_stats():
    s = retrieval_stats(articles_to_frame([]), 0)
    assert s['after_deduplication'] == 0 and 'No articles' in no_results_message(s, ['STRONG'], False)


def test_display_gate_and_order():
    df = sample()
    gated = prepare_display(df, ['STRONG', 'MODERATE', 'REVIEW', 'EXCLUDE'], False)
    assert len(gated) == 1 and list(gated.columns[:3]) == PREFERRED_COLUMNS[:3]
    assert isinstance(gated.reason_codes[0], str)
    assert len(prepare_display(df, ['STRONG', 'MODERATE', 'REVIEW', 'EXCLUDE'], True)) == 3


def test_reason_counts():
    rc = reason_counts(sample())
    assert set(rc.dimension) == {'Period', 'Country', 'Geography', 'OTYPE'}
    assert rc[rc.dimension == 'Period'].articles.sum() == 3


def test_no_visible_message_mentions_outside_period():
    s = retrieval_stats(sample(), 3)
    assert '1 outside period' in no_results_message(s, ['STRONG'], False)
