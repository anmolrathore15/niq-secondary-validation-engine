"""Market profiles: one global, market-neutral default + what the app derives or the user saves.

No market ships with the code. A profile is built at runtime from three layers:
1. config/countries/default.json: words and rules grouped by language (never by country);
2. derived from Unicode CLDR (babel): the market's news languages and its name in those languages;
3. data/profiles/<ISO2>.json: choices the user saved in the app for that market (reporting unit, client
   columns, tested news editions...), plus data/profiles/geonames/<ISO2>.json if place names were downloaded.
Lists are appended; dicts are merged key by key (nested dicts one level deep).
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / 'config' / 'countries'
PROFILE_DIR = ROOT / 'data' / 'profiles'  # user-saved market settings: local, never in the repository
# Google News / SerpApi languages the app can use as editions
NEWS_LANGUAGES = {
    'en',
    'fr',
    'ar',
    'es',
    'pt',
    'de',
    'it',
    'nl',
    'tr',
    'hi',
    'id',
    'ru',
    'ja',
    'ko',
    'zh',
    'bn',
    'ta',
    'te',
    'mr',
    'ml',
    'he',
    'pl',
    'sv',
    'no',
    'cs',
    'hu',
    'ro',
    'uk',
    'vi',
    'th',
    'ms',
    'el',
}


def _merge(base, extra):
    out = dict(base)
    for key, value in extra.items():
        if key.startswith('_'):
            continue
        if isinstance(value, list) and isinstance(out.get(key), list):
            if key in ('news_editions',):
                out[key] = value  # editions are replaced, not appended
            else:
                seen, merged = set(), []
                for item in out[key] + value:
                    marker = tuple(item) if isinstance(item, list) else item
                    if marker not in seen:
                        seen.add(marker)
                        merged.append(item)
                out[key] = merged
        elif isinstance(value, dict) and isinstance(out.get(key), dict):
            merged = dict(out[key])
            for k, v in value.items():
                if isinstance(v, dict) and isinstance(merged.get(k), dict):
                    inner = dict(merged[k])
                    for kk, vv in v.items():
                        inner[kk] = (
                            list(dict.fromkeys(vv + inner.get(kk, []))) if isinstance(vv, list) else vv
                        )  # country words first
                    merged[k] = inner
                elif isinstance(v, list) and isinstance(merged.get(k), list):
                    merged[k] = list(dict.fromkeys(v + merged[k]))
                else:
                    merged[k] = v
            out[key] = merged
        else:
            out[key] = value
    return out


def available_profiles():
    """Markets the user has saved settings for (data/profiles/<ISO2>.json)."""
    return sorted(p.stem for p in PROFILE_DIR.glob('*.json')) if PROFILE_DIR.exists() else []


def derive_market(iso2, min_share=10, max_languages=3):
    """News languages and country names from CLDR: languages spoken by >= min_share % of the population that
    news editions support, most-spoken first, plus English as a fallback. The tab 1 coverage test refines this."""
    out = {'news_editions': ['en'], 'country_aliases': []}
    code = str(iso2 or '').upper()
    if len(code) != 2:
        return out
    try:
        from babel import Locale
        from babel.core import get_global
    except ImportError:
        return out
    spoken = get_global('territory_languages').get(code, {})
    ranked = sorted(((v.get('population_percent', 0) or 0, lang) for lang, v in spoken.items()), reverse=True)
    langs = [lang for pct, lang in ranked if pct >= min_share and lang in NEWS_LANGUAGES][:max_languages]
    if 'en' not in langs:
        langs.append('en')
    names = []
    for lang in dict.fromkeys(['en', *langs]):
        try:
            n = Locale(lang).territories.get(code)
        except Exception:
            n = None
        if n and n not in names:
            names.append(n)
    out.update(news_editions=langs, news_country=code, country_aliases=names)
    return out


def save_market(iso2, updates):
    """Merge top-level keys into data/profiles/<ISO2>.json (the user's saved settings for that market)."""
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    path = PROFILE_DIR / f'{str(iso2).upper()}.json'
    data = (
        json.loads(path.read_text(encoding='utf-8'))
        if path.exists()
        else {'_comment': f'Settings saved in the app for market {str(iso2).upper()}. Local to this machine.'}
    )
    data.update(updates)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    return path


def load_profile(iso2=None, name=None, iso3=None):
    profile = json.loads((CONFIG_DIR / 'default.json').read_text(encoding='utf-8'))
    code = str(iso2 or '').upper()
    layers = []
    if code:
        derived = derive_market(code)
        profile['news_editions'] = derived['news_editions']
        profile['news_country'] = derived.get('news_country', code)
        profile['country_aliases'] = list(
            dict.fromkeys([*derived['country_aliases'], *profile.get('country_aliases', [])])
        )
        layers.append('derived (CLDR)')
        saved = PROFILE_DIR / f'{code}.json'
        if saved.exists():
            profile = _merge(profile, json.loads(saved.read_text(encoding='utf-8')))
            layers.append(f'data/profiles/{code}.json')
        from src.knowledge import geonames  # local import: geonames imports vocabulary

        profile['geonames_aliases'] = geonames.load(code)
        if profile['geonames_aliases']:
            layers.append(f'data/profiles/geonames/{code}.json')
    profile['layers'] = layers
    profile['iso2'] = code
    if name:
        profile['name'] = profile.get('name') or name
        if name not in profile['country_aliases']:
            profile['country_aliases'] = [name, *profile['country_aliases']]
    if iso3 and len(str(iso3)) == 3:
        profile.setdefault('iso3', str(iso3).upper())
    if len(str(profile.get('iso3', ''))) != 3 and code:
        match = next((r for r in country_list() if r.get('iso2') == code), None)
        if match:
            profile['iso3'] = match['iso3']
            profile.setdefault('name', match['name'])
    profile['has_saved_settings'] = (PROFILE_DIR / f'{code}.json').exists() if code else False
    profile['has_country_file'] = profile['has_saved_settings']  # kept for older callers
    return profile


def terms_for(mapping, key, languages):
    """Flatten {key: {lang: [...]}} for the given languages."""
    block = mapping.get(key, {})
    return list(dict.fromkeys(t for lang in languages for t in block.get(lang, [])))


def country_list():
    """ISO 3166 countries: [{'name', 'official', 'iso2', 'iso3'}], from config/countries/iso3166.json."""
    path = CONFIG_DIR / 'iso3166.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
