import time
import os
from datetime import date
import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from src.core.io import read_uploaded, sheet_names
from src.core.periods import year_period, quarter_period, month_period, month_range
from src.core.profiling import profile_dataframe
from src.core.queries import generate_queries
from src.core.planner import build_execution_plan
from src.core.vocabulary import expand_otype_terms, country_aliases, build_brand_map, brand_otypes
from src.knowledge.geography import (
    detect_admin_suffixes,
    build_gazetteer,
    place_index,
    search_names,
)
from src.knowledge.outlets import build_outlet_kb
from src.knowledge.country_profile import save_market, load_profile, available_profiles, country_list
from src.knowledge.masterframe_prep import detect_roles, infer_levels, level_plan
from src.knowledge.onboarding import candidate_editions, coverage_probe, recommend
from src.knowledge.geonames import parse_geonames, save as geonames_save, download as geonames_download
from src.core.http import build_session
from src.evidence.stories import assign_stories
from src.knowledge.query_builder import merge_same_queries, build_kb_queries, split_dated_query, FAMILIES, FAMILY_HELP
from src.core.dedupe import deduplicate
from src.evidence.pipeline import evaluate, terms_for_row
from src.evidence.ai_claims import build_prompt, parse_claims, verify_claims
from src.evidence.evaluation import provider_contribution
from src.providers.ai_mode import AiModeProvider
from src.storage.credits import CreditGuard, CreditLimitReached
from src.evidence.summary import (
    STRENGTHS,
    DEFAULT_STRENGTHS,
    SCORE_BAND_CAPTION,
    articles_to_frame,
    retrieval_stats,
    reason_counts,
    prepare_display,
    no_results_message,
)
from src.providers.google_rss import GoogleRssProvider
from src.providers.serpapi import SerpApiProvider
from src.providers.tavily import TavilyProvider
from src.storage.usage import provider_used
from src.providers.world_bank import WorldBankProvider, INDICATORS
from src.storage.usage import status
from src.llm.client import LLMClient, LLMConfig, TokenBudget
from src.llm.pipeline import review as llm_review, places_lookup
from src.knowledge.definitions_import import convert_upload

load_dotenv(override=True)
APP_VERSION = '0.9.1'
st.set_page_config(page_title='NIQ Secondary Validation', layout='wide')
st.title('NIQ Secondary-Data Validation')
st.caption(f'v{APP_VERSION}')
defs = {
    'master': None,
    'profile': None,
    'geo_fields': [],
    'shoptypes': pd.DataFrame(columns=['OTYPE', 'OTYPE_NM', 'DEFINITION']),
    'queries': pd.DataFrame(),
    'articles': pd.DataFrame(),
    'period': year_period(date.today().year),
    'errors': [],
    'serp_calls': 0,
    'retrieval_stats': {},
    'query_diagnostics': pd.DataFrame(),
    'gazetteer': pd.DataFrame(),
    'master_fp': None,
    'outlet_kb': pd.DataFrame(),
    'ai_claims': [],
    'ai_answers': [],
    'ai_notes': [],
    'profile_cfg': load_profile(),
}
for k, v in defs.items():
    if k not in st.session_state:
        st.session_state[k] = v
