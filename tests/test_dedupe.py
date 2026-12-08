from src.core.models import Article
from src.core.dedupe import deduplicate


def test_merge():
    a = Article('rss', 'Store opens - P', 'u1', 'P', None, None, 'q', 'en', 'MA')
    b = Article('serp', 'Store opens', 'u2', 'P', None, None, 'q', 'en', 'MA')
    assert len(deduplicate([a, b])) == 1


def test_keep_best_evaluation():
    a = Article('rss', 'Marjane à Agadir', 'u1', 'P', None, None, 'q1', 'fr', 'MA')
    a.score = 0.3
    a.mbd_target = 'North'
    b = Article('rss', 'Marjane à Agadir', 'u1', 'P', None, None, 'q2', 'fr', 'MA')
    b.score = 0.9
    b.mbd_target = 'South'
    k = deduplicate([a, b])
    assert len(k) == 1 and k[0].score == 0.9 and k[0].mbd_target == 'South'
