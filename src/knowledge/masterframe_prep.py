"""Country-agnostic Masterframe preprocessing.

Given any Masterframe, detect column roles and the geography levels to use
for the knowledge base. Nothing here is specific to one country: names of
client columns, local aliases etc. come from the country profile.

Roles detected:
  scope        a low-cardinality text column holding an "in scope" value
  weight       numeric store/universe count used to rank places
  population   numeric population column (for later per-capita checks)
  urbanity     urban/rural flag
  id           near-unique columns (PSU, block codes)
  client       client-specific groupings (never searched, never shown as geography)
  unit         reporting unit to roll evidence up to (e.g. Std MBD)
  levels       geography name columns ordered coarse -> fine, nested within the unit
  ignored      notes / checks / comments (profile `ignore_column_patterns`), never used as geography

Saved market choices (data/profiles/<ISO2>.json, written by the app), all optional:
  unit_column    preferred reporting-unit column(s), first one present wins (e.g. ["STD_MBD"])
  weight_column  column used to rank places (e.g. "Population"); "" disables the weight
"""

import re

import pandas as pd

from src.core.vocabulary import fold

UNIT_HINTS = ('mbd', 'reporting', 'universe unit', 'stratum', 'strata', 'cell', 'region std', 'std ')
WEIGHT_HINTS = ('store count', 'store_count', 'storecount', 'universe', 'outlet count', 'dsc', 'stores', 'count')
POP_HINTS = ('population', 'pop ', 'pop_', 'inhabitants', 'households')
URBAN_VALUES = {'urban', 'rural', 'u', 'r', 'urbain', 'urbaine', 'semi urban', 'semi-urban', 'metro', 'non metro'}


def normalise_columns(df):
    out = df.copy()
    out.columns = [re.sub(r'\s+', ' ', str(c).replace('\n', ' ')).strip() for c in out.columns]
    return out


CODE_RE = re.compile(r'^[A-Za-z]{0,4}[\d_./-]+[A-Za-z0-9_./-]*$')


def _looks_like_codes(series, share=0.5):
    sample = series.dropna().astype(str).str.strip().head(200)
    return len(sample) > 0 and sample.map(lambda v: bool(CODE_RE.match(v))).mean() >= share


def _matches(col, patterns):
    """Column name matches a pattern at a word start ('cci' hits 'CCIMBDNM(CCI)', 'SAB_Region').
    A pattern ending in a space must be a whole word ('bat ' hits 'BAT custom', not 'Batna')."""
    name = fold(col)
    tokens = [t for t in re.split(r'[^0-9a-z\u0600-\u06ff]+', name) if t]
    for p in patterns:
        raw = str(p)
        pf = fold(raw).strip()
        if not pf:
            continue
        if pf == name:
            return True
        if raw.endswith(' '):  # whole word only
            if pf in tokens or f' {pf} ' in f' {name} ':
                return True
            continue
        if f' {pf}' in f' {name} ':
            return True
        if ' ' in pf:
            continue
        if any(t.startswith(pf) for t in tokens):
            return True
    return False


_TAG = re.compile(r'\(\s*([A-Z][A-Z0-9&]{1,11})\s*\)\s*$')
_NOT_TAGS = {'M2', 'KM', 'KM2', 'SQM', 'PCT', 'USD', 'EUR', 'ID', 'CODE', 'NO', 'NB', 'YES', 'Y', 'N'}


def _named(col, profile, key):
    return fold(col) in {fold(c) for c in profile.get(key, [])}


def _is_client(col, profile):
    """Client / confidential columns: chosen in the app, a known client tag, or a name ending in a tag such as
    'CCIMBDNM(CCI)'. The app lets the user add or remove columns either way."""
    if _named(col, profile, 'not_client_columns') or _named(col, profile, 'name_source_columns'):
        return False
    if _named(col, profile, 'client_columns'):
        return True
    m = _TAG.search(str(col))
    if m and m.group(1) not in _NOT_TAGS:
        return True
    return _matches(col, profile.get('client_column_patterns', []))


def _is_ignored(col, profile):
    if _named(col, profile, 'not_ignore_columns') or _named(col, profile, 'name_source_columns'):
        return False
    if _named(col, profile, 'ignore_columns'):
        return True
    return _matches(col, profile.get('ignore_column_patterns', []))


def _nesting(df, child, parent):
    sub = df[[child, parent]].dropna()
    if sub.empty:
        return 0.0
    g = sub.groupby(child)[parent].nunique()
    return float((g == 1).mean())


