import re
from urllib.parse import urlsplit, urlunsplit
from rapidfuzz.fuzz import ratio


def title_key(s):
    s = re.sub(r'\s+-\s+[^-]+$', '', str(s or '').casefold())
    return ' '.join(re.sub(r'[^\w\s]', ' ', s).split())


def url_key(u):
    p = urlsplit(u or '')
    return urlunsplit((p.scheme.casefold(), p.netloc.casefold(), p.path.rstrip('/'), '', ''))


EVAL_FIELDS = (
    'score',
    'evidence_strength',
    'period_status',
    'country_status',
    'geography_status',
    'otype_status',
    'reason_codes',
    'include_default',
    'places',
    'mbd_rollup',
    'otype_target',
    'mbd_target',
    'query',
    'store_event',
)


def _keep_best(kept, new):
    """Same article found by several queries: keep the evaluation from the best-scoring query."""
    kept.discovered_by = sorted(set(kept.discovered_by + [new.provider]))
    if getattr(new, 'score', 0) > getattr(kept, 'score', 0):
        for f in EVAL_FIELDS:
            if hasattr(new, f):
                setattr(kept, f, getattr(new, f))


def deduplicate(items):
    kept = []
    urls = {}
    for a in items:
        u = url_key(a.url)
        if u and u in urls:
            _keep_best(urls[u], a)
            continue
        match = None
        for b in kept:
            same_source = (a.source or '').casefold() == (b.source or '').casefold()
            if same_source and ratio(title_key(a.title), title_key(b.title)) >= 92:
                match = b
                break
        if match:
            _keep_best(match, a)
        else:
            a.discovered_by = a.discovered_by or [a.provider]
            kept.append(a)
            if u:
                urls[u] = a
    return kept
