"""Majority evidence direction per cell (unit x outlet type x period), computed in code.

    Net = sum(w * d) / sum(w * |d|),  w = strength weight x source-tier weight

Only verified stories (status COUNTED) vote, one vote per story, at most PUBLISHER_CAP votes per publisher.
The NIQ universe direction is used only in compare(), after the evidence direction is fixed.
Weights and thresholds are starting values to tune on the gold set.
"""

STRENGTH = {'STRONG': 1.0, 'MODERATE': 0.6, 'REVIEW': 0.0, 'EXCLUDE': 0.0}
TIER = {'licensed': 1.0, 'allowlisted': 0.8, 'open_web': 0.5, 'ai_mode': 0.5}
LICENSED_PROVIDERS = {'lexisnexis', 'factiva'}
NET_THRESHOLD = 0.3
MIN_STORIES = 3
MIN_PUBLISHERS = 2
PUBLISHER_CAP = 3


def source_tier(provider, publisher, allowlist=()):
    p = str(provider or '').lower()
    if any(x in p for x in LICENSED_PROVIDERS):
        return 'licensed'
    if p == 'google_ai_mode':
        return 'ai_mode'
    allow = {str(a).strip().casefold() for a in allowlist}
    return 'allowlisted' if str(publisher or '').strip().casefold() in allow else 'open_web'


def verdict(stories):
    """stories: dicts with direction (+1/-1/0), strength, tier, publisher, status. Returns a summary dict."""
    per_pub, votes = {}, []
    for s in stories:
        if s.get('status') != 'COUNTED' or not s.get('direction'):
            continue
        pub = str(s.get('publisher') or '?').casefold()
        if per_pub.get(pub, 0) >= PUBLISHER_CAP:
            continue
        per_pub[pub] = per_pub.get(pub, 0) + 1
        w = STRENGTH.get(s.get('strength'), 0.0) * TIER.get(s.get('tier'), 0.5)
        if w > 0:
            votes.append((s['direction'], w, pub))
    den = sum(w for _, w, _ in votes)
    net = round(sum(d * w for d, w, _ in votes) / den, 3) if den else 0.0
    ups = [v for v in votes if v[0] > 0]
    downs = [v for v in votes if v[0] < 0]
    pubs = lambda vs: len({p for _, _, p in vs})
    if net >= NET_THRESHOLD and len(ups) >= MIN_STORIES and pubs(ups) >= MIN_PUBLISHERS:
        direction = 'INCREASE'
    elif net <= -NET_THRESHOLD and len(downs) >= MIN_STORIES and pubs(downs) >= MIN_PUBLISHERS:
        direction = 'DECREASE'
    else:
        direction = 'INCONCLUSIVE'
    return {
        'direction': direction,
        'net': net,
        'opening_stories': len(ups),
        'closure_stories': len(downs),
        'publishers': pubs(votes),
        'votes': len(votes),
    }


def compare(evidence_direction, nue_direction):
    """SUPPORTS / CONTRADICTS / INCONCLUSIVE against the NIQ change ('up', 'down', 'none')."""
    nue = str(nue_direction or '').strip().lower()
    if evidence_direction == 'INCONCLUSIVE' or nue not in ('up', 'down', 'none'):
        return 'INCONCLUSIVE'
    if nue == 'none':
        return 'CONTRADICTS'  # clear evidence of change where NIQ shows none
    want = 'INCREASE' if nue == 'up' else 'DECREASE'
    return 'SUPPORTS' if evidence_direction == want else 'CONTRADICTS'


def recommendation(comparison):
    return {'SUPPORTS': 'Proceed', 'CONTRADICTS': 'Investigate PSU/SSU outliers'}.get(comparison, 'Investigate')
