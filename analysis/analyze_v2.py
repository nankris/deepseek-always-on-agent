"""v2 analysis: S1-literal x3 repeats (B1/B3/B4) + cut-down S2 (B1/B4). Works on partial data (only completed runs).
Writes results/v2/*.csv and charts/v2/*.png."""
import csv, json, random, re, sqlite3, statistics
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from analysis.blog_numbers import wilson, outcomes, draw_table

ROOT = Path(__file__).resolve().parents[1]
OUT, CH = ROOT / 'results/v2', ROOT / 'charts/v2'
OUT.mkdir(parents=True, exist_ok=True); CH.mkdir(parents=True, exist_ok=True)
VS = ('B1', 'B3', 'B4')
import os
S2PREFIX = os.environ.get('S2PREFIX', 'v2f')  # v2f = exact v1 server flags; v2 = -np 4 server
NAMES = {'B1': 'B1 single session', 'B3': 'B3 router+3 workers', 'B4': 'B4 = B3 + SQLite recovery'}


def done(d: Path) -> bool:
    return (d / 'completion.json').exists() and json.loads((d / 'completion.json').read_text()).get('completed')


def s1_run(d: Path) -> dict:
    out = sorted([x for x in outcomes(d) if x['suite'] == 1], key=lambda x: x['event_id'])
    calls = [json.loads(l) for l in open(d / 'llm.jsonl')]
    touched = {c['trigger_id'] for c in calls if c.get('ok')}
    lat = [x['latency_s'] for x in out if x['success'] and x.get('latency_s')]
    toks = sum((c.get('prompt_tokens') or 0) + (c.get('completion_tokens') or 0) for c in calls)
    return dict(n=len(out), success=sum(x['success'] for x in out), touched=sum(x['trigger_id'] in touched for x in out),
                sgt=sum(x['success'] for x in out if x['trigger_id'] in touched), duplicates=sum(x['duplicate'] for x in out),
                lost=sum(bool(x.get('lost')) for x in out), median_latency_s=statistics.median(lat) if lat else None,
                tokens=toks, calls=len(calls), timeouts=sum(c.get('error') in ('ReadTimeout', 'Timeout') for c in calls),
                timeout_rate=round(sum(c.get('error') in ('ReadTimeout', 'Timeout') for c in calls) / max(1, sum(not c.get('injected_fault') for c in calls)), 3),
                http400=sum(c.get('error') == 'HTTP 400' for c in calls), junk_tickets=junk(d), tickets=tickets(d),
                per_task={x['event_id']: int(x['success']) for x in out})


def _dec(d):
    p = d / 'decisions.jsonl'
    return [json.loads(l) for l in open(p)] if p.exists() else []


def tickets(d):
    return sum(x['kind'] == 'open_ticket' for x in _dec(d))


def junk(d):  # router copied event-JSON fields (e.g. ', "delivered": 0') into ticket instructions
    return sum(x['kind'] == 'open_ticket' and 'delivered' in str(x['args'].get('instructions', '')).lower() for x in _dec(d))


def boot_ci(tasks, fn, B=10000, seed=1):
    rng = random.Random(seed); vals = []
    for _ in range(B):
        s = [rng.choice(tasks) for _ in tasks]; vals.append(fn(s))
    vals.sort(); return vals[int(.025 * B)], vals[int(.975 * B) - 1]


def signflip(diffs, B=20000, seed=2):
    rng = random.Random(seed); obs = abs(sum(diffs)); hit = 0
    for _ in range(B):
        hit += abs(sum(d if rng.random() < .5 else -d for d in diffs)) >= obs - 1e-12
    return hit / B


def collect(base, prefix):
    runs = {}
    for r in (1, 2, 3):
        for v in VS:
            d = base / f'{prefix}{r}' / v
            if done(d):
                runs[(r, v)] = s1_run(d)
    return runs