def detect_roles(df, profile):
    df = normalise_columns(df)
    n = len(df)
    roles = {
        'scope': None,
        'scope_value': None,
        'weight': None,
        'population': None,
        'urbanity': None,
        'id': [],
        'client': [],
        'ignored': [],
        'text': [],
        'unit_hint': None,
    }
    cols = {fold(c): c for c in df.columns}
    wanted = profile.get('unit_column') or []
    for u in [wanted] if isinstance(wanted, str) else wanted:
        if fold(u) in cols:
            roles['unit_hint'] = cols[fold(u)]
            break
    weight_override = profile.get('weight_column')
    for col in df.columns:
        s = df[col]
        name = fold(col)
        distinct = s.nunique(dropna=True)
        if col == roles['unit_hint']:
            roles['text'].append(col)
            continue
        if _is_client(col, profile):
            roles['client'].append(col)
            continue
        if _is_ignored(col, profile):
            roles['ignored'].append(col)
            continue
        if weight_override is not None and fold(weight_override) == name and weight_override:
            roles['weight'] = col
            continue
        if pd.api.types.is_numeric_dtype(s):
            if distinct <= 3 and any(h in name for h in ('urb', 'areatype', 'area type')) and roles['urbanity'] is None:
                roles['urbanity'] = col
            elif (
                roles['weight'] is None
                and weight_override is None
                and any(h in name for h in WEIGHT_HINTS)
                and not any(h in name for h in POP_HINTS)
            ):
                roles['weight'] = col
            elif roles['population'] is None and any(h in name for h in POP_HINTS):
                roles['population'] = col
            elif any(h in f' {name} ' for h in (' id', 'code', 'psu', ' key', 'number')) or (
                n >= 50 and distinct >= 0.95 * n
            ):
                roles['id'].append(col)
            continue
        values = {fold(v) for v in s.dropna().astype(str).unique()[:50]}
        if 'scope_column' in profile and fold(col) != fold(profile.get('scope_column') or ''):
            pass  # the profile names the scope column (or disables scope filtering with "")
        elif roles['scope'] is None and (
            (distinct <= 12 and any('scope' in v for v in values))
            or ('scope' in name and distinct <= 3 and values & {'yes', 'y', 'in', 'in scope'})
        ):
            roles['scope'] = col
            roles['scope_value'] = next(
                (v for v in s.dropna().astype(str).unique() if fold(v) in ('in scope', 'inscope', 'yes', 'y', 'in')),
                None,
            )
            continue
        if (distinct <= 5 and values and values <= URBAN_VALUES | {''}) or (
            distinct <= 3 and any(h in name for h in ('urb', 'areatype', 'area type'))
        ):
            roles['urbanity'] = col
            continue
        if (distinct >= 0.95 * n and _looks_like_codes(s)) or _looks_like_codes(s, share=0.9):
            roles['id'].append(col)
            continue
        if distinct >= 2:
            roles['text'].append(col)
    return roles


def guess_unit(df, text, card=None):
    """Reporting-unit guess for any Masterframe: a column with a unit-like name (MBD, STD, reporting, stratum)
    first; otherwise the name column most other geography columns nest under (then the coarsest), skipping
    constants, two-way splits and short code columns ('TS'/'NT', 'WC'). The app shows the guess
    for confirmation."""
    card = card or {c: df[c].nunique() for c in text}
    avg_len = {c: float(df[c].dropna().astype(str).str.len().mean() or 0) for c in text}
    hinted = [c for c in text if any(h in f' {fold(c)} ' for h in UNIT_HINTS)]
    named = [c for c in text if avg_len[c] > 3 and not (card[c] <= 2 and avg_len[c] <= 4)]
    many = [c for c in named if card[c] > 2]  # a two-way split (Township / Non Township) is rarely the unit
    pool = hinted or many or [c for c in named if card[c] > 1] or named or list(text)

    def nests(u):
        return sum(1 for c in text if c != u and card[c] > card[u] and _nesting(df, c, u) >= 0.9)

    if len(pool) == 1:
        return pool[0]
    # the grouping most other geography columns nest under, then the coarsest, then name-like values
    return max(pool, key=lambda u: (nests(u), -card[u], avg_len[u]))


def infer_levels(df, roles, unit=None, min_nesting=0.9):
    """Pick the reporting unit and the geography columns nested within it, coarse -> fine."""
    df = normalise_columns(df)
    if roles.get('scope') and roles.get('scope_value'):
        df = df[df[roles['scope']].astype(str) == roles['scope_value']]
    text = [c for c in roles['text'] if c in df.columns]
    if not text:
        return {'unit': None, 'levels': [], 'excluded': {}}
    card = {c: df[c].nunique() for c in text}
    if unit is None and roles.get('unit_hint') in text:
        unit = roles['unit_hint']
    if unit is None:
        unit = guess_unit(df, text, card)
    levels, excluded = [], {}
    for col in sorted((c for c in text if c != unit), key=lambda c: card[c]):
        nest = _nesting(df, col, unit)
        if card[col] < card[unit]:
            excluded[col] = f'coarser than the unit ({card[col]} values)'
        elif card[col] == card[unit] and nest >= 0.99 and _nesting(df, unit, col) >= 0.99:
            excluded[col] = 'same grouping as the unit'
        elif nest < min_nesting:
            excluded[col] = f'cuts across reporting units (only {nest:.0%} nested) - alternative grouping'
        else:
            levels.append(col)
    return {'unit': unit, 'levels': levels, 'excluded': excluded, 'cardinality': card}


def level_plan(df, roles, inferred, tag_only_ratio=0.6):
    """[(label, column, searchable)] - the finest, near-PSU-level column is tag-only."""
    df = normalise_columns(df)
    n_rows = max(1, len(df))
    plan = [('unit', inferred['unit'], True)]
    levels = inferred['levels']
    for i, col in enumerate(levels, start=1):
        card = inferred['cardinality'].get(col, 0)
        near_unique = card >= tag_only_ratio * n_rows
        finest = i == len(levels)
        tag_only = near_unique and (card >= 200 or finest)  # block-like names: tag articles, never search
        plan.append((f'level{i}', col, not tag_only))
    return plan