country_name = ''
iso3 = ''
google_country = ''
tabs = st.tabs(
    [
        '1 Market & Masterframe',
        '2 Shoptypes',
        '3 Period & Queries',
        '4 News Evidence',
        '5 Macroeconomic Indicators',
        '6 Connectivity',
    ]
)
with tabs[0]:
    countries = country_list()
    have = set(available_profiles())
    label = lambda r: f'{r["name"]} ({r["iso2"]} / {r["iso3"]})' + (' - saved settings' if r['iso2'] in have else '')
    labels = [label(r) for r in countries]
    a, b = st.columns([3, 1])
    pick = (
        a.selectbox(
            'Market (country)',
            labels,
            index=None,
            placeholder='Select the market of the Masterframe',
            help='Type to search. Nothing is preset for any market: news languages and country names come from CLDR, everything else from your Masterframe and definitions. "saved settings" = you saved choices for this market on this machine.',
        )
        if countries
        else None
    )
    if pick:
        sel = countries[labels.index(pick)]
        country_name, iso3, google_country = sel['name'], sel['iso3'], sel['iso2']
    else:
        st.info(
            'Select the market to begin. The app works the same way for any market: upload its Masterframe here and its outlet definitions in tab 2.'
        )
        st.stop()
    with b.popover('Edit codes'):
        country_name = st.text_input('Country name', country_name)
        iso3 = st.text_input('ISO3', iso3).upper()
        google_country = st.text_input('Country code (ISO2)', google_country).upper()
    st.caption(f'{country_name}: ISO2 {google_country}, ISO3 {iso3}')
    profile = load_profile(google_country, country_name, iso3)
    st.session_state.profile_cfg = profile
    if len(iso3) != 3:
        if len(str(profile.get('iso3', ''))) == 3:
            st.info(
                f'ISO3 must have 3 letters; using {profile["iso3"]} from the {google_country} profile for World Bank data.'
            )
            iso3 = profile['iso3']
        else:
            st.error('ISO3 must have 3 letters (e.g. MAR, DZA, IDN); World Bank indicators will fail otherwise.')
    n1, n2 = st.columns([1, 3])
    news_country = n1.text_input('News edition country', str(profile.get('news_country') or google_country)).upper()
    n2.caption(
        'Google News edition used for searches (gl/ceid). Keep the country itself; if it returns few articles, try a neighbouring edition (e.g. FR for Maghreb countries) - queries still use local place names.'
    )
    profile['news_country'] = news_country
    st.caption(
        f'Market settings: global defaults + {" + ".join(profile["layers"])}. News languages: {", ".join(profile["news_editions"])}.'
        + (
            ''
            if profile.get('has_saved_settings')
            else ' No saved settings for this market yet: confirm the choices below and click "Remember these choices".'
        )
    )
    with st.expander(
        'Market onboarding: news coverage test, GeoNames place names', expanded=not profile.get('has_saved_settings')
    ):
        ft = profile.get('format_terms', {})
        o1, o2, o3 = st.columns(3)
        o1.metric('News languages', ', '.join(profile['news_editions']))
        o2.metric('Country names', len(profile.get('country_aliases', [])))
        o3.metric('GeoNames aliases', len(profile.get('geonames_aliases', {})))
        st.caption(
            'Recommended once per market: GeoNames (step 2) adds Arabic / French / English spellings of the Masterframe places, so searches in each language use local place names.'
        )
        if ft:
            st.dataframe(
                pd.DataFrame(
                    [
                        {'format': k, **{l: ', '.join(w[:6]) for l, w in v.items() if l in profile['news_editions']}}
                        for k, v in sorted(ft.items())
                    ]
                ).fillna(''),
                use_container_width=True,
                hide_index=True,
                height=220,
            )
        st.markdown(
            '**1. Test news coverage** (free Google News RSS, cached; about 2 queries per language and edition)'
        )
        eds = candidate_editions(profile)
        pick_eds = st.multiselect(
            'Language x edition to test', [f'{l}-{c}' for l, c in eds], default=[f'{l}-{c}' for l, c in eds][:8]
        )
        if st.button('Run coverage test'):
            bar = st.progress(0.0)
            st.session_state.probe = coverage_probe(
                profile, GoogleRssProvider(), [tuple(x.split('-', 1)) for x in pick_eds], progress=bar.progress
            )
        pr = st.session_state.get('probe')
        if pr is not None and not pr.empty:
            st.dataframe(pr, use_container_width=True, hide_index=True)
            langs, ed = recommend(pr)
            if langs:
                st.success(f'Recommended: languages {", ".join(langs)} on the {ed} edition.')
                if st.button(f'Save as the news languages for {country_name}'):
                    path = save_market(google_country, {'news_editions': langs, 'news_country': ed})
                    st.success(f'Saved to data/profiles/{path.name} on this machine. Reselect the market to reload.')
            else:
                st.warning(
                    'No edition returned at least 5 results. Keep the defaults and rely on SerpApi, or try a neighbouring edition.'
                )
        st.markdown(
            '**2. GeoNames place names** (CC BY 4.0): adds Arabic/French/English spellings of Masterframe places as aliases'
        )
        g1, g2 = st.columns(2)
        gz = g2.file_uploader(
            f'or upload {google_country}.zip from download.geonames.org/export/dump',
            type=['zip', 'txt'],
            key='geonames_up',
        )
        gfp = (gz.name, gz.size, google_country) if gz is not None else None
        if g1.button(f'Download GeoNames {google_country}') or (gfp and st.session_state.get('geonames_fp') != gfp):
            st.session_state.geonames_fp = gfp
            try:
                raw = gz.getvalue() if gz is not None else geonames_download(google_country, build_session())
                al = parse_geonames(raw, google_country, profile['news_editions'])
                path = geonames_save(google_country, al)
                st.success(
                    f'{len(al):,} places with alternate names saved to {path.name}. Rebuild the knowledge base to use them.'
                )
            except Exception as e:
                st.error(
                    f'GeoNames failed: {e}. If the network blocks it, download the zip in a browser and upload it here.'
                )
    up = st.file_uploader(
        'Masterframe',
        type=['xlsx', 'xls', 'csv', 'parquet'],
        help='Large workbooks load faster as Parquet: python tools/prepare_masterframe.py <file>',
    )
    if up:
        sheets = sheet_names(up)
        mf_sheet = (
            st.selectbox('Sheet', sheets, index=0, help='Biggest sheet first. The header row is found automatically.')
            if len(sheets) > 1
            else (sheets[0] if sheets else None)
        )
        fp = (up.name, up.size, google_country, mf_sheet)
        if st.session_state.master_fp != fp:
            try:
                df = read_uploaded(up, 200000, sheet=mf_sheet)
                st.session_state.master = df
                st.session_state.profile = profile_dataframe(df)
                st.session_state.master_fp = fp
                st.session_state.gazetteer = pd.DataFrame()
            except Exception as e:
                st.error(str(e))
    if st.session_state.profile is not None:
        st.dataframe(st.session_state.profile, use_container_width=True)
        master = st.session_state.master
        roles0 = detect_roles(master, profile)
        with st.expander(
            'Knowledge-base preprocessing: column roles and geography levels', expanded=st.session_state.gazetteer.empty
        ):
            st.caption(
                'Detected automatically from the column names and values; confirm or change. Client columns are never searched or shown as geography.'
            )
            allc = [str(c) for c in master.columns]
            r1, r2 = st.columns(2)
            client = r1.multiselect(
                'Client / confidential columns (never searched)',
                allc,
                default=[c for c in roles0['client'] if c in allc],
                help='Found from client tags in the names (e.g. "...(CCI)", JTI, BAT) and words like custom/client. Add or remove columns.',
            )
            ignored = r2.multiselect(
                'Notes / check columns to ignore',
                allc,
                default=[c for c in roles0['ignored'] if c in allc and c not in client],
                help='Comments, checks, wave flags and similar: never used as geography.',
            )
            prof_cols = {
                **profile,
                'client_columns': client,
                'not_client_columns': [c for c in roles0['client'] if c not in client],
                'ignore_columns': ignored,
                'not_ignore_columns': [c for c in roles0['ignored'] if c not in ignored],
            }
            roles = detect_roles(master, prof_cols)
            s1, s2 = st.columns(2)
            if roles['scope']:
                keep = (
                    float((master[roles['scope']].astype(str) == str(roles['scope_value'])).mean())
                    if roles['scope_value'] is not None
                    else 1.0
                )
                use_scope = s1.checkbox(
                    f'Keep only rows where {roles["scope"]} = {roles["scope_value"]} ({keep:.0%} of rows)',
                    value=keep >= 0.5 and profile.get('scope_column', 'x') != '',
                    help='Off by default when the filter would drop more than half of the frame (it may mark a survey scope, not the universe).',
                )
                if not use_scope:
                    roles['scope'] = None
            num_cols = [c for c in allc if pd.api.types.is_numeric_dtype(master[c])]
            w_opts = ['(none)'] + num_cols
            w_pick = s2.selectbox(
                'Store-count / weight column (ranks places)',
                w_opts,
                index=w_opts.index(roles['weight']) if roles['weight'] in w_opts else 0,
            )
            roles['weight'] = None if w_pick == '(none)' else w_pick
            role_rows = [
                {'role': k, 'column(s)': ', '.join(v) if isinstance(v, list) else (v or '')}
                for k, v in roles.items()
                if k not in ('text', 'unit_hint')
            ]
            st.dataframe(pd.DataFrame(role_rows), hide_index=True, use_container_width=True)
            text_cols = roles['text']
            if text_cols:
                guess = infer_levels(master, roles)
                u1, u2 = st.columns([1, 3])
                unit = u1.selectbox(
                    'Reporting unit (roll-up target)',
                    text_cols,
                    index=text_cols.index(guess['unit']) if guess['unit'] in text_cols else 0,
                )
                inferred = infer_levels(master, roles, unit=unit)
                chosen = u2.multiselect(
                    'Geography levels, coarse to fine', [c for c in text_cols if c != unit], default=inferred['levels']
                )
                for col, why in inferred['excluded'].items():
                    st.caption(f'Not used: {col} - {why}')
                inferred['levels'] = sorted(chosen, key=lambda c: inferred['cardinality'].get(c, 0))
                plan = level_plan(master, roles, inferred)
                st.caption(
                    'Plan: ' + ' > '.join(f'{lbl}={col}{"" if srch else " (tag only)"}' for lbl, col, srch in plan)
                )
                sfx = detect_admin_suffixes(master, [c for _, c, _ in plan])
                sfx_opts = list(dict.fromkeys([*profile.get('admin_suffixes', []), *[x for x, _, _ in sfx]]))
                sfx_pick = st.multiselect(
                    'Admin words to strip from the end of place names',
                    sfx_opts,
                    default=[
                        x for x in sfx_opts if x in profile.get('admin_suffixes', []) or x in {y for y, _, _ in sfx}
                    ],
                    help='Found automatically: words ending many names of a column ("Fakous Center", "Matzikama NU"). Remove any that belong to real names ("Nasr City").',
                )
                if sfx:
                    st.caption('Detected: ' + '; '.join(f'"{x}" ends {sh:.0%} of {col}' for x, sh, col in sfx[:8]))
                build_prof = {**prof_cols, 'admin_suffixes': sfx_pick}
                b1, b2 = st.columns([1, 1])
                if b1.button('Build geography knowledge base') or st.session_state.gazetteer.empty:
                    st.session_state.gazetteer = build_gazetteer(master, build_prof, plan=plan, roles=roles)
                if b2.button(f'Remember these choices for {country_name}'):
                    path = save_market(
                        google_country,
                        {
                            'unit_column': [unit],
                            'client_columns': client,
                            'not_client_columns': prof_cols['not_client_columns'],
                            'ignore_columns': ignored,
                            'not_ignore_columns': prof_cols['not_ignore_columns'],
                            'scope_column': roles['scope'] or '',
                            'weight_column': roles['weight'] or '',
                            'admin_suffixes': sfx_pick,
                        },
                    )
                    st.success(
                        f'Saved to data/profiles/{path.name} on this machine; used the next time you load a {country_name} Masterframe.'
                    )
            gz = st.session_state.gazetteer
            if not gz.empty:
                st.dataframe(
                    gz.pivot_table(index='unit', columns='level', values='place', aggfunc='count', fill_value=0),
                    use_container_width=True,
                )
                st.caption(
                    f'{len(gz)} places; {int(gz.searchable.sum())} searchable, {int(gz.taggable.sum())} used for tagging, {int(gz.internal.sum())} internal labels, {int(gz.composite.sum())} composite labels, {int(gz.ambiguous.sum())} ambiguous names.'
                )
                show = gz[
                    [
                        'place',
                        'level',
                        'source_column',
                        'unit',
                        'urbanity',
                        'store_count',
                        'psu_count',
                        'aliases',
                        'searchable',
                        'taggable',
                        'internal',
                        'composite',
                        'ambiguous',
                    ]
                ].copy()
                show['aliases'] = show['aliases'].map(lambda a: ', '.join(a))
                full = st.checkbox(f'Show all {len(show)} places (slower)', False)
                st.dataframe(show if full else show.head(300), use_container_width=True, hide_index=True)
                st.download_button(
                    'Download gazetteer CSV', show.to_csv(index=False).encode('utf-8-sig'), 'gazetteer.csv', 'text/csv'
                )
