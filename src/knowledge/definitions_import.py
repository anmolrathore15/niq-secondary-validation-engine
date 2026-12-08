"""Read outlet-definition files in any common layout into the standard table.

Columns out: OTYPE, OTYPE_NM, DEFINITION, IN_SCOPE, SOURCE, NOTE.
  .xlsx/.xls/.csv  a sheet with an outlet-type column and a definition column (header row found anywhere in
                   the first 12 rows); an optional sheet that lists OTYPE codes is matched to the names safely
  .docx            "Name: definition" paragraphs or two-column tables (English kept; Arabic lines skipped)
  .pptx            one slide per outlet type (title + body or table), or a deck with an embedded workbook
Nothing here is specific to a market. Rows that cannot be fully resolved are kept and explained in NOTE.
"""

import io
import re
import tempfile
import zipfile
from pathlib import Path

import pandas as pd
from rapidfuzz.fuzz import token_set_ratio

from src.core.vocabulary import fold

COLUMNS = ['OTYPE', 'OTYPE_NM', 'DEFINITION', 'IN_SCOPE', 'SOURCE', 'NOTE']
ARABIC = re.compile(r'[\u0600-\u06FF]')


def clean_name(value):
    s = ' '.join(str(value or '').replace('\xa0', ' ').split())
    s = re.sub(r'^[\s\-–•:]+', '', s)
    return re.sub(r'[\s:\-–]+$', '', s).strip()


def clean_text(value):
    s = str(value or '').replace('\xa0', ' ').replace('\r', '\n')
    return ' '.join(s.split())


SAME = [
    ('mini market', 'minimarket'),
    ('mini-market', 'minimarket'),
    ('self service', 'selfservice'),
    ('self-service', 'selfservice'),
    ('fast food', 'fastfood'),
    ('petrol station', 'petrolstation'),
]


EXCLUSIVE_GROUPS = [
    {'local', 'arabic', 'asian', 'international', 'intl'},
    {'large', 'medium', 'small', 'super'},
    {'traditional', 'modern'},
    {'main', 'branch'},
]
PRESENCE_GROUPS = [{'semi'}, {'without', 'no'}]


def conflicts(a, b):
    """True when two outlet names differ on a word that changes the outlet type."""
    ta, tb = set(a.split()), set(b.split())
    for g in EXCLUSIVE_GROUPS:
        x, y = ta & g, tb & g
        if x and y and not x & y:
            return True
    return any(bool(ta & g) != bool(tb & g) for g in PRESENCE_GROUPS)


def match_key(name):
    """'Hypermarkets 2501+ m2' and 'Hypermarket (2501m2+)' -> 'hypermarket'."""
    s = fold(re.sub(r'\([^)]*\d[^)]*\)', ' ', str(name)))  # drop '(2501m2+)', keep '(Local / Arabic)'
    for a, b in SAME:
        s = s.replace(a, b)
    s = re.sub(r'\d+\s*(?:m2|m²|sqm)?|[+\-–/&,.:()]|\bm2\b|\bsqm\b', ' ', s)

    def singular(w):
        if len(w) > 4 and w.endswith('ies'):
            return w[:-3] + 'y'
        return w[:-1] if len(w) > 4 and w.endswith('s') and not w.endswith('ss') else w

    return ' '.join(singular(w) for w in s.split())


# ---- xlsx -----------------------------------------------------------------------------------
def _header(rows):
    """(row index, {role: col index}) of the first row that looks like a header."""
    for i, row in enumerate(rows[:12]):
        cells = [fold(c) if c is not None else '' for c in row]
        role = {}
        for j, c in enumerate(cells):
            if not c:
                continue
            if (
                c in ('otype_nm', 'outlet type', 'outlet types', 'shop type', 'store type', 'outlet')
                and 'name' not in role
            ):
                role['name'] = j
            elif c.startswith('defin') and 'def' not in role:
                role['def'] = j
            elif c in ('otype', 'code', 'otype code', 'shop type code') and 'code' not in role:
                role['code'] = j
            elif c in ('remark', 'remarks', 'scope', 'in scope', 'rres', 'census') and 'scope' not in role:
                role['scope'] = j
        if 'name' in role:
            return i, role
    return None, {}


