"""Feasibility test: RSS vs SerpApi Google News vs SerpApi Google AI Mode, with a hard credit stop.

Run from the repo root, with the venv active:

  python tools/feasibility_test.py --cases tools/feasibility_cases_example.csv --dry-run
  python tools/feasibility_test.py --cases my_cases.csv --credit-limit 150
  python tools/feasibility_test.py --score data/exports/feasibility_<stamp>/labels_template.csv   (after labelling)

Credit safety (nothing is spent past any of these):
  * --credit-limit (default 150) for this run;
  * the live balance from SerpApi's free Account API minus --safety-margin (default 10);
  * SERPAPI_MONTHLY_BUDGET in .env (the shared monthly ledger used by the app too).
  Cached answers (24 h on disk) are free and never touch the limit. Paid calls are paced to the
  plan's hourly throughput (50/hour on the free plan); the script waits rather than fails.

cases CSV columns (one row per reporting unit x outlet type x period):
  case_id, country_iso2, unit, otype, start, end, expected_direction (up / down / none)
  optional: places (';'-separated public place names), masterframe (path), unit_column, definitions (path)
Only public place names and outlet words are sent to search providers - never client columns, store rows
or NUE figures. expected_direction is used only for scoring; it is never put in a prompt.
"""

import argparse
import json
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

from src.core.dedupe import deduplicate  # noqa: E402
from src.core.vocabulary import build_brand_map, country_aliases, expand_otype_terms  # noqa: E402
from src.evidence.ai_claims import build_prompt, parse_claims, verify_claims  # noqa: E402
from src.evidence.evaluation import case_metrics, provider_contribution, summary, score_labels, good_evidence  # noqa: E402
from src.evidence.pipeline import evaluate, terms_for_row  # noqa: E402
from src.evidence.stories import assign_stories  # noqa: E402
from src.evidence.summary import articles_to_frame  # noqa: E402
from src.knowledge.country_profile import load_profile, country_list  # noqa: E402
from src.knowledge.geography import build_gazetteer, place_index  # noqa: E402
from src.knowledge.masterframe_prep import detect_roles, infer_levels, level_plan  # noqa: E402
from src.knowledge.outlets import build_outlet_kb  # noqa: E402
from src.knowledge.query_builder import build_kb_queries  # noqa: E402
from src.storage import cache  # noqa: E402
from src.storage.credits import CreditGuard, CreditLimitReached, account_status  # noqa: E402

FAMILIES = ['format', 'brand', 'unit_broad', 'channel']
SERP_PRIORITY = ['format', 'unit_broad', 'brand', 'channel']
REQUIRED = ['case_id', 'country_iso2', 'unit', 'otype', 'start', 'end', 'expected_direction']


class Pacer:
    """Keeps paid calls under the plan's hourly throughput by waiting."""

    def __init__(self, per_hour, already=0):
        self.per_hour = max(1, int(per_hour or 50))
        now = time.time()
        self.calls = deque([now] * min(int(already or 0), self.per_hour))

    def wait(self):
        now = time.time()
        while self.calls and now - self.calls[0] > 3600:
            self.calls.popleft()
        if len(self.calls) >= self.per_hour:
            pause = 3600 - (now - self.calls[0]) + 2
            print(f'  hourly limit ({self.per_hour}/h) reached: waiting {pause / 60:.1f} min ...', flush=True)
            time.sleep(max(0, pause))
            self.calls.popleft()
        self.calls.append(time.time())


def read_table(path):
    p = Path(path)
    if p.suffix.lower() in ('.xlsx', '.xls'):
        return pd.read_excel(p)
    if p.suffix.lower() == '.parquet':
        return pd.read_parquet(p)
    return pd.read_csv(p)


_GAZ = {}


def case_gazetteer(case, profile):
    mf = str(case.get('masterframe') or '').strip()
    if mf and mf.lower() != 'nan':
        key = (mf, str(case.get('unit_column') or ''), profile['iso2'])
        if key not in _GAZ:
            df = read_table(mf)
            roles = detect_roles(df, profile)
            unit_col = str(case.get('unit_column') or '').strip()
            inferred = infer_levels(df, roles, unit=unit_col or None)
            _GAZ[key] = build_gazetteer(df, profile, level_plan(df, roles, inferred), roles)
        return _GAZ[key]
    places = [p.strip() for p in str(case.get('places') or '').split(';') if p.strip() and p.strip().lower() != 'nan']
    df = pd.DataFrame({'Region': case['unit'], 'City': places or [case['unit']], 'STORES': 1})
    return build_gazetteer(df, profile, [('unit', 'Region', True), ('level1', 'City', True)])


