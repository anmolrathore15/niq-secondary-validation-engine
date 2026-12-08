"""Group articles that report the same story across outlets, so evidence counts events, not copies."""

import re
from datetime import date

import pandas as pd

from rapidfuzz.fuzz import token_set_ratio

from src.core.vocabulary import fold

STOP = set(
    """le la les de des du un une et en au aux pour sur par avec dans son ses sa est sont a l d
the of and to in for on with at by from is are its new nouveau nouvelle nouvel maroc morocco""".split()
)


def _key(title):
    t = re.sub(r'\s+-\s+[^-]+$', '', str(title or ''))  # drop " - Source"
    return fold(t)


def _sig(key):
    return {w for w in key.split() if len(w) >= 4 and w not in STOP}


def assign_stories(df, days=7):
    if df is None or df.empty:
        return df
    out = df.copy()
    keys = out['title'].map(_key)
    sigs = keys.map(_sig)
    place_sets = (out['places'] if 'places' in out else out['title'].map(lambda _: '')).map(
        lambda v: {x.split(' (')[0] for x in str(v or '').split(', ') if x}
    )
    # NaT (an article with no date, e.g. from Tavily) has a .date() too, so test for missing values first
    dates = out['published_at'].map(lambda d: None if d is None or pd.isna(d) else d.date())
    order = sorted(range(len(out)), key=lambda i: (dates.iloc[i] is None, dates.iloc[i] or date.min))
    story = [None] * len(out)
    reps = []  # (story_id, key, sig, date, places)
    for i in order:
        k, s, d, pl = keys.iloc[i], sigs.iloc[i], dates.iloc[i], place_sets.iloc[i]
        match = None
        for sid, rk, rs, rd, rp in reps:
            if d and rd and abs((d - rd).days) > days:
                continue
            if pl and rp and not (pl & rp):
                continue  # same chain, different towns -> different events
            shared = len(s & rs)
            jacc = shared / max(1, len(s | rs))
            if token_set_ratio(k, rk) >= 75 or shared >= 3 or jacc >= 0.35:
                match = sid
                break
        if match is None:
            match = len(reps) + 1
            reps.append((match, k, s, d, pl))
        story[i] = match
    out['story_id'] = story
    sizes = out.groupby('story_id')['title'].transform('size')
    out['story_size'] = sizes
    out['story_sources'] = out.groupby('story_id')['source'].transform(lambda s: ', '.join(dict.fromkeys(map(str, s))))
    return out