with tabs[1]:
    src_opts = ['Upload definitions file', 'Extract from Masterframe', 'Manual entry']
    source = st.radio('Shoptype source', src_opts, horizontal=True)
    if source == 'Upload definitions file':
        f = st.file_uploader(
            'Outlet definitions (any layout: .xlsx, .xls, .csv, .docx, .pptx)',
            type=['xlsx', 'xls', 'csv', 'docx', 'pptx'],
            help='Finds the outlet-type and definition columns (or "Name: definition" paragraphs, or one slide per outlet, or a workbook embedded in a deck) and matches OTYPE codes from a code sheet when there is one.',
        )
        if f and st.session_state.get('defs_fp') != (f.name, f.size):
            try:
                defs_in, unmatched = convert_upload(f)
            except Exception as e:
                defs_in, unmatched = pd.DataFrame(), pd.DataFrame()
                st.error(f'Could not read the file: {e}')
            st.session_state.defs_fp = (f.name, f.size)
            st.session_state.defs_notes = defs_in
            st.session_state.defs_unmatched = unmatched
            if len(defs_in) >= 1:
                st.session_state.shoptypes = defs_in[['OTYPE', 'OTYPE_NM', 'DEFINITION']].reset_index(drop=True)
            else:
                st.warning('No outlet types found automatically. Map the columns below.')
        dn = st.session_state.get('defs_notes')
        if f and dn is not None and not dn.empty:
            st.caption(
                f'{len(dn)} outlet types read; {int((dn.OTYPE.astype(str) != "").sum())} with codes. Fill missing codes in the table below if needed.'
            )
            notes = dn[dn.NOTE.astype(str) != '']
            if not notes.empty:
                with st.expander(
                    f'{len(notes)} notes from reading the file (missing codes, duplicates, unmatched names)'
                ):
                    st.dataframe(
                        notes[['OTYPE', 'OTYPE_NM', 'NOTE', 'SOURCE']], hide_index=True, use_container_width=True
                    )
        if f and (dn is None or dn.empty) and f.name.lower().endswith(('.xlsx', '.xls', '.csv')):
            x = read_uploaded(f)
            cols = list(x.columns)
            code = st.selectbox('OTYPE code', cols)
            name = st.selectbox('OTYPE name', cols, index=min(1, len(cols) - 1))
            definition = st.selectbox('Definition', cols, index=min(2, len(cols) - 1))
            if st.button('Map OTYPE file'):
                st.session_state.shoptypes = (
                    x[[code, name, definition]]
                    .rename(columns={code: 'OTYPE', name: 'OTYPE_NM', definition: 'DEFINITION'})
                    .drop_duplicates()
                )
    if (
        source == 'Extract from Masterframe'
        and st.session_state.master is not None
        and not (st.session_state.profile.suggested_role == 'Possible OTYPE').any()
    ):
        st.info(
            'This Masterframe has no OTYPE column (it is a PSU-level frame). Use "Upload OTYPE workbook" with the outlet definition file.'
        )
    if source == 'Extract from Masterframe' and st.session_state.master is not None:
        cols = list(st.session_state.master.columns)
        code = st.selectbox('Code column', cols)
        name = st.selectbox('Name column', cols, index=min(1, len(cols) - 1))
        if st.button('Extract OTYPEs'):
            x = (
                st.session_state.master[[code, name]]
                .dropna()
                .drop_duplicates()
                .rename(columns={code: 'OTYPE', name: 'OTYPE_NM'})
            )
            x['DEFINITION'] = ''
            st.session_state.shoptypes = x
    elif source == 'Manual entry':
        n = st.number_input('Number of shoptypes', 1, 100, 3)
        if st.button('Create rows'):
            st.session_state.shoptypes = pd.DataFrame({'OTYPE': [''] * n, 'OTYPE_NM': [''] * n, 'DEFINITION': [''] * n})
    if not st.session_state.shoptypes.empty:
        st.session_state.shoptypes = st.data_editor(
            st.session_state.shoptypes, num_rows='dynamic', use_container_width=True
        )
        codes = st.session_state.shoptypes.dropna(subset=['OTYPE']).astype({'OTYPE': str})
        dup = codes[codes.duplicated('OTYPE', keep=False)]
        if not dup.empty:
            st.warning(
                'Duplicate OTYPE codes with different rows: '
                + ', '.join(sorted(set(dup.OTYPE)))
                + '. Check the definitions file (e.g. a fast-food row reusing a restaurant code).'
            )
        bm_def = build_brand_map(st.session_state.shoptypes, st.session_state.profile_cfg, use_pack=False)
        bm = build_brand_map(st.session_state.shoptypes, st.session_state.profile_cfg)
        if bm_def:
            st.caption(
                'Chains read from definitions (used as format context): '
                + '; '.join(f'{k} -> {v}' for k, v in bm_def.items())
            )
        extra = {k: v for k, v in bm.items() if k not in bm_def}
        if extra:
            with st.expander(f'Other chains known for these formats: {len(extra)} names', expanded=False):
                st.dataframe(
                    pd.DataFrame(
                        [{'chain': k, 'OTYPE(s)': ', '.join(brand_otypes(v))} for k, v in sorted(extra.items())]
                    ),
                    use_container_width=True,
                    hide_index=True,
                )
        st.session_state.outlet_kb = build_outlet_kb(st.session_state.shoptypes, st.session_state.profile_cfg)
        if not st.session_state.outlet_kb.empty:
            with st.expander('Outlet / channel knowledge base (from definitions)', expanded=False):
                kbv = st.session_state.outlet_kb.copy()
                kbv['brands'] = kbv['brands'].map(lambda a: ', '.join(a))
                kbv['pack_brands'] = kbv['pack_brands'].map(lambda a: ', '.join(a))
                kbv['terms'] = kbv['terms'].map(lambda d: ' | '.join(f'{k}: {", ".join(v)}' for k, v in d.items()))
                st.dataframe(kbv, use_container_width=True, hide_index=True)
