# Markets, Masterframes and outlet definitions

The platform has no built-in market. Everything below is detected from the files you upload, or saved by you locally.

No market ships with the code: there are no per-country files, packs or bundled definitions. Every run uses:

| Layer | Where | Who writes it |
|---|---|---|
| Global rules and words | `config/countries/default.json` | Code owners. Words are grouped by **language**, never by country |
| Market basics | derived at runtime from Unicode CLDR (`babel`) | News languages (spoken by >= 10% + English) and the country's names |
| Your choices for a market | `data/profiles/<ISO2>.json` (local, git-ignored) | The app, when you click "Remember these choices" or save tested news languages |
| Place spellings | `data/profiles/geonames/<ISO2>.json` (local) | Tab 1 → GeoNames (recommended once per market) |

On every Masterframe upload the app detects, for any layout:
1. Column roles: scope, store-count weight, population, urbanity, ID/code columns, notes/check columns, and client
   columns (client tags such as `...(CCI)`, JTI, BAT, Henkel, or words like custom/client). Each is shown for confirmation.
2. The reporting unit: a unit-like name (MBD, STD, stratum) first, otherwise the grouping most other geography columns
   nest under; then the levels nested within it, coarse to fine. Columns that cut across units are excluded with a reason.
3. Clean place names: admin prefixes in many languages, numeric code prefixes repeated down a column, admin words that end
   many names of a column ("Center", "NU": detected and shown for confirmation), bracket notes that repeat another place.

On every outlet-definitions upload (xlsx, xls, csv, docx, pptx): outlet types, definitions and codes are read from any of
the usual layouts, then channel, size band, chains named in the definitions and search words per news language.
Outlet types that share the same search words (Large / Medium / Small Groceries) share one search, and its results
count for each of them.

## How queries are built

1. **Tab 1.** Upload the Masterframe. A place list (gazetteer) is built from the reporting unit and the levels nested
   under it. Names are cleaned (admin prefixes and suffixes removed, spelling variants merged); client columns are never
   used. Download the list as CSV to review it.
2. **Tab 2.** Upload the outlet definitions. The outlet knowledge base adds channel group, size band, chains named in
   each definition and search words per news language.
3. **Tab 3.** Choose the reporting units, outlet types, query families and languages. Queries pack several places into
   one search, for example `(Place A OR Place B OR Place C) ("supermarket" OR "grocery store")`.
4. **Tab 4.** Every article is tagged with the places it mentions and rolled up to its reporting unit, so an article that
   names only a small place still counts for its unit. Saturated RSS queries are re-run per quarter.