def case_shoptypes(case):
    d = str(case.get('definitions') or '').strip()
    if d and d.lower() != 'nan':
        df = read_table(d)
        cols = {c.strip().upper(): c for c in df.columns}
        df = df.rename(
            columns={
                cols.get('OTYPE', 'OTYPE'): 'OTYPE',
                cols.get('OTYPE_NM', 'OTYPE_NM'): 'OTYPE_NM',
                cols.get('DEFINITION', 'DEFINITION'): 'DEFINITION',
            }
        )
        if 'DEFINITION' not in df:
            df['DEFINITION'] = ''
        return df[['OTYPE', 'OTYPE_NM', 'DEFINITION']]
    return pd.DataFrame({'OTYPE': ['1'], 'OTYPE_NM': [case['otype']], 'DEFINITION': ['']})


def plan_case(case, args):
    prof = load_profile(case['country_iso2'])
    names = {c['iso2']: c['name'] for c in country_list()}
    country = prof.get('name') or names.get(prof['iso2'], prof['iso2'])
    start, end = pd.to_datetime(case['start']).date(), pd.to_datetime(case['end']).date()
    gaz = case_gazetteer(case, prof)
    shop = case_shoptypes(case)
    okb = build_outlet_kb(shop, prof)
    langs = prof.get('news_editions', ['en'])
    q = build_kb_queries(
        gaz,
        okb,
        [case['unit']],
        [case['otype']],
        start,
        end,
        profile=prof,
        families=FAMILIES,
        languages=langs,
        max_groups_per_unit=2,
    )
    if q.empty:
        q = pd.DataFrame(columns=['family', 'language', 'query', 'query_with_dates', 'OTYPE_NM', 'geography', 'unit'])
    order = {f: i for i, f in enumerate(SERP_PRIORITY)}
    serp_q = (
        (
            q.assign(_o=q.family.map(order).fillna(9), _l=q.language.map({l: i for i, l in enumerate(langs)}))
            .sort_values(['_o', '_l'])
            .head(args.news_per_case)
        )
        if args.news_per_case and not q.empty
        else q.iloc[0:0]
    )
    ai_langs = [l for l in (args.ai_languages.split(',') if args.ai_languages else langs[:2]) if l][: args.ai_per_case]
    places = [p for p in gaz[gaz.searchable].place.tolist() if p != case['unit']][:8] if not gaz.empty else []
    terms = terms_for_row(case['otype'], 'format', prof, okb)
    prompt_langs = list(dict.fromkeys([*langs, 'en']))
    prompt_terms = [
        t for t in expand_otype_terms([case['otype']], prof, prompt_langs) if t
    ]  # only the country's languages
    ai_case = {
        'country': country,
        'unit': case['unit'],
        'places': places,
        'otype': case['otype'],
        'terms': prompt_terms,
        'start': start.isoformat(),
        'end': end.isoformat(),
    }
    prompts = [(l, build_prompt(ai_case, prof, prompt_langs)) for l in ai_langs] if args.ai_per_case else []
    ctx = {
        'profile': prof,
        'country': country,
        'country_code': prof['iso2'],
        'aliases': tuple(country_aliases(country, prof)),
        'brand_map': build_brand_map(shop, prof),
        'outlet_kb': okb,
        'place_idx': place_index(gaz, prof) if not gaz.empty else None,
        'start': start,
        'end': end,
        'terms': terms,
    }
    gl = str(prof.get('news_country') or prof['iso2']).upper()
    return {
        'case': case,
        'profile': prof,
        'queries': q,
        'serp_queries': serp_q,
        'prompts': prompts,
        'ai_case': ai_case,
        'ctx': ctx,
        'gl': gl,
    }