with tabs[2]:
    p = st.selectbox('Period type', ['Year', 'Quarter', 'Month', 'Month range'])
    y = int(st.number_input('Year', 2010, 2100, date.today().year))
    if p == 'Year':
        start, end = year_period(y)
    elif p == 'Quarter':
        start, end = quarter_period(y, st.selectbox('Quarter', [1, 2, 3, 4]))
    elif p == 'Month':
        start, end = month_period(y, st.selectbox('Month', range(1, 13)))
    else:
        start, end = month_range(
            y, st.selectbox('Start month', range(1, 13)), y, st.selectbox('End month', range(1, 13), index=11)
        )
    st.session_state.period = (start, end)
    qsource = st.radio(
        'Query source', ['Knowledge base (Masterframe + definitions)', 'Manual geography'], horizontal=True
    )
    names = (
        st.session_state.shoptypes.get('OTYPE_NM', pd.Series(dtype=str))
        .dropna()
        .astype(str)
        .str.strip()
        .drop_duplicates()
        .tolist()
    )
    if qsource.startswith('Knowledge'):
        gz = st.session_state.gazetteer
        okb = st.session_state.outlet_kb
        if gz.empty or okb.empty:
            st.info('Build the geography knowledge base in tab 1 and load the OTYPE definitions in tab 2 first.')
        else:
            k1, k2 = st.columns(2)
            mbd_opts = sorted(gz.unit.unique())
            kb_mbds = k1.multiselect('Reporting units to validate', mbd_opts, default=mbd_opts[:1])
            kb_otypes = k2.multiselect(
                'Outlet types', names, default=[n for n in names if n in ('Hypermarket', 'Supermarket')] or names[:1]
            )
            k3, k4, k5 = st.columns(3)
            kb_fams = k3.multiselect(
                'Query families',
                FAMILIES,
                default=['format', 'brand', 'channel', 'unit_broad'],
                help=' | '.join(f'{k}: {v}' for k, v in FAMILY_HELP.items()),
            )
            eds = st.session_state.profile_cfg.get('news_editions', ['en'])
            kb_langs = k4.multiselect('Languages (news editions)', list(dict.fromkeys(eds + ['en'])), default=eds)
            lvl_opts = [l for l in gz.sort_values('level_no').level.unique()]
            kb_levels = k5.multiselect(
                'Place levels in queries', lvl_opts, default=[l for l in lvl_opts if gz[gz.level == l].searchable.any()]
            )
            k6, k7 = st.columns(2)
            ppq = k6.slider('Places per query', 2, 8, 5)
            groups = k7.slider('Place groups per unit (more = more towns searched)', 1, 15, 4)
            if st.button('Generate knowledge-base queries'):
                st.session_state.queries = build_kb_queries(
                    gz,
                    okb,
                    kb_mbds,
                    kb_otypes,
                    start,
                    end,
                    st.session_state.profile_cfg,
                    families=tuple(kb_fams),
                    languages=tuple(kb_langs),
                    levels=tuple(kb_levels),
                    places_per_query=ppq,
                    max_groups_per_unit=groups,
                )
            if not st.session_state.queries.empty and 'unit' in st.session_state.queries:
                qq = st.session_state.queries
                st.caption(
                    f'{len(qq)} queries ({int(qq.enabled.sum())} enabled). RSS is free; with SerpApi each enabled query costs one search.'
                )
                st.dataframe(
                    qq.groupby(['unit', 'language', 'family']).size().rename('queries').reset_index(),
                    hide_index=True,
                    use_container_width=True,
                )
    else:
        geo = st.text_input('Geography', 'Casablanca')
        selected = st.multiselect('Shoptypes', names, default=names[:1])
    if qsource == 'Manual geography' and st.button('Generate queries'):
        rows = []
        for n in selected:
            m = st.session_state.shoptypes[st.session_state.shoptypes['OTYPE_NM'].astype(str) == n]
            d = '' if m.empty else str(m.iloc[0].get('DEFINITION', ''))
            rows += [
                {'OTYPE_NM': n, 'geography': geo, **q} for q in generate_queries(n, d, geo, start, end, country_name)
            ]
        st.session_state.queries = merge_same_queries(pd.DataFrame(rows), keys=('query',))
    if not st.session_state.queries.empty:
        if st.session_state.queries.get('OTYPE_NM', pd.Series(dtype=str)).astype(str).str.contains(' \\| ').any():
            st.caption(
                'Rows listing several outlet types (e.g. "Large Groceries | Small Groceries") share the same search words: '
                'the search runs once and its results count for each of those outlet types. News rarely states a '
                "store's size band, so size is checked from the definitions, not the search words."
            )
        st.session_state.queries = st.data_editor(
            st.session_state.queries, num_rows='dynamic', use_container_width=True
        )
