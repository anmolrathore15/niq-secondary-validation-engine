"""Reading uploaded Masterframes and definition files: any sheet, header row found automatically."""

import io

import pandas as pd


def _buffer(uploaded):
    if hasattr(uploaded, 'getvalue'):
        return io.BytesIO(uploaded.getvalue())
    return uploaded


def sheet_names(uploaded):
    """Sheet names of an Excel upload, biggest first ([] for csv / parquet)."""
    name = str(getattr(uploaded, 'name', uploaded)).lower()
    if not name.endswith(('.xlsx', '.xlsm', '.xls')):
        return []
    if name.endswith('.xls'):
        return pd.ExcelFile(_buffer(uploaded), engine='xlrd').sheet_names
    import openpyxl

    wb = openpyxl.load_workbook(_buffer(uploaded), read_only=True)
    sizes = {ws.title: (ws.max_row or 0) * (ws.max_column or 0) for ws in wb.worksheets}
    wb.close()
    return sorted(sizes, key=lambda k: -sizes[k])


def find_header_row(raw, max_scan=15):
    """Row index whose cells look most like column names: many distinct, non-numeric text cells.
    Handles files with a banner row above the header (e.g. 'Updated | Updated | OLD ...')."""
    best, best_score = 0, -1
    for i in range(min(max_scan, len(raw))):
        cells = [str(c).strip() for c in raw.iloc[i].tolist() if pd.notna(c) and str(c).strip()]
        texts = [c for c in cells if not c.replace('.', '', 1).replace('-', '', 1).isdigit()]
        score = len(set(texts)) - 0.5 * (len(texts) - len(set(texts)))
        if score > best_score + 1:
            best, best_score = i, score
    return best


def read_uploaded(uploaded, sample_rows=None, sheet=None, header='auto'):
    name = str(getattr(uploaded, 'name', uploaded)).lower()
    if name.endswith('.parquet'):
        df = pd.read_parquet(_buffer(uploaded))
        return df.head(sample_rows) if sample_rows else df
    if name.endswith('.csv'):
        return pd.read_csv(_buffer(uploaded), nrows=sample_rows, low_memory=False)
    if not name.endswith(('.xlsx', '.xlsm', '.xls')):
        raise ValueError('Supported formats: .xlsx, .xls, .csv, .parquet')
    engine = 'xlrd' if name.endswith('.xls') else 'openpyxl'
    sheet = 0 if sheet in (None, '') else sheet
    if header == 'auto':
        raw = pd.read_excel(_buffer(uploaded), sheet_name=sheet, header=None, nrows=15, engine=engine)
        header = find_header_row(raw)
    df = pd.read_excel(_buffer(uploaded), sheet_name=sheet, header=header, nrows=sample_rows, engine=engine)
    df.columns = [str(c) for c in df.columns]
    return df.loc[:, ~df.columns.str.match(r'^Unnamed: \d+$')]
