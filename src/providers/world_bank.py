from src.core.http import build_session

INDICATORS = {
    'Population, total': 'SP.POP.TOTL',
    'Urban population (% of total)': 'SP.URB.TOTL.IN.ZS',
    'GDP growth (annual %)': 'NY.GDP.MKTP.KD.ZG',
    'Inflation, consumer prices (annual %)': 'FP.CPI.TOTL.ZG',
    'Unemployment (% labor force)': 'SL.UEM.TOTL.ZS',
    'Household consumption growth (annual %)': 'NE.CON.PRVT.KD.ZG',
}
UNITS = {
    'SP.POP.TOTL': 'people',
    'SP.URB.TOTL.IN.ZS': 'percent of population',
    'NY.GDP.MKTP.KD.ZG': 'annual percent',
    'FP.CPI.TOTL.ZG': 'annual percent',
    'SL.UEM.TOTL.ZS': 'percent of labor force',
    'NE.CON.PRVT.KD.ZG': 'annual percent',
}


class WorldBankProvider:
    BASE = 'https://api.worldbank.org/v2'

    def __init__(self, timeout=30):
        self.session = build_session()
        self.timeout = timeout

    def fetch(self, iso3, code, start_year, end_year):
        r = self.session.get(
            f'{self.BASE}/country/{iso3}/indicator/{code}',
            params={'format': 'json', 'date': f'{start_year}:{end_year}', 'per_page': 500},
            timeout=self.timeout,
        )
        r.raise_for_status()
        body = r.json()
        if not isinstance(body, list) or len(body) < 2 or body[1] is None:
            return []
        rows = [
            {'year': x['date'], 'value': x['value'], 'unit': UNITS.get(code, '')}
            for x in body[1]
            if x.get('value') is not None
        ]
        rows = sorted(rows, key=lambda x: x['year'])
        prev = None
        for x in rows:
            x['previous_value'] = prev
            x['absolute_change'] = None if prev is None else x['value'] - prev
            x['percentage_change'] = None if prev in (None, 0) else 100 * (x['value'] / prev - 1)
            prev = x['value']
        return rows