with tabs[3]:
    mode = st.selectbox(
        'Provider',
        [
            'rss',
            'serpapi',
            'hybrid',
            'tavily',
            'compare (rss + serpapi + tavily)',
        ],
        help="compare runs every enabled query through each source, so 'What each source contributed' shows what "
        'each one adds. Paid calls stop at the per-run limits below.',
    )
    compare = mode.startswith('compare')

    # Google News editions available per country (first = default).
    valid_langs = st.session_state.profile_cfg.get('news_editions', ['en'])
    lang_options = valid_langs + [x for x in ['fr', 'ar', 'en'] if x not in valid_langs]
    lang = st.selectbox(
        'Language',
        lang_options,
        index=0,
        help='Google News only has some language editions per country; the list comes from the country profile.',
    )
    news_gl = str(st.session_state.profile_cfg.get('news_country') or google_country).upper()
    locale = f'{lang}-{news_gl}'
    st.caption(f'Locale used: {locale}')
    if lang not in valid_langs:
        st.warning(
            f"Google News has no '{lang}' edition for {google_country.upper()}; "
            f'this run will likely return 0 articles. Use {" or ".join(valid_langs)}, or run the news coverage test in tab 1 and save the languages that work.'
        )

    max_serp = int(
        st.number_input(
            'Max SerpApi calls',
            0,
            20,
            int(
                os.getenv(
                    'SERPAPI_MAX_CALLS_PER_RUN',
                    '2',
                )
            ),
        )
    )

    max_tav = (
        int(
            st.number_input(
                'Max Tavily calls',
                0,
                200,
                int(os.getenv('TAVILY_MAX_CALLS_PER_RUN', '10')),
                help=f'1 credit per call. Used this month: {provider_used("tavily")} of '
                f'{os.getenv("TAVILY_MONTHLY_BUDGET", "900")} (TAVILY_MONTHLY_BUDGET).',
            )
        )
        if mode in ('tavily',) or mode.startswith('compare')
        else 0
    )

    use_provider_date_filter = st.checkbox(
        'Use selected period in provider query',
        value=True,
        help=(
            'Uses query_with_dates for provider retrieval. Disable only when investigating broader historical context.'
        ),
    )

    auto_split = st.checkbox(
        'Auto-split saturated RSS queries by quarter',
        value=True,
        help='Google News RSS returns at most ~100 items per query; a query that hits the cap is re-run per quarter (free).',
    )

    if not st.session_state.queries.empty:
        n_enabled = int(
            st.session_state.queries.get('enabled', pd.Series([True] * len(st.session_state.queries)))
            .fillna(False)
            .astype(bool)
            .sum()
        )
        per_q = float(os.getenv('RSS_MIN_INTERVAL_SECONDS', '1.5')) + 1.0
        st.caption(
            f'{n_enabled} enabled queries: about {n_enabled * per_q / 60:.1f}-{n_enabled * (per_q + 1.5) / 60:.1f} min on first run '
            f'(Google News is queried about once every {per_q - 1:.1f}s to avoid being blocked). Repeated queries within '
            f'{os.getenv("CACHE_TTL_HOURS", "24")}h come from cache instantly.'
        )

    run = st.button(
        'Run enabled queries',
        type='primary',
    )

    if not st.session_state.queries.empty and 'query_with_dates' in st.session_state.queries:
        p_start, p_end = st.session_state.period
        expected = f'after:{p_start.isoformat()}'
        stale = ~st.session_state.queries['query_with_dates'].astype(str).str.contains(expected, regex=False)
        if stale.any():
            st.warning(
                f'Queries were generated for a different period than the one selected in tab 3 '
                f"({p_start} to {p_end}). Click 'Generate queries' again before running."
            )

    if run and not st.session_state.queries.empty:
        rss = GoogleRssProvider()

        serp = None
        tav = None
        try:
            if mode in ('serpapi', 'hybrid') or compare:
                serp = SerpApiProvider()
        except ValueError as e:
            st.warning(f'SerpApi skipped: {e}')
        try:
            if mode == 'tavily' or compare:
                tav = TavilyProvider()
        except ValueError as e:
            st.warning(f'Tavily skipped: {e}')
        tav_calls = 0

        all_articles = []
        errors = []
        calls = 0

        enabled_queries = st.session_state.queries[st.session_state.queries.enabled.fillna(False)].drop_duplicates(
            'query'
        )

        execution_queries = (
            build_execution_plan(
                enabled_queries,
                max_serp,
            )
            if mode == 'serpapi'
            else enabled_queries
        )

        diagnostics = []
        brand_map = build_brand_map(st.session_state.shoptypes, st.session_state.profile_cfg)
        gz = st.session_state.gazetteer
        prof = st.session_state.profile_cfg
        pidx = place_index(gz, prof) if not gz.empty else None
        okb = st.session_state.outlet_kb
        aliases = tuple(country_aliases(country_name, prof))
        p_start, p_end = st.session_state.period
        eval_ctx = {
            'profile': prof,
            'country': country_name,
            'aliases': aliases,
            'brand_map': brand_map,
            'outlet_kb': okb,
            'place_idx': pidx,
            'start': p_start,
            'end': p_end,
        }

        n_total = len(execution_queries)
        progress = st.progress(0.0, text=f'Running {n_total} queries...')
        t_start = time.monotonic()
        n_cached = 0
        for i_q, (_, r) in enumerate(execution_queries.iterrows(), start=1):
            query_text = str(r.get('query_with_dates' if use_provider_date_filter else 'query', r['query'])).strip()
            row_lang = str(r.get('language') or lang) if pd.notna(r.get('language', None)) else lang
            row_locale = f'{row_lang}-{news_gl}'
            found, provider_note, parts = [], '', 1
            try:
                if mode in ('rss', 'hybrid') or compare:
                    got = rss.search(query_text, news_gl, row_lang, row_locale)
                    if auto_split and use_provider_date_filter and len(got) >= 90:
                        # Google News RSS caps results (~100): re-run the query per quarter.
                        subs = split_dated_query(query_text, p_start, p_end, 4)
                        parts = len(subs)
                        got = [a for sq in subs for a in rss.search(sq, news_gl, row_lang, row_locale)]
                    found += got
                need_serpapi = (
                    mode == 'serpapi'
                    or compare
                    or (mode == 'hybrid' and len(found) < int(os.getenv('RSS_MIN_RESULTS', '3')))
                )
                if need_serpapi and serp is not None and calls < max_serp:
                    calls += 1
                    found += serp.search(query_text, news_gl, row_lang)
                    provider_note = serp.last_note
                    if serp.from_cache:
                        calls -= 1  # answered from cache: no credit used
            except Exception as error:
                errors.append(f'{type(error).__name__}: {error}')
            if tav is not None and tav_calls < max_tav:
                try:
                    tav_calls += 1
                    found += tav.search(
                        str(r['query']),
                        news_gl,
                        row_lang,
                        p_start if use_provider_date_filter else None,
                        p_end if use_provider_date_filter else None,
                    )
                    provider_note = (provider_note + '; ' if provider_note else '') + f'tavily: {tav.last_note or "ok"}'
                    if tav.from_cache:
                        tav_calls -= 1
                except Exception as error:
                    errors.append(f'Tavily - {type(error).__name__}: {error}')

            diagnostics.append(
                {
                    'otype': r['OTYPE_NM'],
                    'family': r['family'],
                    'unit': r.get('unit', ''),
                    'language': row_lang,
                    'query': query_text,
                    'date_filter_used': use_provider_date_filter,
                    'provider_mode': mode,
                    'split_parts': parts,
                    'raw_articles_returned': len(found),
                    'provider_note': provider_note,
                    'cached': bool(getattr(rss, 'from_cache', False))
                    if (mode in ('rss', 'hybrid') or compare)
                    else bool(getattr(tav if mode == 'tavily' else serp, 'from_cache', False)),
                }
            )
            n_cached += int(diagnostics[-1]['cached'])
            elapsed = time.monotonic() - t_start
            eta = elapsed / i_q * (n_total - i_q)
            progress.progress(
                i_q / n_total,
                text=f'Query {i_q}/{n_total} - {elapsed:.0f}s elapsed, about {eta:.0f}s left ({n_cached} from cache)',
            )

            all_articles += evaluate(found, r, query_text, eval_ctx)
        # ---- Consolidated results pipeline (single pass) ----
        deduped = deduplicate(all_articles)
        st.session_state.articles = assign_stories(articles_to_frame(deduped))
        st.session_state.errors = list(dict.fromkeys(errors))
        st.session_state.serp_calls = calls
        st.session_state.tav_calls = tav_calls
        st.session_state.query_diagnostics = pd.DataFrame(diagnostics)
        st.session_state.retrieval_stats = retrieval_stats(st.session_state.articles, len(all_articles))

    m1, m2 = st.columns(2)
    m1.metric('SerpApi calls this run', st.session_state.serp_calls)
    m2.metric('Tavily calls this run', st.session_state.get('tav_calls', 0))
    stats = st.session_state.retrieval_stats
    if stats:
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric('Raw retrieved', stats['raw_retrieved'])
        c2.metric('After deduplication', stats['after_deduplication'])
        c3.metric('Inside period', stats['inside_period'])
        c4.metric('Outside period', stats['outside_period'])
        c5.metric('Date unknown', stats['date_unknown'])
        d1, d2, d3, d4, d5 = st.columns(5)
        d1.metric('Strong', stats['strong'])
        d2.metric('Moderate', stats['moderate'])
        d3.metric('Review', stats['review'])
        d4.metric('Excluded', stats['exclude'])
        d5.metric('include_default = True', stats.get('include_default', 0))
        arts_ = st.session_state.articles
        if 'story_id' in arts_ and not arts_.empty:
            shown_ = arts_[arts_.include_default.fillna(False).astype(bool)]
            st.caption(
                f'Distinct stories among include_default articles: {shown_.story_id.nunique()} '
                f'(the same event reported by several outlets counts once).'
            )
        contrib = provider_contribution(st.session_state.articles, st.session_state.get('ai_claims'))
        if not contrib.empty:
            with st.expander('What each source contributed (STRONG/MODERATE stories, include_default)', expanded=True):
                st.caption(
                    '"Only this source" = stories no other source found. Use it to decide whether paid sources '
                    'add evidence beyond the free RSS feed. AI Mode counts SUPPORTED claims (see the AI Mode check below).'
                )
                price = {
                    'Google News RSS (free)': 0.0,
                    'SerpApi Google News': float(os.getenv('SERPAPI_PRICE_PER_CALL', '0.015')),
                    'Tavily (news)': float(os.getenv('TAVILY_PRICE_PER_CALL', '0.0075')),
                }
                calls_by = {
                    'Google News RSS (free)': 0,
                    'SerpApi Google News': st.session_state.serp_calls,
                    'Tavily (news)': st.session_state.get('tav_calls', 0),
                }
                contrib = contrib.copy()
                contrib['paid_calls_this_run'] = contrib.source.map(calls_by)
                contrib['usd_at_paid_plan'] = (
                    contrib.paid_calls_this_run.fillna(0) * contrib.source.map(price).fillna(0)
                ).round(3)
                contrib['usd_per_story'] = (
                    contrib.usd_at_paid_plan
                    / contrib.strong_moderate_stories.where(contrib.strong_moderate_stories > 0)
                ).round(3)
                st.dataframe(contrib, use_container_width=True, hide_index=True)
                st.caption(
                    'Cost uses paid-plan prices (SERPAPI_PRICE_PER_CALL, TAVILY_PRICE_PER_CALL in .env), so the '
                    'budget proposal shows what the same run would cost after the free credits. Cached calls are not counted.'
                )
                st.download_button(
                    'Download source comparison CSV',
                    contrib.to_csv(index=False).encode('utf-8-sig'),
                    'source_comparison.csv',
                    'text/csv',
                )

    if not st.session_state.query_diagnostics.empty:
        with st.expander('Query execution diagnostics', expanded=True):
            st.dataframe(st.session_state.query_diagnostics, use_container_width=True)

    for e in st.session_state.errors:
        st.warning(e)

    if not st.session_state.articles.empty:
        with st.expander('Reason counts (country / geography / OTYPE / period)', expanded=False):
            st.dataframe(reason_counts(st.session_state.articles), use_container_width=True, hide_index=True)
        arts = st.session_state.articles
        if 'mbd_rollup' in arts and (arts.mbd_rollup.astype(str) != '').any():
            with st.expander(
                'Evidence by reporting unit (articles rolled up from towns, communes and blocks)', expanded=True
            ):
                ex = arts.assign(mbd=arts.mbd_rollup.astype(str).str.split(', ')).explode('mbd')
                ex = ex[ex.mbd.astype(str) != '']
                st.caption('Counts are distinct stories (an event covered by several outlets counts once).')
                st.dataframe(
                    ex.pivot_table(
                        index='mbd',
                        columns='evidence_strength',
                        values='story_id' if 'story_id' in ex else 'title',
                        aggfunc='nunique',
                        fill_value=0,
                    ).reindex(columns=[c for c in STRENGTHS if c in set(ex.evidence_strength)]),
                    use_container_width=True,
                )

        f1, f2 = st.columns([1, 2])
        show_context = f1.checkbox('Include outside-period and unknown-date context', False)
        strength = f2.multiselect('Evidence strength', STRENGTHS, default=DEFAULT_STRENGTHS)
        st.caption(SCORE_BAND_CAPTION)

        out = prepare_display(st.session_state.articles, strength, show_context)
        if out.empty:
            st.info(no_results_message(stats, strength, show_context))
        else:
            st.caption(f'Showing {len(out)} of {len(st.session_state.articles)} retained articles.')
            st.dataframe(
                out,
                use_container_width=True,
                hide_index=True,
                column_config={
                    'url': st.column_config.LinkColumn('url'),
                    'score': st.column_config.NumberColumn('score', format='%.2f'),
                },
            )
            st.download_button(
                'Download evidence CSV', out.to_csv(index=False).encode('utf-8-sig'), 'evidence.csv', 'text/csv'
            )
    elif stats:
        st.info(no_results_message(stats, DEFAULT_STRENGTHS, False))

    st.divider()
    st.subheader('AI Mode check (SerpApi Google AI Mode: 1 credit per prompt)')
    with st.container():
        st.caption(
            'Asks Google AI Mode a neutral question per reporting unit x outlet type, then keeps only claims that pass '
            'the checks: a link Google returned, the same country/place/outlet/store-event rules as news, a date '
            'inside the period, store counts found in the source, the place inside the unit. Only public place '
            'names and outlet words are sent; never client columns, store rows or NUE figures.'
        )
        qdf = st.session_state.queries
        if qdf.empty or 'unit' not in qdf:
            st.info('Generate knowledge-base queries in tab 3 first (they define the units and outlet types).')
        else:
            prof = st.session_state.profile_cfg
            units_ai = sorted({u.strip() for v in qdf.unit.dropna().astype(str) for u in v.split(',') if u.strip()})
            otypes_ai = sorted(
                {o for o in qdf.OTYPE_NM.dropna().astype(str) if not o.startswith('Channel: ') and o != 'Structural'}
            )
            a1, a2, a3 = st.columns(3)
            sel_units = a1.multiselect('Reporting units', units_ai, default=units_ai[:1], key='ai_units')
            sel_otypes = a2.multiselect('Outlet types', otypes_ai, default=otypes_ai[:1], key='ai_otypes')
            sel_langs = a3.multiselect(
                'Answer languages (hl)',
                prof.get('news_editions', ['en']),
                default=prof.get('news_editions', ['en'])[:1],
                key='ai_langs',
            )
            planned = len(sel_units) * len(sel_otypes) * len(sel_langs)
            max_ai = int(
                st.number_input('Max AI Mode prompts this run (hard stop)', 0, 50, min(planned, 4), key='ai_max')
            )
            led = status()
            st.caption(
                f'Planned prompts: {planned} (cached prompts are free). SerpApi ledger this month: '
                f'{led["serpapi_attempted_calls"]} of {os.getenv("SERPAPI_MONTHLY_BUDGET", "225")} '
                f'({", ".join(f"{k} {v}" for k, v in led.get("by_engine", {}).items()) or "no breakdown yet"}).'
            )
            if st.button('Run AI Mode check', disabled=planned == 0 or max_ai == 0):
                guard = CreditGuard(max_ai)
                ai = AiModeProvider(guard=guard)
                p_start, p_end = st.session_state.period
                gz = st.session_state.gazetteer
                pidx = place_index(gz, prof) if not gz.empty else None
                okb = st.session_state.outlet_kb
                langs_all = list(dict.fromkeys([*prof.get('news_editions', []), 'en']))
                claims_out, answers, notes = [], [], []
                for unit in sel_units:
                    places = search_names(gz, [unit], language='en', profile=prof)[:8] if not gz.empty else []
                    for ot in sel_otypes:
                        terms = terms_for_row(ot, 'format', prof, okb)
                        case = {
                            'country': country_name,
                            'unit': unit,
                            'places': places,
                            'otype': ot,
                            'terms': [t for t in expand_otype_terms([ot], prof, langs_all) if t],
                            'start': p_start.isoformat(),
                            'end': p_end.isoformat(),
                        }
                        ctx = {
                            'profile': prof,
                            'country': country_name,
                            'country_code': google_country,
                            'aliases': tuple(country_aliases(country_name, prof)),
                            'brand_map': build_brand_map(st.session_state.shoptypes, prof),
                            'place_idx': pidx,
                            'terms': terms,
                            'start': p_start,
                            'end': p_end,
                        }
                        prompt = build_prompt(case, prof, langs_all)
                        for lg in sel_langs:
                            try:
                                ans = ai.ask(prompt, str(prof.get('news_country') or google_country), lg)
                            except CreditLimitReached as e:
                                notes.append(str(e))
                                break
                            except Exception as e:
                                notes.append(f'{type(e).__name__}: {e}')
                                continue
                            parsed, abst = parse_claims(ans['text'])
                            for c in verify_claims(parsed, ans['references'], case, ctx, st.session_state.articles):
                                claims_out.append({'unit': unit, 'otype': ot, 'language': lg, **c})
                            answers.append(
                                {
                                    'unit': unit,
                                    'otype': ot,
                                    'language': lg,
                                    'abstained': abst,
                                    'claims': len(parsed),
                                    'references': len(ans['references']),
                                    'from_cache': ans['from_cache'],
                                    'error': ans['error'],
                                    'answer': ans['text'],
                                }
                            )
                st.session_state.ai_claims = claims_out
                st.session_state.ai_answers = answers
                st.session_state.ai_notes = list(dict.fromkeys(notes)) + [
                    f'AI Mode credits used this run: {guard.used}'
                ]
            for n in st.session_state.get('ai_notes', []):
                st.caption(n)
            ans_df = pd.DataFrame(st.session_state.get('ai_answers', []))
            if not ans_df.empty:
                st.dataframe(ans_df.drop(columns=['answer']), use_container_width=True, hide_index=True)
                cl = pd.DataFrame(st.session_state.get('ai_claims', []))
                if cl.empty:
                    st.info('No claims in the expected format. "abstained" = AI Mode answered NO VERIFIED EVENTS.')
                else:
                    show = [
                        'status',
                        'unit',
                        'otype',
                        'date',
                        'event',
                        'outlet',
                        'place',
                        'stores',
                        'direction',
                        'ref_found',
                        'ref_passes',
                        'date_ok',
                        'numbers_ok',
                        'place_ok',
                        'corroborated_by',
                        'reference_title',
                        'reference_link',
                        'language',
                        'line',
                    ]
                    st.dataframe(
                        cl[[c for c in show if c in cl]],
                        use_container_width=True,
                        hide_index=True,
                        column_config={'reference_link': st.column_config.LinkColumn('reference_link')},
                    )
                    st.caption(
                        'SUPPORTED = every check passed. PARTIAL = linked to a real reference but something is not '
                        'confirmed (e.g. no store-event words in the snippet, or a missing number). UNSUPPORTED = no '
                        'matching reference, a date outside the period or contradicted, or a place outside the unit.'
                    )
                    st.download_button(
                        'Download AI claims CSV',
                        cl.to_csv(index=False).encode('utf-8-sig'),
                        'ai_claims.csv',
                        'text/csv',
                    )
                with st.expander('Raw AI Mode answers'):
                    for r in ans_df.itertuples():
                        st.markdown(f'**{r.unit} / {r.otype} / {r.language}**')
                        st.text(r.answer or r.error)
    st.divider()
    st.subheader('LLM evidence review (preview)')
    st.caption(
        'Reads one article per STRONG/MODERATE story with the LLM, checks every extracted field in code '
        '(verbatim quote, place in the unit, date in the period, store count, outlet type, agreement with the '
        'rules), then computes the evidence direction per unit x outlet type. The NIQ change is used only '
        'in the final comparison. Check the key first: python tools/check_llm.py'
    )
    arts_llm = st.session_state.articles
    if arts_llm.empty:
        st.info('Run the news queries above first.')
    else:
        l1, l2, l3 = st.columns(3)
        backend = l1.selectbox('Model', ['Azure (CIS key)', 'Open model via .env (Ergo, Ornith, Qwen: fallback)'])
        n_stories = int(l2.number_input('Stories to review', 1, 200, 20))
        nue_dir = l3.selectbox('NIQ universe change (for the comparison)', ['not set', 'up', 'down', 'none'])
        cfg = LLMConfig.azure() if backend.startswith('Azure') else LLMConfig.fallback()
        missing = cfg.missing()
        if missing:
            st.warning(f'Set {", ".join(missing)} for this model in .env (see .env.example), then restart the app.')
        elif st.button('Run LLM review'):
            prof = st.session_state.profile_cfg
            gz = st.session_state.gazetteer
            p_start, p_end = st.session_state.period
            ctx = {
                'country': country_name,
                'profile': prof,
                'start': p_start,
                'end': p_end,
                'languages': prof.get('news_editions', ['en']),
                'terms_for': lambda o: terms_for_row(o, 'format', prof, st.session_state.outlet_kb)[:8] if o else [],
                'places_for': places_lookup(gz),
                'place_idx': place_index(gz, prof) if not gz.empty else None,
                'allowlist': prof.get('publisher_allowlist', []),
            }
            bar = st.progress(0.0, text='Reviewing stories...')
            budget = TokenBudget.from_env()
            try:
                recs, cells = llm_review(
                    arts_llm,
                    ctx,
                    LLMClient(cfg),
                    max_stories=n_stories,
                    budget=budget,
                    nue=None if nue_dir == 'not set' else {('*', '*'): nue_dir},
                    progress=lambda f: bar.progress(f, text=f'Reviewing stories... {f:.0%}'),
                )
                st.session_state.llm_records, st.session_state.llm_cells = recs, cells
                st.session_state.llm_note = f'Tokens used this run: {budget.used:,} (cap {budget.max_tokens:,}).'
            except Exception as e:
                st.error(f'{type(e).__name__}: {e}')
        if st.session_state.get('llm_note'):
            st.caption(st.session_state.llm_note)
        cells = st.session_state.get('llm_cells')
        if cells is not None and not cells.empty:
            st.markdown('**Evidence direction per unit x outlet type**')
            st.dataframe(cells, use_container_width=True, hide_index=True)
            st.caption(
                'INCREASE / DECREASE needs net >= +/-0.3 and at least 3 counted stories from 2 publishers; '
                'anything else is INCONCLUSIVE. Only COUNTED stories vote.'
            )
        recs = st.session_state.get('llm_records')
        if recs is not None and not recs.empty:
            st.markdown('**Story-level records**')
            st.dataframe(
                recs,
                use_container_width=True,
                hide_index=True,
                column_config={'url': st.column_config.LinkColumn('url')},
            )
            st.download_button(
                'Download LLM review CSV', recs.to_csv(index=False).encode('utf-8-sig'), 'llm_review.csv', 'text/csv'
            )
