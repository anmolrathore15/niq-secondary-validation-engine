from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Article:
    provider: str
    title: str
    url: str
    source: str | None
    published_at: datetime | None
    snippet: str | None
    query: str
    language: str
    country: str
    discovered_by: list[str] = field(default_factory=list)
    score: float = 0.0
    period_status: str = 'DATE_UNKNOWN'
    country_status: str = 'COUNTRY_UNKNOWN'
    geography_status: str = 'GEOGRAPHY_UNKNOWN'
    otype_status: str = 'OTYPE_UNKNOWN'
    evidence_strength: str = 'EXCLUDE'
    reason_codes: list[str] = field(default_factory=list)
    include_default: bool = False
    places: str = ''
    mbd_rollup: str = ''
    otype_target: str = ''
    mbd_target: str = ''
    store_event: bool = False
