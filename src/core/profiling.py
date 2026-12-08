import re
import pandas as pd

GEO_HINTS = (
    'rname',
    'pname',
    'aname',
    'bname',
    'psu',
    'country',
    'region',
    'province',
    'prefecture',
    'commune',
    'governorate',
    'governate',
    'district',
    'wilaya',
    'daira',
    'city',
    'town',
    'village',
    'block',
    'area',
    'zone',
    'territory',
    'mbd',
    'urban',
    'rural',
    'geo',
    'client_region',
    'sales_region',
)


def profile_dataframe(df):
    rows = []
    n = max(len(df), 1)
    for c in df.columns:
        s = df[c]
        lname = re.sub(r'[^a-z0-9]+', '_', str(c).lower())
        d = int(s.nunique(dropna=True))
        role = 'Geography/reporting candidate' if any(x in lname for x in GEO_HINTS) else 'Other'
        if any(x in lname for x in ('outlet_id', 'shop_id', 'store_id')) or (d / n > 0.98 and d > 100):
            role = 'Possible outlet ID'
        if any(x in lname for x in ('otype', 'shoptype', 'storetype')):
            role = 'Possible OTYPE'
        if lname.endswith('_custom') or 'custom' in lname:
            role = 'Client custom geography (never sent to search)'
        rows.append(
            {
                'column': str(c),
                'dtype': str(s.dtype),
                'non_null': int(s.notna().sum()),
                'null_pct': round(100 * s.isna().mean(), 2),
                'distinct': d,
                'distinct_ratio': round(d / n, 4),
                'suggested_role': role,
                'samples': ' | '.join(map(str, s.dropna().drop_duplicates().head(5))),
            }
        )
    return pd.DataFrame(rows)


def parent_consistency(df, parent, child):
    p = df[[parent, child]].dropna().drop_duplicates()
    if p.empty:
        return 0.0
    return float((p.groupby(child)[parent].nunique() == 1).mean())
