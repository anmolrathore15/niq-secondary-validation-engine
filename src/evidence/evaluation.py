"""Per-source contribution and feasibility metrics.

Inputs are the evidence frame (articles_to_frame + assign_stories) and checked AI claims
(src/evidence/ai_claims.verify_claims). Everything here is plain pandas so it can be tested
and reused by the app and tools/feasibility_test.py.
"""

import pandas as pd

from src.evidence.ai_claims import direction

GOOD = ('STRONG', 'MODERATE')
PROVIDER_LABELS = {
    'google_rss': 'Google News RSS (free)',
    'serpapi_google_news': 'SerpApi Google News',
    'google_ai_mode': 'SerpApi Google AI Mode',
    'tavily': 'Tavily (news)',
}


def _set(v):
    if isinstance(v, (list, tuple, set)):
        return {str(x) for x in v if str(x)}
    return {x.strip() for x in str(v or '').strip('[]').replace("'", '').split(',') if x.strip()}


def good_evidence(df):
    if df is None or df.empty:
        return pd.DataFrame(columns=getattr(df, 'columns', []))
    keep = df.evidence_strength.isin(GOOD)
    if 'include_default' in df:
        keep &= df.include_default.fillna(False).astype(bool)
    return df[keep]


def provider_contribution(articles, claims=None):
    """One row per source: what it found, and the STRONG/MODERATE stories only it found."""
    rows = []
    arts = articles if articles is not None else pd.DataFrame()
    good = good_evidence(arts)
    if not arts.empty:
        found_by = arts.get('discovered_by', arts.get('provider')).map(_set)
        sid = good['story_id'] if 'story_id' in good else pd.Series(range(len(good)), index=good.index)
        story_sources = {}
        for i, s in sid.items():
            story_sources.setdefault(s, set()).update(found_by.loc[i])
        providers = sorted(set().union(*found_by)) if len(found_by) else []
        n_stories = max(1, len(story_sources))
        for p in providers:
            mine = [s for s, ps in story_sources.items() if p in ps]
            only = [s for s, ps in story_sources.items() if ps == {p}]
            rows.append(
                {
                    'source': PROVIDER_LABELS.get(p, p),
                    'retained_articles': int(found_by.map(lambda x: p in x).sum()),
                    'strong_moderate_stories': len(mine),
                    'stories_only_this_source': len(only),
                    'share_of_stories': round(len(mine) / n_stories, 3),
                }
            )
    c = pd.DataFrame(claims) if claims is not None else pd.DataFrame()
    if not c.empty:
        sup = c[c.status == 'SUPPORTED']
        only = sup[sup.get('corroborated_by', pd.Series('', index=sup.index)).fillna('').astype(str) == '']
        rows.append(
            {
                'source': PROVIDER_LABELS['google_ai_mode'],
                'retained_articles': len(c),
                'strong_moderate_stories': len(sup),
                'stories_only_this_source': len(only),
                'share_of_stories': None,
            }
        )
    return pd.DataFrame(
        rows,
        columns=[
            'source',
            'retained_articles',
            'strong_moderate_stories',
            'stories_only_this_source',
            'share_of_stories',
        ],
    )


def _agrees(expected, opens, closes, any_evidence):
    e = str(expected or '').strip().lower()
    if e in ('none', 'no change', 'control', '0', ''):
        return not any_evidence if e else None
    if not (opens or closes):
        return None  # evidence without a direction: cannot judge
    if e in ('up', 'increase', '+'):
        return opens > closes
    if e in ('down', 'decrease', '-'):
        return closes > opens
    return None


def case_metrics(case, articles, claims, abstained, profile):
    good = good_evidence(articles)
    stories = good.drop_duplicates('story_id') if 'story_id' in good and not good.empty else good
    c = pd.DataFrame(claims)
    sup = c[c.status == 'SUPPORTED'] if not c.empty else c
    dirs = [direction(f'{r["title"]} {r.get("snippet") or ""}', profile) for _, r in stories.iterrows()]
    dirs += list(sup.direction) if not sup.empty else []
    opens, closes = dirs.count('opening'), dirs.count('closure')
    any_ev = bool(len(stories) or len(sup))
    n = lambda s: int((c.status == s).sum()) if not c.empty else 0
    return {
        'case_id': case.get('case_id'),
        'country': case.get('country'),
        'unit': case.get('unit'),
        'otype': case.get('otype'),
        'expected_direction': case.get('expected_direction', ''),
        'news_strong_moderate_stories': len(stories),
        'ai_claims': len(c),
        'ai_supported': n('SUPPORTED'),
        'ai_partial': n('PARTIAL'),
        'ai_unsupported': n('UNSUPPORTED'),
        'ai_abstained': bool(abstained),
        'ai_supported_not_in_news': int((sup.get('corroborated_by', pd.Series(dtype=str)).fillna('') == '').sum())
        if not sup.empty
        else 0,
        'openings': opens,
        'closures': closes,
        'has_evidence': any_ev,
        'direction_agrees': _agrees(case.get('expected_direction'), opens, closes, any_ev),
    }


def summary(cases, credits_used, claims=None):
    cs = pd.DataFrame(cases)
    if cs.empty:
        return {}
    control = cs.expected_direction.astype(str).str.lower().isin(['none', 'no change', 'control', '0'])
    test = cs[~control]
    c = pd.DataFrame(claims) if claims is not None else pd.DataFrame()
    n_claims = len(c)
    sup = int((c.status == 'SUPPORTED').sum()) if n_claims else 0
    uns = int((c.status == 'UNSUPPORTED').sum()) if n_claims else 0
    judged = test.direction_agrees.dropna() if 'direction_agrees' in test else pd.Series(dtype=bool)
    useful = sup + int(cs.news_strong_moderate_stories.sum())
    return {
        'cases': len(cs),
        'control_cases': int(control.sum()),
        'case_hit_rate': round(float(test.has_evidence.mean()), 3) if len(test) else None,
        'control_false_evidence_rate': round(float(cs[control].has_evidence.mean()), 3) if control.any() else None,
        'direction_agreement': round(float(judged.astype(bool).mean()), 3) if len(judged) else None,
        'direction_judged_cases': int(len(judged)),
        'ai_claims': n_claims,
        'ai_supported_rate': round(sup / n_claims, 3) if n_claims else None,
        'ai_unsupported_rate': round(uns / n_claims, 3) if n_claims else None,
        'ai_abstention_rate': round(float(cs.ai_abstained.mean()), 3),
        'ai_supported_not_in_news': int(cs.ai_supported_not_in_news.sum()),
        'credits_used': int(credits_used),
        'credits_per_useful_evidence': round(credits_used / useful, 2) if useful else None,
    }


def score_labels(labels):
    """Manual labels (column 'label': 1 relevant/true, 0 not) -> precision@5 and claim accuracy."""
    lab = labels.dropna(subset=['label'])
    lab = lab[lab.label.astype(str).str.strip() != '']
    lab = lab.assign(label=lab.label.astype(float))
    out = {}
    arts = lab[lab.kind == 'article']
    if not arts.empty:
        out['precision_at_5'] = round(float(arts.groupby('case_id').label.mean().mean()), 3)
    cl = lab[lab.kind == 'claim']
    if not cl.empty:
        out['claims_labelled'] = len(cl)
        sup = cl[cl.status == 'SUPPORTED']
        out['supported_claims_confirmed'] = round(float(sup.label.mean()), 3) if len(sup) else None
        out['made_up_claim_rate'] = round(float(1 - cl.label.mean()), 3)
        out['made_up_rate_after_checks'] = round(float(1 - sup.label.mean()), 3) if len(sup) else None
    return out
