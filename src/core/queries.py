import re
import unicodedata
from datetime import timedelta


def norm(v):
    return unicodedata.normalize('NFKC', str(v or '')).casefold()


def clean_otype_name(name):
    x = re.sub(r'\([^)]*\)', ' ', str(name))
    x = re.sub(r'\s+', ' ', x).strip()
    return [t.strip() for t in re.split(r'\s*/\s*|\s+OR\s+', x, flags=re.I) if t.strip()] or [str(name).strip()]


def definition_terms(definition, max_terms=5):
    words = re.findall(r'\w+', norm(definition), flags=re.UNICODE)
    stop = {'the', 'and', 'with', 'from', 'that', 'this', 'pour', 'avec', 'dans', 'les', 'des', 'une', 'un'}
    return list(dict.fromkeys(w for w in words if len(w) > 3 and w not in stop))[:max_terms]


def group(terms):
    return terms[0] if len(terms) == 1 else '(' + ' OR '.join(f'"{x}"' for x in terms) + ')'


def generate_queries(otype_name, definition, geography, start_date, end_date, country=''):
    otype = group(clean_otype_name(otype_name))
    loc = ' '.join(x for x in [str(country).strip(), str(geography).strip()] if x)
    provider_end_date = end_date + timedelta(days=1)

    date = f'after:{start_date.isoformat()} before:{provider_end_date.isoformat()}'
    rows = [
        {'family': 'neutral', 'query': f'{loc} {otype}'.strip(), 'enabled': True, 'level': 'OTYPE'},
        {
            'family': 'opening_expansion',
            'query': f'{loc} {otype} (opening OR expansion OR "new store" OR "new branch")',
            'enabled': True,
            'level': 'OTYPE',
        },
        {
            'family': 'closure_contraction',
            'query': f'{loc} {otype} (closure OR closed OR bankruptcy OR liquidation)',
            'enabled': True,
            'level': 'OTYPE',
        },
        {
            'family': 'structural_context',
            'query': f'{loc} ("retail development" OR "commercial permit" OR "business registration")',
            'enabled': False,
            'level': 'GEOGRAPHY',
        },
    ]
    for r in rows:
        r['query_with_dates'] = f'{r["query"]} {date}'
    return rows