def read_xlsx(data, source):
    """(definitions frame, code-list frame). Either may be empty."""
    xl = pd.read_excel(
        io.BytesIO(data) if isinstance(data, bytes) else data, sheet_name=None, header=None, engine='openpyxl'
    )
    defs, codes = [], []
    for sheet, df in xl.items():
        rows = df.where(df.notna(), None).values.tolist()
        h, role = _header(rows)
        if h is None:
            continue
        for row in rows[h + 1 :]:
            get = lambda k: row[role[k]] if k in role and role[k] < len(row) else None
            name = clean_name(get('name'))
            if not name or fold(name) in ('outlet type', 'otype_nm'):
                continue
            code = get('code')
            code = '' if code is None else re.sub(r'\.0$', '', str(code).strip())
            rec = {
                'OTYPE': code,
                'OTYPE_NM': name,
                'IN_SCOPE': clean_text(get('scope')),
                'SOURCE': f'{source} [{sheet}]',
            }
            if 'def' in role:
                d = clean_text(get('def')).lstrip(': ')
                if d:
                    defs.append({**rec, 'DEFINITION': d})
            elif code:
                codes.append(rec)
    return pd.DataFrame(defs), pd.DataFrame(codes)


# ---- docx -----------------------------------------------------------------------------------
NAME_LINE = re.compile(r'^([A-Z][A-Za-z0-9 /&()\'’.,+\-]{2,70}?)\s*:\s*(.*)$')


def read_docx(path, source):
    import docx  # python-docx

    doc = docx.Document(path)
    paras = [clean_text(p.text) for p in doc.paragraphs]
    for t in doc.tables:  # some definition files are laid out as tables
        for r in t.rows:
            cells = [clean_text(c.text) for c in r.cells]
            if len(cells) >= 2 and cells[0] and cells[1]:
                paras.append(f'{cells[0]}: {cells[1]}')
    out, cur = [], None
    for p in paras:
        if not p or (ARABIC.search(p) and len(ARABIC.findall(p)) > 0.2 * len(p)):
            continue
        if fold(p).startswith('definition of') or re.fullmatch(r'\[[^\]]*\](\s*\[[^\]]*\])*', p):
            continue
        m = NAME_LINE.match(p)
        if m and len(m.group(1).split()) <= 8:
            cur = {
                'OTYPE': '',
                'OTYPE_NM': clean_name(m.group(1)),
                'DEFINITION': m.group(2).strip(),
                'IN_SCOPE': '',
                'SOURCE': source,
            }
            out.append(cur)
        elif cur is not None:
            cur['DEFINITION'] = f'{cur["DEFINITION"]} {p}'.strip()
    return pd.DataFrame(out)


# ---- pptx -----------------------------------------------------------------------------------
def read_pptx(path, source):
    from pptx import Presentation

    with zipfile.ZipFile(path) as z:
        embedded = [n for n in z.namelist() if n.startswith('ppt/embeddings/') and n.endswith('.xlsx')]
        best, best_codes = pd.DataFrame(), pd.DataFrame()
        for n in embedded:  # DCIM manuals: the outlet definitions are an embedded workbook
            try:
                d, c = read_xlsx(z.read(n), f'{source} > {n.rsplit("/", 1)[-1]}')
            except Exception:
                continue
            if len(d) > len(best):
                best, best_codes = d, c
        if len(best) >= 5:
            return best, best_codes
    rows = []
    for i, slide in enumerate(Presentation(path).slides, start=1):
        texts = []
        for sh in slide.shapes:  # text boxes first, then table cells (some decks put the body in a table)
            if sh.has_text_frame and sh.text_frame.text.strip():
                texts.append(sh.text_frame.text)
            elif getattr(sh, 'has_table', False) and sh.has_table:
                texts += [c.text for r in sh.table.rows for c in r.cells if c.text.strip()]
        if len(texts) < 2:
            continue
        title, body = clean_name(texts[0]), clean_text(' '.join(texts[1:]).replace('·', ' ').replace('\n', ' '))
        if title and body and len(title) <= 90:
            rows.append(
                {'OTYPE': '', 'OTYPE_NM': title, 'DEFINITION': body, 'IN_SCOPE': '', 'SOURCE': f'{source} [slide {i}]'}
            )
    return pd.DataFrame(rows), pd.DataFrame()