def paid_cached(plan):
    n_news = sum(
        cache.get(cache.key_for('serpapi', r.query_with_dates, plan['gl'].lower(), r.language)) is not None
        for r in plan['serp_queries'].itertuples()
    )
    n_ai = sum(
        cache.get(cache.key_for('google_ai_mode', p, plan['gl'].lower(), l)) is not None for l, p in plan['prompts']
    )
    return n_news, n_ai


def run(args):
    load_dotenv(ROOT / '.env', override=True)
    cases = read_table(args.cases)
    missing = [c for c in REQUIRED if c not in cases.columns]
    if missing:
        sys.exit(f'cases file is missing columns: {missing}')
    cases = cases.fillna('').to_dict('records')
    print(f'Building queries and prompts for {len(cases)} cases ...', flush=True)
    plans = [plan_case(c, args) for c in cases]
    news_total = sum(len(p['serp_queries']) for p in plans)
    ai_total = sum(len(p['prompts']) for p in plans)
    cached = [paid_cached(p) for p in plans]
    free_news, free_ai = sum(c[0] for c in cached), sum(c[1] for c in cached)
    rss_total = sum(len(p['queries']) for p in plans)
    need = news_total + ai_total - free_news - free_ai
    print(
        f'Plan: {rss_total} RSS queries (free), {news_total} SerpApi news + {ai_total} AI Mode calls '
        f'({free_news + free_ai} already cached) -> up to {need} credits.'
    )

    acct = None
    if not args.offline:
        try:
            acct = account_status()
            print(
                f'SerpApi account: plan {acct.get("plan_name")}, {acct.get("total_searches_left")} searches left this month, '
                f'{acct.get("this_hour_searches")} used this hour (limit {acct.get("account_rate_limit_per_hour")}/h).'
            )
        except Exception as e:  # account check failure -> stay on the run limit only
            print(f'Account API not reachable ({type(e).__name__}); using --credit-limit and the monthly ledger only.')
    guard = CreditGuard(args.credit_limit, acct.get('total_searches_left') if acct else None, args.safety_margin)
    print(f'Hard credit limit for this run: {guard.limit}.')
    if need > guard.limit:
        print(f'  {need - guard.limit} paid calls will be skipped when the limit is hit (cases run in file order).')
    if args.dry_run:
        for p in plans[:3]:
            print(f'\n--- {p["case"]["case_id"]}: first SerpApi news queries ---')
            for r in p['serp_queries'].itertuples():
                print(f'  [{r.language}] {r.query_with_dates}')
            if p['prompts']:
                print(f'--- AI Mode prompt ({p["prompts"][0][0]}) ---\n{p["prompts"][0][1]}')
        print('\nDry run only: nothing was searched.')
        return

    from src.providers.ai_mode import AiModeProvider
    from src.providers.google_rss import GoogleRssProvider
    from src.providers.serpapi import SerpApiProvider

    rss = GoogleRssProvider()
    serp = SerpApiProvider(guard=guard) if args.news_per_case else None
    ai = AiModeProvider(guard=guard) if args.ai_per_case else None
    pacer = Pacer(
        acct.get('account_rate_limit_per_hour') if acct else 50, acct.get('this_hour_searches') if acct else 0
    )
    stamp = datetime.now().strftime('%Y%m%d_%H%M')
    out_dir = Path(args.out) / f'feasibility_{stamp}'
    out_dir.mkdir(parents=True, exist_ok=True)

    all_frames, all_claims, case_rows, log = [], [], [], []
    for i, p in enumerate(plans, start=1):
        case, ctx, gl = p['case'], p['ctx'], p['gl']
        print(
            f'\n[{i}/{len(plans)}] {case["case_id"]}: {case["unit"]} / {case["otype"]} ({case["start"]} to {case["end"]})',
            flush=True,
        )
        found_all = []
        serp_keys = {(r.query_with_dates, r.language) for r in p['serp_queries'].itertuples()}
        for _, r in p['queries'].iterrows():
            qt = r['query_with_dates']
            calls = [('google_rss', lambda: rss.search(qt, gl, r['language'], f'{r["language"]}-{gl}'))]
            if serp is not None and (qt, r['language']) in serp_keys:
                calls.append(('serpapi_google_news', lambda: serp.search(qt, gl, r['language'])))
            for name, fn in calls:
                try:
                    if (
                        name != 'google_rss'
                        and guard.remaining
                        and cache.get(cache.key_for('serpapi', qt, gl.lower(), r['language'])) is None
                    ):
                        pacer.wait()
                    got = fn()
                    log.append(
                        {
                            'case_id': case['case_id'],
                            'source': name,
                            'language': r['language'],
                            'family': r['family'],
                            'query': qt,
                            'results': len(got),
                            'note': '',
                        }
                    )
                    found_all += evaluate(got, r, qt, ctx)
                except CreditLimitReached as e:
                    log.append(
                        {
                            'case_id': case['case_id'],
                            'source': name,
                            'query': qt,
                            'results': 0,
                            'note': 'SKIPPED: ' + str(e),
                        }
                    )
                except Exception as e:
                    log.append(
                        {
                            'case_id': case['case_id'],
                            'source': name,
                            'query': qt,
                            'results': 0,
                            'note': f'{type(e).__name__}: {e}'[:200],
                        }
                    )
        frame = assign_stories(articles_to_frame(deduplicate(found_all)))
        if frame is not None and not frame.empty:
            frame = frame.assign(case_id=case['case_id'])
            frame['story_id'] = frame['case_id'].astype(str) + ':' + frame['story_id'].astype(str)
            all_frames.append(frame)
        claims, abstained = [], False
        for lang, prompt in p['prompts']:
            try:
                if guard.remaining and cache.get(cache.key_for('google_ai_mode', prompt, gl.lower(), lang)) is None:
                    pacer.wait()
                ans = ai.ask(prompt, gl, lang)
            except CreditLimitReached as e:
                log.append(
                    {
                        'case_id': case['case_id'],
                        'source': 'google_ai_mode',
                        'language': lang,
                        'query': 'prompt',
                        'results': 0,
                        'note': 'SKIPPED: ' + str(e),
                    }
                )
                continue
            parsed, abst = parse_claims(ans['text'])
            abstained = abstained or abst
            checked = verify_claims(parsed, ans['references'], p['ai_case'], ctx, frame)
            for c in checked:
                c.update(case_id=case['case_id'], language=lang)
            claims += checked
            log.append(
                {
                    'case_id': case['case_id'],
                    'source': 'google_ai_mode',
                    'language': lang,
                    'family': 'prompt',
                    'query': prompt[:120],
                    'results': len(parsed),
                    'note': ans['error'] or ('abstained' if abst else ''),
                    'references': len(ans['references']),
                    'cached': ans['from_cache'],
                }
            )
            (out_dir / 'ai_answers').mkdir(exist_ok=True)
            (out_dir / 'ai_answers' / f'{case["case_id"]}_{lang}.json').write_text(
                json.dumps({'prompt': prompt, **ans}, ensure_ascii=False, indent=1), encoding='utf-8'
            )
        all_claims += claims
        m = case_metrics({**case, 'country': ctx['country']}, frame, claims, abstained, ctx['profile'])
        case_rows.append(m)
        print(
            f'  news STRONG/MODERATE stories: {m["news_strong_moderate_stories"]} | AI claims: {m["ai_claims"]} '
            f'(supported {m["ai_supported"]}, unsupported {m["ai_unsupported"]}) | credits used so far: {guard.used}/{guard.limit}'
        )

    articles = pd.concat(all_frames, ignore_index=True) if all_frames else pd.DataFrame()
    contrib = provider_contribution(articles, all_claims)
    summ = summary(case_rows, guard.used, all_claims)
    summ['credits_by_engine'] = guard.by_engine
    write_outputs(out_dir, articles, all_claims, case_rows, contrib, summ, log)
    print(f'\nDone. Credits used: {guard.used} (limit {guard.limit}). Results in {out_dir}')


