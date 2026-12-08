"""Text matching helpers and outlet-type vocabulary, driven by the country profile.

fold() makes matching accent-, case- and apostrophe-insensitive in any Latin
language; Arabic and other scripts pass through unchanged.
"""

import re
import unicodedata

from src.knowledge.country_profile import load_profile

_DEFAULT = None


def _profile(profile):
    global _DEFAULT
    if profile is not None:
        return profile
    if _DEFAULT is None:
        _DEFAULT = load_profile()
    return _DEFAULT


def fold(value):
    text = unicodedata.normalize('NFKD', str(value or ''))
    text = ''.join(ch for ch in text if not unicodedata.combining(ch))
    text = text.replace('-', ' ').replace('’', ' ').replace("'", ' ')
    return ' '.join(text.casefold().split())


def contains_term(folded_text, term):
    """Whole-word match (optional plural s/x) of a term inside already-folded text."""
    t = fold(term)
    if not t:
        return False
    return re.search(r'(?<!\w)' + re.escape(t) + r'(?:s|x)?(?!\w)', folded_text) is not None


def format_key(otype_name, profile=None):
    """Profile format_terms key that applies to an OTYPE name ('Large Grocery' -> 'grocery')."""
    prof = _profile(profile)
    raw = fold(otype_name)
    # 'Large Groceries' / 'Pharmacies' / 'Supermarkets' -> singular forms, so 'grocery' / 'pharmacy' match
    name = ' '.join(
        [
            raw,
            *[
                w[:-3] + 'y' if w.endswith('ies') and len(w) > 4 else w[:-1]
                for w in raw.split()
                if (w.endswith('s') and len(w) > 4 and not w.endswith('ss'))
            ],
        ]
    )
    keys = sorted(prof.get('format_terms', {}), key=len, reverse=True)
    hit = next((k for k in keys if fold(k) in name), None)
    if hit:
        return hit
    # local OTYPE names ('Kirana Store', 'Chemist', 'Baqala', 'Spaza') -> the format they belong to
    syn = sorted(prof.get('format_synonyms', {}).items(), key=lambda kv: len(kv[0]), reverse=True)
    return next((v for k, v in syn if fold(k) in name and v in prof.get('format_terms', {})), None)


def expand_otype_terms(terms, profile=None, languages=None):
    """The given OTYPE terms plus profile synonyms in all (or the given) languages."""
    prof = _profile(profile)
    out = [str(t).strip() for t in terms if str(t).strip()]
    for term in list(out):
        key = format_key(term, prof)
        if key:
            block = prof['format_terms'][key]
            for lang, words in block.items():
                if languages is None or lang in languages:
                    out.extend(words)
    seen, result = set(), []
    for term in out:
        f = fold(term)
        if f and f not in seen:
            seen.add(f)
            result.append(term)
    return result


def country_aliases(country, profile=None):
    prof = _profile(profile)
    return list(dict.fromkeys([str(country), *prof.get('country_aliases', [])]))


def retail_terms(profile=None, languages=None):
    prof = _profile(profile)
    return [
        t
        for lang, words in prof.get('retail_terms', {}).items()
        if languages is None or lang in languages
        for t in words
    ]


_BRAND_PATTERN = re.compile(
    r'(?:chains such as|chains like|brands such as|such chains as|for example|e\.g\.|including)\s+(.+?)'
    r'(?:\s+(?:belong|are few examples|are examples|are included|fall under)|[.;]|$)',
    flags=re.IGNORECASE | re.DOTALL,
)


def definition_brands(definition):
    """Chain names a definition lists after 'chains such as' / 'e.g.' / 'for example'."""
    text = str(definition or '')
    match = _BRAND_PATTERN.search(text)
    if not match or not re.search(r'(?i)chain|brand|store', text[: match.start() + 30]):
        return []
    parts = re.split(r',|/|\band\b|\bet\b|\bor\b', match.group(1))
    out = []
    for p in parts:
        p = p.strip(" .'’")
        if 1 < len(p) <= 40 and p[:1].isupper():
            out.append(p)
    return out


PACK_STOP = {
    'figaro',
    'le figaro',
    'monde',
    'times',
    'nation',
    'guardian',
    'independent',
    'herald',
    'express',
    'tribune',
    'gazette',
    'standard',
    'sunday',
    'daily',
    'mirror',
    'metro',
    'carrefour de',
    'galaxy',
    'apple',
    'orange',
    'amazon',
    'subway',
    'shell',
}


class PackOTypes(tuple):
    """OTYPEs attached to a chain from saved market settings (not from the uploaded definitions).
    Pack chains can confirm the target format but never veto an article: OSM names are noisy."""


def _pack_alias_ok(alias):
    """Pack chain names that are safe to match in news text (no 'Paul', 'Max', 'Figaro')."""
    a = fold(alias)
    if len(a) < 3 or a in PACK_STOP:
        return False
    latin = all(ord(c) < 0x250 for c in a)
    return not latin or ' ' in a or len(a) >= 5


def build_brand_map(shoptypes, profile=None, use_pack=True):
    """{folded brand: OTYPE_NM or tuple of OTYPE_NMs}.

    Brands named in the uploaded definitions win. Chains from saved market settings
    (`brands_by_format`, built from OSM name-suggestion-index) are attached to every
    OTYPE whose name maps to the same format key ('Large Grocery' and 'Small Grocery'
    both get grocery chains)."""
    prof = _profile(profile)
    aliases = {fold(k): v for k, v in prof.get('brand_aliases', {}).items()}
    brand_map = {}
    if shoptypes is None or 'OTYPE_NM' not in getattr(shoptypes, 'columns', []):
        return brand_map
    if 'DEFINITION' in shoptypes.columns:
        for _, row in shoptypes.iterrows():
            for brand in definition_brands(row.get('DEFINITION')):
                key = fold(brand)
                for name in [key, *[fold(a) for a in aliases.get(key, [])]]:
                    brand_map.setdefault(name, str(row.get('OTYPE_NM')).strip())
    if not use_pack:
        return brand_map
    by_key = {}
    for name in shoptypes['OTYPE_NM'].dropna().astype(str).str.strip().unique():
        key = format_key(name, prof)
        if key:
            by_key.setdefault(key, []).append(name)
    for key, chains in prof.get('brands_by_format', {}).items():
        otypes = by_key.get(key)
        if not otypes:
            continue
        value = PackOTypes(otypes)
        for chain in chains:
            names = chain if isinstance(chain, list) else [chain]
            for alias in names:
                if _pack_alias_ok(alias):
                    brand_map.setdefault(fold(alias), value)
    return brand_map


def brand_otypes(value):
    """Brand-map value as a set of OTYPE names."""
    if isinstance(value, (tuple, list, set)):
        return {str(v).strip() for v in value}
    return {str(value).strip()}


def brand_hits(folded_text, brand_map):
    hits = [b for b in brand_map if contains_term(folded_text, b)]
    return [b for b in hits if not any(b != o and b in o for o in hits)]
