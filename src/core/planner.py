import pandas as pd

FAMILY_PRIORITY = {
    'neutral': 1,
    'opening_expansion': 2,
    'closure_contraction': 3,
    'structural_context': 4,
}


def build_execution_plan(queries: pd.DataFrame, maximum_calls: int) -> pd.DataFrame:
    """Allocate limited paid-provider calls fairly across OTYPEs."""
    if queries.empty or maximum_calls <= 0:
        return queries.head(0)

    planned = queries.copy()
    if 'enabled' not in planned.columns:
        planned['enabled'] = True

    planned = planned[planned['enabled'].fillna(False).astype(bool)].copy()
    planned['family_priority'] = planned['family'].map(FAMILY_PRIORITY).fillna(99)
    planned = planned.drop_duplicates(subset=['query'])
    planned = planned.sort_values(['family_priority', 'OTYPE_NM'])
    return planned.head(maximum_calls).drop(columns=['family_priority'], errors='ignore')