def md_table(df):
    if df is None or df.empty:
        return '(none)'
    cols = list(df.columns)
    lines = ['| ' + ' | '.join(map(str, cols)) + ' |', '|' + '---|' * len(cols)]
    lines += ['| ' + ' | '.join('' if pd.isna(v) else str(v) for v in row) + ' |' for row in df.itertuples(index=False)]
    return '\n'.join(lines)


def write_outputs(out_dir, articles, claims, case_rows, contrib, summ, log):
    cols = [
        c
        for c in [
            'case_id',
            'evidence_strength',
            'score',
            'include_default',
            'publication_date',
            'title',
            'source',
            'url',
            'provider',
            'discovered_by',
            'story_id',
            'places',
            'reason_codes',
            'query',
        ]
        if c in articles
    ]
    if not articles.empty:
        a = articles[cols].copy()
        for c in ('discovered_by', 'reason_codes'):
            if c in a:
                a[c] = a[c].map(lambda v: ', '.join(map(str, v)) if isinstance(v, (list, tuple, set)) else v)
        a.to_csv(out_dir / 'articles.csv', index=False, encoding='utf-8-sig')
    cl = pd.DataFrame(claims)
    cl.to_csv(out_dir / 'ai_claims.csv', index=False, encoding='utf-8-sig')
    pd.DataFrame(case_rows).to_csv(out_dir / 'cases_summary.csv', index=False, encoding='utf-8-sig')
    contrib.to_csv(out_dir / 'provider_contribution.csv', index=False, encoding='utf-8-sig')
    pd.DataFrame(log).to_csv(out_dir / 'run_log.csv', index=False, encoding='utf-8-sig')
    (out_dir / 'metrics.json').write_text(json.dumps(summ, indent=1, default=str), encoding='utf-8')
    # labelling template: top 5 news items per case + every AI claim
    rows = []
    if not articles.empty:
        top = good_evidence(articles).sort_values('score', ascending=False).groupby('case_id').head(5)
        rows += [
            {
                'kind': 'article',
                'case_id': r.case_id,
                'status': r.evidence_strength,
                'text': r.title,
                'link': r.url,
                'label': '',
            }
            for r in top.itertuples()
        ]
    rows += [
        {
            'kind': 'claim',
            'case_id': c['case_id'],
            'status': c['status'],
            'text': c['line'],
            'link': c.get('reference_link') or c.get('url'),
            'label': '',
        }
        for c in claims
    ]
    pd.DataFrame(rows, columns=['kind', 'case_id', 'status', 'text', 'link', 'label']).to_csv(
        out_dir / 'labels_template.csv', index=False, encoding='utf-8-sig'
    )
    md = [
        '# Feasibility test results',
        '',
        f'Run: {out_dir.name}',
        '',
        '## Summary',
        '',
        '| Metric | Value |',
        '|---|---|',
    ] + [f'| {k} | {v} |' for k, v in summ.items()]
    md += [
        '',
        '## What each source contributed (STRONG/MODERATE, include_default)',
        '',
        md_table(contrib),
        '',
        '## Cases',
        '',
        md_table(pd.DataFrame(case_rows)),
        '',
        'Next: fill the `label` column in labels_template.csv (1 = relevant / true, 0 = not) and run '
        '`python tools/feasibility_test.py --score <that file>` for precision@5 and the made-up claim rate.',
    ]
    (out_dir / 'report.md').write_text('\n'.join(md), encoding='utf-8')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--cases', help='CSV/XLSX of cases (see header of this file)')
    ap.add_argument('--credit-limit', type=int, default=150, help='hard stop for paid SerpApi calls in this run')
    ap.add_argument('--safety-margin', type=int, default=10, help='searches kept unused on the account')
    ap.add_argument('--news-per-case', type=int, default=4, help='SerpApi Google News calls per case (0 = none)')
    ap.add_argument('--ai-per-case', type=int, default=2, help='AI Mode prompts per case (0 = none)')
    ap.add_argument('--ai-languages', default='', help='e.g. fr,ar (default: first two news languages of the country)')
    ap.add_argument('--out', default=str(ROOT / 'data' / 'exports'))
    ap.add_argument('--dry-run', action='store_true', help='show plan, credits and prompts; search nothing')
    ap.add_argument('--offline', action='store_true', help='skip the SerpApi Account API check')
    ap.add_argument('--score', help='labelled labels_template.csv -> precision and claim accuracy')
    args = ap.parse_args(argv)
    try:  # Windows consoles: print Arabic/Hindi queries without UnicodeEncodeError
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except (AttributeError, ValueError):
        pass
    import os

    os.chdir(ROOT)  # cache and the monthly ledger live in data/cache under the repo root
    if args.score:
        print(json.dumps(score_labels(pd.read_csv(args.score)), indent=1))
        return
    if not args.cases:
        ap.error('--cases is required (or --score)')
    run(args)


if __name__ == '__main__':
    main()
