"""Convert a large Masterframe workbook to Parquet once, so the app loads it in seconds.

    python tools/prepare_masterframe.py "Inputs/SA Country_MF_2022 GIS Updated to PM_c.xlsx"
    python tools/prepare_masterframe.py "Inputs/EGYPT_CODEFRAME_UPDATED (1).xlsx" --sheet CODEFRAME

Picks the biggest sheet and the header row automatically (override with --sheet / --header).
Writes <name>.parquet next to the input unless --out is given. Masterframes are NIQ-confidential:
keep the Parquet file in the same protected location as the workbook, never in the repository.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.core.io import read_uploaded, sheet_names  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('file')
    ap.add_argument('--sheet', default=None)
    ap.add_argument('--header', type=int, default=None, help='header row (0 = first row); default: detect')
    ap.add_argument('--out', default=None)
    args = ap.parse_args(argv)
    src = Path(args.file)
    sheets = sheet_names(str(src))
    sheet = args.sheet or (sheets[0] if sheets else None)
    df = read_uploaded(str(src), sheet=sheet, header='auto' if args.header is None else args.header)
    for c in df.columns:  # Parquet needs one type per column
        if df[c].dtype == object:
            df[c] = df[c].map(lambda v: None if v is None or (isinstance(v, float) and v != v) else str(v))
    out = Path(args.out) if args.out else src.with_suffix('.parquet')
    df.to_parquet(out, index=False)
    print(f'{src.name} [{sheet or "csv"}]: {len(df):,} rows x {len(df.columns)} columns -> {out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
