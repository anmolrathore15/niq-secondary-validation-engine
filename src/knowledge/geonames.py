"""GeoNames enrichment: alternate spellings for Masterframe places.

GeoNames (CC BY 4.0) publishes one dump per country:
https://download.geonames.org/export/dump/<ISO2>.zip  (tab-separated, 19 columns).

We keep admin areas (class A: ADM1-ADM4) and populated places (class P), and store
{folded primary name: [alternate names]} in config/countries/geonames/<ISO2>.json.
The gazetteer adds these as aliases on an exact folded match only, so a Masterframe
'Casablanca' gains 'الدار البيضاء', 'Dar el Beida', ... and news in either script is tagged.
"""

import io
import json
import zipfile
from pathlib import Path

from src.core.vocabulary import fold

CONFIG_DIR = Path(__file__).resolve().parents[2] / 'data' / 'profiles' / 'geonames'  # local, not in the repository
URL = 'https://download.geonames.org/export/dump/{iso2}.zip'
COLUMNS = [
    'geonameid',
    'name',
    'asciiname',
    'alternatenames',
    'latitude',
    'longitude',
    'feature_class',
    'feature_code',
    'country_code',
    'cc2',
    'admin1',
    'admin2',
    'admin3',
    'admin4',
    'population',
    'elevation',
    'dem',
    'timezone',
    'modified',
]
ADMIN_CODES = {'ADM1', 'ADM2', 'ADM3', 'ADM4', 'ADMD'}
SCRIPT_RANGES = {'latin': (0x0000, 0x024F), 'arabic': (0x0600, 0x06FF), 'devanagari': (0x0900, 0x097F)}
LANG_SCRIPT = {'ar': 'arabic', 'hi': 'devanagari', 'mr': 'devanagari'}


def _script(text):
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return None
    for name, (lo, hi) in SCRIPT_RANGES.items():
        if all(lo <= ord(c) <= hi for c in letters):
            return name
    return 'other'


def _rows(raw):
    for line in raw.splitlines():
        parts = line.split('\t')
        if len(parts) == len(COLUMNS):
            yield dict(zip(COLUMNS, parts))


def read_dump(data, iso2):
    """Text of <ISO2>.txt from a GeoNames zip (bytes) or plain text (bytes/str)."""
    if isinstance(data, str):
        return data
    if data[:2] == b'PK':
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            name = next((n for n in z.namelist() if n.upper() == f'{iso2.upper()}.TXT'), None)
            name = name or next(n for n in z.namelist() if n.lower().endswith('.txt') and 'readme' not in n.lower())
            return z.read(name).decode('utf-8')
    return data.decode('utf-8')


def parse_geonames(data, iso2, languages=('fr', 'ar', 'en'), min_population=1000, max_aliases=8):
    """{folded name: [aliases]} for admin areas and populated places in the dump.

    Only names in the scripts of the given news languages are kept; codes, URLs and very
    short names are dropped. When two features share a name, the more populous one wins."""
    scripts = {LANG_SCRIPT.get(lang, 'latin') for lang in languages}
    best = {}
    for row in _rows(read_dump(data, iso2)):
        cls, code = row['feature_class'], row['feature_code']
        try:
            pop = int(row['population'] or 0)
        except ValueError:
            pop = 0
        if not (
            (cls == 'A' and code in ADMIN_CODES)
            or (cls == 'P' and (pop >= min_population or code.startswith('PPLA') or code == 'PPLC'))
        ):
            continue
        names = [row['name'], row['asciiname'], *row['alternatenames'].split(',')]
        clean = []
        for n in names:
            n = n.strip()
            if len(n) < 3 or any(ch.isdigit() for ch in n) or '/' in n or (n.isupper() and len(n) <= 4):
                continue
            if _script(n) == 'latin' and len(n) < 5 and fold(n) != fold(row['name']):
                continue  # 'Casa' is a word in other languages; curated city_aliases can add it
            if _script(n) in scripts and fold(n) not in {fold(c) for c in clean}:
                clean.append(n)
        key = fold(row['name'])
        if not key or (key in best and best[key][0] >= pop):
            continue
        best[key] = (pop, [n for n in clean if fold(n) != key][:max_aliases])
    primaries = set(best)
    out = {}
    for key, (_, aliases) in best.items():
        kept = [a for a in aliases if fold(a) not in primaries]  # never alias one real place to another
        if kept:
            out[key] = kept
    return out


def save(iso2, aliases):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    path = CONFIG_DIR / f'{iso2.upper()}.json'
    path.write_text(
        json.dumps(
            {'_comment': 'GeoNames (CC BY 4.0) alternate names; built in the app (Tab 1).', 'aliases': aliases},
            ensure_ascii=False,
            indent=0,
        ),
        encoding='utf-8',
    )
    return path


def load(iso2):
    path = CONFIG_DIR / f'{str(iso2).upper()}.json'
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding='utf-8')).get('aliases', {})


def download(iso2, session, timeout=120):
    r = session.get(URL.format(iso2=iso2.upper()), timeout=timeout)
    r.raise_for_status()
    return r.content
