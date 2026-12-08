import pytest


@pytest.fixture(autouse=True)
def isolated_cache(monkeypatch, tmp_path):
    """Each test gets its own provider cache and SerpApi ledger, so nothing leaks between tests or
    into the real data/cache folder."""
    import src.storage.cache as cache
    import src.storage.usage as usage

    monkeypatch.setattr(cache, 'CACHE', tmp_path)
    monkeypatch.setattr(usage, 'PATH', tmp_path / 'provider_usage.json')


import json as _json
from pathlib import Path as _Path


def market_profile(iso2, name=None, iso3=None, **extra):
    """A market profile as the app builds it, plus example saved settings from tests/fixtures/market_<ISO2>.json
    when that file exists (test data standing in for what a user saves in data/profiles/)."""
    from src.knowledge.country_profile import load_profile, _merge

    prof = load_profile(iso2, name, iso3)
    fx = _Path(__file__).parent / 'fixtures' / f'market_{str(iso2).upper()}.json'
    if fx.exists():
        prof = _merge(prof, _json.loads(fx.read_text(encoding='utf-8')))
    return _merge(prof, extra) if extra else prof