# ---- codes ----------------------------------------------------------------------------------
def attach_codes(defs, codes, cutoff=85):
    defs = defs.copy()
    defs['NOTE'] = ''
    if codes.empty:
        defs.loc[defs.OTYPE.astype(str).str.strip() == '', 'NOTE'] = 'no OTYPE code in source'
        return defs, codes.iloc[0:0]
    used = set()
    keys = {i: match_key(n) for i, n in codes.OTYPE_NM.items()}
    partial = len(codes) < 0.5 * len(defs)  # a short notes sheet, not the full code list

    def score(a, b):  # 'Wholesaler' must not take 'Semi wholesaler'; 'local' must not take 'international'
        return 0 if conflicts(a, b) else token_set_ratio(a, b)

    for i, row in defs.iterrows():
        if str(row.OTYPE).strip():
            continue
        k = match_key(row.OTYPE_NM)
        scored = sorted(((score(k, ck), j) for j, ck in keys.items() if j not in used), reverse=True)
        if scored and scored[0][0] >= cutoff:
            j = scored[0][1]
            used.add(j)
            defs.at[i, 'OTYPE'] = codes.at[j, 'OTYPE']
            if codes.at[j, 'IN_SCOPE'] and not row.IN_SCOPE:
                defs.at[i, 'IN_SCOPE'] = codes.at[j, 'IN_SCOPE']
            if fold(codes.at[j, 'OTYPE_NM']) != fold(row.OTYPE_NM):
                defs.at[i, 'NOTE'] = f"code from '{codes.at[j, 'OTYPE_NM']}'"
        else:
            defs.at[i, 'NOTE'] = 'no OTYPE code in source' if partial else 'not in the code list (likely out of scope)'
    unmatched = codes.loc[[j for j in codes.index if j not in used]]
    return defs, unmatched


def read_csv_definitions(path):
    """A CSV laid out like a definitions sheet (header detected the same way as for Excel)."""
    raw = pd.read_csv(path, header=None, dtype=str).fillna('')
    rows = raw.values.tolist()
    h, role = _header(rows)
    if h is None:
        return pd.DataFrame()
    out = []
    for row in rows[h + 1 :]:
        name = clean_name(row[role['name']]) if role['name'] < len(row) else ''
        d = clean_text(row[role['def']]) if 'def' in role and role['def'] < len(row) else ''
        if name:
            code = str(row[role['code']]).strip() if 'code' in role and role['code'] < len(row) else ''
            out.append(
                {
                    'OTYPE': re.sub(r'\.0$', '', code),
                    'OTYPE_NM': name,
                    'DEFINITION': d,
                    'IN_SCOPE': clean_text(row[role['scope']]) if 'scope' in role else '',
                    'SOURCE': Path(path).name,
                }
            )
    return pd.DataFrame(out)


def convert(paths):
    frames, code_frames = [], []
    for p in paths:
        p = Path(p)
        suffix = p.suffix.lower()
        if suffix in ('.xlsx', '.xlsm', '.xls'):
            d, c = read_xlsx(str(p), p.name)
        elif suffix == '.docx':
            d, c = read_docx(str(p), p.name), pd.DataFrame()
        elif suffix == '.pptx':
            d, c = read_pptx(str(p), p.name)
        elif suffix == '.csv':
            d, c = read_csv_definitions(p), pd.DataFrame()
        else:
            raise ValueError(f'{p.name}: use .xlsx, .docx, .pptx or .csv')
        frames.append(d)
        code_frames.append(c)
    defs = (
        pd.concat([f for f in frames if not f.empty], ignore_index=True)
        if any(not f.empty for f in frames)
        else pd.DataFrame(columns=COLUMNS)
    )
    codes = (
        pd.concat([c for c in code_frames if not c.empty], ignore_index=True)
        if any(not c.empty for c in code_frames)
        else pd.DataFrame(columns=COLUMNS)
    )
    for col in COLUMNS:
        for f in (defs, codes):
            if col not in f:
                f[col] = ''
    defs = defs.drop_duplicates(subset=['OTYPE_NM', 'DEFINITION'])
    defs, unmatched = attach_codes(defs, codes)
    dup = defs[(defs.OTYPE.astype(str) != '') & defs.duplicated('OTYPE', keep=False)]
    for i in dup.index:
        defs.at[i, 'NOTE'] = (
            defs.at[i, 'NOTE'] + '; ' if defs.at[i, 'NOTE'] else ''
        ) + f'duplicate OTYPE {defs.at[i, "OTYPE"]}: check the source'
    return defs[COLUMNS].reset_index(drop=True), unmatched[COLUMNS] if not unmatched.empty else unmatched


def convert_upload(uploaded):
    """Streamlit upload (or path) -> (definitions, codes without a definition)."""
    if isinstance(uploaded, (str, Path)):
        return convert([uploaded])
    suffix = Path(getattr(uploaded, 'name', 'file')).suffix.lower()
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / f'definitions{suffix}'
        path.write_bytes(uploaded.getvalue())
        defs, unmatched = convert([path])
    name = getattr(uploaded, 'name', '')
    if 'SOURCE' in defs:
        defs['SOURCE'] = defs['SOURCE'].astype(str).str.replace('definitions' + suffix, name, regex=False)
    return defs, unmatched