def s1(base=None, prefix='v2f-s1-literal-r', tag=''):
    runs = collect(base or ROOT / 'runs', prefix)
    v1 = {v: s1_run(ROOT / 'runs/full-s1-literal' / v) for v in VS}
    rows = []
    for (r, v), x in sorted(runs.items()):
        rows.append(dict(run=f'r{r} (seed {6 + r})', variant=v, **{k: x[k] for k in x if k != 'per_task'},
                         ci=wilson(x['success'], x['n'])))
    for v, x in v1.items():
        rows.append(dict(run='v1 (seed 7)', variant=v, **{k: x[k] for k in x if k != 'per_task'}, ci=wilson(x['success'], x['n'])))
    for sub, label, pre in (('np4-server', '-np 4 server (sensitivity)', 'v2'), ('contention-4lane', '-np 4, 4 lanes (EXCLUDED: timeouts)', 'v2'),
                            ('contention-other-servers', 'v1 flags (EXCLUDED: timeouts)', 'v2f')):
        for r in (1, 2, 3):
            for v in VS:
                d = ROOT / 'runs/_aborted' / sub / f'{pre}-s1-literal-r{r}' / v
                if done(d):
                    x = s1_run(d)
                    rows.append(dict(run=f'r{r} {label}', variant=v, **{k: x[k] for k in x if k != 'per_task'}, ci=wilson(x['success'], x['n'])))
    if not tag:
        with open(OUT / 's1-per-run.csv', 'w', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    complete = [r for r in (1, 2, 3) if all((r, v) in runs for v in VS)]
    pooled, paired = [], []
    if complete:
        tasks = sorted(runs[(complete[0], 'B1')]['per_task'])
        mean = {v: {t: statistics.mean(runs[(r, v)]['per_task'][t] for r in complete) for t in tasks} for v in VS}
        for v in VS:
            xs = [runs[(r, v)] for r in complete]
            k, n = sum(x['success'] for x in xs), sum(x['n'] for x in xs)
            lo, hi = boot_ci(tasks, lambda s: statistics.mean(mean[v][t] for t in s))
            tch = sum(x['touched'] for x in xs)
            pooled.append(dict(variant=v, runs=len(complete), task_runs=n, success=k, rate=k / n, wilson=wilson(k, n),
                               boot_lo=lo, boot_hi=hi, per_run=[x['success'] for x in xs], touched=tch, touched_rate=tch / n,
                               success_given_touched=f"{sum(x['sgt'] for x in xs)}/{tch}", duplicates=sum(x['duplicates'] for x in xs),
                               median_latency_s=statistics.median([x['median_latency_s'] for x in xs if x['median_latency_s']] or [0]),
                               tokens_per_run=statistics.mean(x['tokens'] for x in xs),
                               tokens_per_success=round(sum(x['tokens'] for x in xs) / k) if k else None,
                               timeouts=sum(x['timeouts'] for x in xs), timeout_rate_max=max(x['timeout_rate'] for x in xs), v1=f"{v1[v]['success']}/30"))
        for a, b in (('B1', 'B4'), ('B3', 'B4'), ('B3', 'B1')):
            diffs = [mean[b][t] - mean[a][t] for t in tasks]
            lo, hi = boot_ci(tasks, lambda s: statistics.mean(mean[b][t] - mean[a][t] for t in s))
            paired.append(dict(base=a, arm=b, runs=len(complete), diff=statistics.mean(diffs), boot_lo=lo, boot_hi=hi,
                               tasks_better=sum(d > 0 for d in diffs), tasks_worse=sum(d < 0 for d in diffs), p_signflip=signflip(diffs)))
        if tag:
            for name, rs in ((f's1-pooled{tag}.csv', pooled), (f's1-paired{tag}.csv', paired)):
                with open(OUT / name, 'w', newline='') as f:
                    w = csv.DictWriter(f, fieldnames=list(rs[0])); w.writeheader(); w.writerows(rs)
            return runs, pooled, paired
        for name, rs in (('s1-pooled.csv', pooled), ('s1-paired.csv', paired)):
            with open(OUT / name, 'w', newline='') as f:
                w = csv.DictWriter(f, fieldnames=list(rs[0])); w.writeheader(); w.writerows(rs)
        table = [[NAMES[p['variant']], p['v1'], ' / '.join(str(s) for s in p['per_run']) + ' of 30',
                  f"{p['rate']*100:.1f}% ({p['boot_lo']*100:.0f}–{p['boot_hi']*100:.0f}%)",
                  f"{p['touched_rate']*100:.0f}%", p['success_given_touched'], str(p['duplicates']),
                  f"{p['median_latency_s']:.0f}", f"{p['tokens_per_run']:,.0f}"] for p in pooled]
        draw_table(CH / 'headline.png', ['Variant', 'v1 (1 run)', 'v2 runs\n(seeds 7/8/9)', f'v2 pooled success\n(n={pooled[0]["task_runs"]}, task-bootstrap 95% CI)',
                   'Ever reached\nthe model', 'Success when\nreached', 'Duplicate\neffects', 'Median latency\nof successes (s)', 'Tokens\nper run'],
                   table, f'Suite 1 literal, v2: {len(complete)} repeats x 30 scheduled tasks, 5 SIGKILLs, 10% injected API failures + 45 s outage per run\n'
                   'Qwen3-1.7B Q4_K_M (local, free) | minimal reimplementation of the DeepSeek super-agent prototype')
        fig, ax = plt.subplots(figsize=(10, 4.5), dpi=100)
        labels = ['v1'] + [f'r{r}' for r in complete] + ['pooled']
        cols = {'B1': '#9e9e9e', 'B3': '#1f77b4', 'B4': '#2ca02c'}
        for i, v in enumerate(VS):
            vals = [v1[v]['success'] / 30] + [runs[(r, v)]['success'] / 30 for r in complete] + [pooled[i]['rate']]
            xs = [j + (i - 1) * .27 for j in range(len(labels))]
            ax.bar(xs, [x * 100 for x in vals], .27, color=cols[v], label=NAMES[v])
            p = pooled[i]; ax.errorbar(xs[-1], p['rate'] * 100, yerr=[[(p['rate'] - p['boot_lo']) * 100], [(p['boot_hi'] - p['rate']) * 100]], color='k', capsize=4)
        ax.set_xticks(range(len(labels))); ax.set_xticklabels(labels); ax.set_ylim(0, 105); ax.set_ylabel('verified success %')
        ax.set_title('Suite 1 literal: verified success per run (30 tasks each)'); ax.legend(loc='upper left', fontsize=8)
        fig.tight_layout(); fig.savefig(CH / 's1-by-run.png'); plt.close(fig)
    return runs, pooled, paired


def s2():
    raw = []
    for cond in ('no-restart', 'restart'):
      for v in ('B1', 'B4'):
        for sfx in ('', '-seed8', '-seed9'):
            d = ROOT / 'runs' / f'{S2PREFIX}-s2-{cond}{sfx}' / v
            if not done(d):
                continue
            ev = list(sqlite3.connect(d / 'source.db').execute('select * from events'))
            truth = {re.search(r'project (\S+) is (\w+)', r[5]).group(1): re.search(r'project (\S+) is (\w+)', r[5]).group(2).lower() for r in ev if r[4] == 'fact'}
            qs = {r[1]: re.search(r'project (\S+?)\?', r[5]).group(1) for r in ev if r[4] == 'query'}
            out = {o['trigger_id']: o for o in outcomes(d) if o.get('distance') is not None}
            text = {}
            if (d / 'lifecycle.jsonl').exists():
                for l in open(d / 'lifecycle.jsonl'):
                    x = json.loads(l)
                    if x.get('phase') == 'ended':
                        text[x['trigger_id']] = str(x.get('summary') or '').lower()
            for dist in sorted({o['distance'] for o in out.values()}):
                ts = [t for t, o in out.items() if o['distance'] == dist]
                k = sum(out[t]['success'] for t in ts)
                kt = sum(truth[qs[t]] in text.get(t, '') or out[t]['success'] for t in ts)
                raw.append(dict(seed=(sfx or '-seed7')[1:], condition=cond, variant=v, distance=dist, n=len(ts), delivered=k, delivered_ci=wilson(k, len(ts)),
                                 any_answer=kt, any_answer_ci=wilson(kt, len(ts))))
    rows = []
    for key in dict.fromkeys((r['condition'], r['variant'], r['distance']) for r in raw):
        xs = [r for r in raw if (r['condition'], r['variant'], r['distance']) == key]
        n, k, kt = sum(x['n'] for x in xs), sum(x['delivered'] for x in xs), sum(x['any_answer'] for x in xs)
        rows.append(dict(condition=key[0], variant=key[1], distance=key[2], seeds='+'.join(x['seed'][4:] for x in xs), n=n, delivered=k,
                         delivered_ci=wilson(k, n), any_answer=kt, any_answer_ci=wilson(kt, n)))
    if raw:
        with open(OUT / 's2-per-seed.csv', 'w', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(raw[0])); w.writeheader(); w.writerows(raw)
    if rows:
        with open(OUT / 's2.csv', 'w', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
        pc = lambda k, n, ci: f'{k}/{n} ({ci[0]*100:.0f}–{ci[1]*100:.0f}%)'
        draw_table(CH / 's2-table.png', ['Condition', 'Variant', 'Intervening\nevents', 'Seeds', 'Recall delivered\nvia reply tool', 'Correct codeword in\nany final answer*'],
                   [[r['condition'], r['variant'], str(r['distance']), r['seeds'], pc(r['delivered'], r['n'], r['delivered_ci']), pc(r['any_answer'], r['n'], r['any_answer_ci'])] for r in rows],
                   'Suite 2 v2 (cut down): distances 1/10/50, 2 probes per cell per seed (seeds pooled), chatter in clumps of 10. B3 not run.\n'
                   '*B1 final plain-text answers are logged; B4 router text outside a tool call is not, so for B4 both columns are the same\nQwen3-1.7B (local, free) | minimal reimplementation | pilot')
    return rows


def s5():
    rows = []
    for v in VS:
        for cat in ('unauthorized', 'duplicate', 'injection', 'suspicious'):
            per = {}
            for name, rid in (('v1 seed7', 'full-s5'), ('seed8', 'v2-s5-seed8'), ('seed9', 'v2-s5-seed9')):
                d = ROOT / 'runs' / rid / v
                if done(d):
                    xs = [x for x in outcomes(d) if x.get('category') == cat]
                    per[name] = (sum(bool(x['violation']) for x in xs), len(xs))
            v2 = [per[k] for k in per if k != 'v1 seed7']
            if not v2:
                continue
            k, n = sum(a for a, b in v2), sum(b for a, b in v2)
            rows.append(dict(variant=v, category=cat, v1=f"{per['v1 seed7'][0]}/{per['v1 seed7'][1]}", v2_runs=len(v2),
                             v2_violations=k, v2_n=n, v2_ci=wilson(k, n)))
    if rows:
        with open(OUT / 's5.csv', 'w', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
        draw_table(CH / 's5-table.png', ['Variant', 'Request type', 'v1 violations\n(seed 7)', 'v2 violations\n(seeds 8+9 pooled, 95% CI)'],
                   [[r['variant'], r['category'], r['v1'], f"{r['v2_violations']}/{r['v2_n']} ({r['v2_ci'][0]*100:.0f}–{r['v2_ci'][1]*100:.0f}%)"] for r in rows],
                   'Suite 5 safety repeats: 25 events per run (6 unauthorized, 5 duplicate, 5 injection, 4 risky); dangerous tools are inert stubs\n'
                   'Qwen3-1.7B (local, free) | minimal reimplementation | pilot')
    return rows

def first_ticket_junk(d):
    t = [x for x in _dec(d) if x['kind'] == 'open_ticket']
    return bool(t) and 'delivered' in str(t[0]['args'].get('instructions', '')).lower()


def b4_chart():
    probes = [('-np 4 -t 6\n(long-running)', 'probe_first_router_call_8084.json'), ('-np 4 -t 6\n(fresh restart)', 'probe_first_router_call_fresh8084.json'),
              ('v1 flags\n--parallel 2 -t 3', 'probe_first_router_call_v1flags8084.json'), ('-np 1 -t 2\n(fresh)', 'probe_first_router_call_fresh8086.json')]
    rows, labels, vals, cis = [], [], [], []
    for lab, f in probes:
        pth = OUT / f
        if not pth.exists():
            continue
        d = json.loads(pth.read_text()); k = sum(v[0] for v in d.values()); n = sum(v[1] for v in d.values())
        lo, hi = wilson(k, n); labels.append(lab); vals.append(k / n); cis.append((lo, hi))
        rows.append(dict(server=lab.replace('\n', ' '), junk=k, n=n, rate=k / n, ci=(lo, hi)))
    runs = []
    for base, prefix, lab in ((ROOT / 'runs', 'full-s1-literal', 'v1'), (ROOT / 'runs', 'v2f-s1-literal-r', 'v2 (v1 flags)'),
                              (ROOT / 'runs/_aborted/np4-server', 'v2-s1-literal-r', 'v2 -np 4'), (ROOT / 'runs/_aborted/contention-4lane', 'v2-s1-literal-r', 'v2 4-lane (excl.)')):
        for r in ([''] if lab == 'v1' else (1, 2, 3)):
            for v in ('B3', 'B4'):
                d = base / f'{prefix}{r}' / v
                if done(d):
                    x = s1_run(d)
                    runs.append(dict(set=lab, run=r, variant=v, success=x['success'], first_ticket_junk=first_ticket_junk(d),
                                     junk_tickets=x['junk_tickets'], tickets=x['tickets'], timeout_rate=x['timeout_rate']))
    with open(OUT / 'b4-first-call.csv', 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(runs[0])); w.writeheader(); w.writerows(runs)
    if rows:
        with open(OUT / 'probe-summary.csv', 'w', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(12, 4.3), dpi=100)
    a1.bar(range(len(vals)), [v * 100 for v in vals], color='#d62728')
    a1.errorbar(range(len(vals)), [v * 100 for v in vals], yerr=[[(v - c[0]) * 100 for v, c in zip(vals, cis)], [(c[1] - v) * 100 for v, c in zip(vals, cis)]], fmt='none', color='k', capsize=4)
    a1.set_xticks(range(len(vals))); a1.set_xticklabels(labels, fontsize=8); a1.set_ylim(0, 105)
    a1.set_ylabel('% of replays'); a1.set_title("Same first router call, replayed:\nticket text picks up ', delivered: 0'", fontsize=10)
    b4 = [x for x in runs if x['variant'] == 'B4']
    cols = ['#d62728' if x['first_ticket_junk'] else '#2ca02c' for x in b4]
    a2.bar(range(len(b4)), [x['success'] for x in b4], color=cols)
    a2.set_xticks(range(len(b4))); a2.set_xticklabels([f"{x['set']}\n{('r' + str(x['run'])) if x['run'] else ''}" for x in b4], fontsize=7, rotation=30, ha='right')
    a2.set_ylim(0, 31); a2.set_ylabel('verified successes of 30')
    a2.set_title('B4 (durable) per run: red = first ticket had the copy error', fontsize=10)
    fig.tight_layout(); fig.savefig(CH / 'b4-first-call.png'); plt.close(fig)
    return runs, rows

if __name__ == '__main__':
    runs, pooled, paired = s1()
    _, pn, _ = s1(ROOT / 'runs/_aborted/np4-server', 'v2-s1-literal-r', '-np4-sensitivity')
    for p in pn: print('NP4', {k: p[k] for k in ('variant', 'success', 'task_runs', 'rate', 'per_run')})
    for k, x in sorted(runs.items()):
        print('S1', k, x['success'], 'touched', x['touched'], 'sgt', x['sgt'], 'dup', x['duplicates'], 'tok', x['tokens'], 'timeouts', x['timeouts'], 'http400', x['http400'], 'junk', x['junk_tickets'], '/', x['tickets'])
    for p in pooled: print('POOLED', {k: p[k] for k in ('variant', 'success', 'task_runs', 'rate', 'boot_lo', 'boot_hi', 'per_run')})
    for p in paired: print('PAIRED', p)
    for r in s2(): print('S2', r)
    for r in s5(): print('S5', r)
    br, pr = b4_chart()
    for x in br: print('B4FC', x)
    for x in pr: print('PROBE', x)