with tabs[4]:
    sel = st.multiselect('Indicators', list(INDICATORS), default=list(INDICATORS))
    look = int(st.number_input('History years', 2, 20, 8))
    if st.button('Fetch indicators'):
        rows, status_rows = [], []
        wb = WorldBankProvider()
        y0, y1 = st.session_state.period[0].year - look, st.session_state.period[1].year
        for label in sel:
            code = INDICATORS[label]
            try:
                got = wb.fetch(iso3, code, y0, y1)
                for x in got:
                    rows.append({'indicator': label, 'code': code, **x, 'geographic_relevance': 'Country context'})
                status_rows.append(
                    {
                        'indicator': label,
                        'code': code,
                        'years_returned': len(got),
                        'latest_year': got[-1]['year'] if got else '',
                        'status': 'OK' if got else f'No data for {iso3} in {y0}-{y1}',
                    }
                )
            except Exception as error:
                status_rows.append(
                    {
                        'indicator': label,
                        'code': code,
                        'years_returned': 0,
                        'latest_year': '',
                        'status': f'{type(error).__name__}: {error}',
                    }
                )
        st.session_state.wb_rows = pd.DataFrame(rows)
        st.session_state.wb_status = pd.DataFrame(status_rows)
    if 'wb_status' in st.session_state:
        st.dataframe(st.session_state.wb_status, use_container_width=True, hide_index=True)
        if not st.session_state.wb_rows.empty:
            st.caption('percentage_change is in percent (1.04 means +1.04%). Country-level context only.')
            st.dataframe(
                st.session_state.wb_rows,
                use_container_width=True,
                hide_index=True,
                column_config={
                    'percentage_change': st.column_config.NumberColumn('percentage_change (%)', format='%.2f'),
                    'absolute_change': st.column_config.NumberColumn('absolute_change', format='%.2f'),
                },
            )
with tabs[5]:
    st.json(
        {
            'SerpApi configured': bool(os.getenv('SERPAPI_API_KEY')),
            'CA configured': bool(os.getenv('REQUESTS_CA_BUNDLE')),
            'SerpApi usage': status(),
        }
    )
    st.warning('Never use verify=False or commit .env/certificates.')
