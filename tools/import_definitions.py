"""Convert outlet-definition files (xlsx / csv / docx / pptx, including decks with an embedded workbook)
into the standard table: OTYPE, OTYPE_NM, DEFINITION, IN_SCOPE, SOURCE, NOTE.

The app does the same conversion when you upload a definitions file in tab 2; use this tool for batch work.
    python tools/import_definitions.py --out C:\\NIQ\\defs --name market_a "C:\\path\\Outlet Definition.xlsx"
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.knowledge.definitions_import import convert, match_key, conflicts  # noqa: E402,F401  (re-exported)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('files', nargs='+')
    ap.add_argument('--name', default=None, help='output name; default: the first file name')
    ap.add_argument('--country', default=None, help=argparse.SUPPRESS)  # older spelling of --name
    ap.add_argument('--out', default='.', help='output folder (keep NIQ files outside the repository)')
    args = ap.parse_args(argv)
    defs, unmatched = convert(args.files)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = args.name or args.country or Path(args.files[0]).stem
    path = out / f'{stem}_outlet_definitions.csv'
    defs.to_csv(path, index=False, encoding='utf-8-sig')
    coded = int((defs.OTYPE.astype(str) != '').sum())
    print(f'{len(defs)} outlet types ({coded} with codes) -> {path}')
    for _, r in defs[defs.NOTE != ''].iterrows():
        print(f'   note: {r.OTYPE_NM!r}: {r.NOTE}')
    for _, r in unmatched.iterrows():
        print(f"   code {r.OTYPE} '{r.OTYPE_NM}' has no definition in the source")
    return 0


if __name__ == '__main__':
    sys.exit(main())
