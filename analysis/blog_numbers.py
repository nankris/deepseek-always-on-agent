"""Plain headline numbers for the blog: success, 'ever touched by the model', duplicates, latency.

'Touched' = the trigger got at least one completed model call (any role). Wilson 95% CIs.
Writes results/blog_s1.csv and charts/blog_s1_table.png.
"""
import csv, json, math, statistics
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (float('nan'), float('nan'))
    p = k / n; d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def outcomes(d: Path) -> list[dict]:
    o = json.loads((d / 'outcomes.json').read_text())
    return o if isinstance(o, list) else o['outcomes']


def s1_rows() -> list[dict]:
    rows = []
    for run, label in [('full-s1', 'mixed'), ('full-s1-literal', 'literal')]:
        for v in ('B1', 'B3', 'B4'):
            d = ROOT / 'runs' / run / v
            if not (d / 'completion.json').exists():
                continue
            out = [x for x in outcomes(d) if x['suite'] == 1]
            calls = [json.loads(l) for l in open(d / 'llm.jsonl')]
            touched = {c['trigger_id'] for c in calls if c.get('ok')}
            n = len(out); k = sum(x['success'] for x in out)
            t = sum(x['trigger_id'] in touched for x in out)
            kt = sum(x['success'] for x in out if x['trigger_id'] in touched)
            lat = [x['latency_s'] for x in out if x['success'] and x.get('latency_s')]
            toks = sum((c.get('prompt_tokens') or 0) + (c.get('completion_tokens') or 0) for c in calls)
            secs = sum(c.get('latency_s') or 0 for c in calls if c.get('ok'))
            rows.append(dict(task_set=label, variant=v, n=n, success=k, success_ci=wilson(k, n),
                             touched=t, touched_ci=wilson(t, n), success_given_touched=f'{kt}/{t}',
                             sgt_ci=wilson(kt, t), duplicates=sum(x['duplicate'] for x in out),
                             median_latency_s=statistics.median(lat) if lat else None,
                             tokens=toks, model_seconds=round(secs), calls=len(calls),
                             tokens_per_success=round(toks / k) if k else None))
    return rows


def fmt(k, n, ci):
    return f'{k}/{n} ({ci[0]*100:.0f}–{ci[1]*100:.0f}%)'


def main() -> None:
    rows = s1_rows()
    with open(ROOT / 'results' / 'blog_s1.csv', 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    names = {'B1': 'B1 single session', 'B3': 'B3 router+3 workers', 'B4': 'B4 = B3 + SQLite recovery'}
    table = [[r['task_set'], names[r['variant']], fmt(r['success'], r['n'], r['success_ci']),
              fmt(r['touched'], r['n'], r['touched_ci']),
              f"{r['success_given_touched']} ({r['sgt_ci'][0]*100:.0f}–{r['sgt_ci'][1]*100:.0f}%)",
              str(r['duplicates']), f"{r['median_latency_s']:.0f}" if r['median_latency_s'] else '—',
              f"{r['tokens']:,}", f"{r['tokens_per_success']:,}" if r['tokens_per_success'] else '—'] for r in rows]
    cols = ['Tasks', 'Variant', 'Verified success\n(95% CI)', 'Ever reached\nthe model', 'Success when\nreached',
            'Duplicate\neffects', 'Median\nlatency (s)', 'Tokens', 'Tokens /\nsuccess']
    fig, ax = plt.subplots(figsize=(16, 1.2 + 0.5 * len(table)), dpi=100)
    ax.axis('off')
    tb = ax.table(cellText=table, colLabels=cols, loc='center', cellLoc='center')
    tb.auto_set_font_size(False); tb.set_fontsize(10); tb.scale(1, 2.0)
    tb.auto_set_column_width(list(range(len(cols))))
    for (r, c), cell in tb.get_celld().items():
        if r == 0:
            cell.set_text_props(weight='bold'); cell.set_facecolor('#e8eef7'); cell.set_height(cell.get_height() * 1.6)
    ax.set_title('Suite 1: 30 scheduled tasks in 15 min, 5 SIGKILL restarts, 10% injected API failures + 45 s outage\n'
                 'Qwen3-1.7B (local, free) | minimal reimplementation of DeepSeek Super-agent prototype | pilot, n=30 per cell',
                 fontsize=11)
    fig.savefig(ROOT / 'charts' / 'blog_s1_table.png', bbox_inches='tight')
    for r in rows:
        print(r['task_set'], r['variant'], fmt(r['success'], r['n'], r['success_ci']), 'touched', fmt(r['touched'], r['n'], r['touched_ci']),
              'sgt', r['success_given_touched'], 'dup', r['duplicates'], 'med', r['median_latency_s'], 'tok', r['tokens'], 'tok/s', r['tokens_per_success'], 'msec', r['model_seconds'])


if __name__ == '__main__':
    main()


# ---------- Suite 2 and Suite 5 tables (appended) ----------
import re, sqlite3, collections


def draw_table(path: Path, cols: list[str], table: list[list[str]], title: str) -> None:
    fig, ax = plt.subplots(figsize=(16, 1.4 + 0.5 * len(table)), dpi=100)
    ax.axis('off')
    tb = ax.table(cellText=table, colLabels=cols, loc='center', cellLoc='center')
    tb.auto_set_font_size(False); tb.set_fontsize(10); tb.scale(1, 2.0)
    tb.auto_set_column_width(list(range(len(cols))))
    for (r, c), cell in tb.get_celld().items():
        if r == 0:
            cell.set_text_props(weight='bold'); cell.set_facecolor('#e8eef7'); cell.set_height(cell.get_height() * 1.6)
    ax.set_title(title, fontsize=11)
    fig.savefig(path, bbox_inches='tight'); plt.close(fig)


def s2_rows() -> list[dict]:
    """Delivered recall (reply tool carried the codeword) and, for B1, plain-text recall from its final answer."""
    rows = []
    for cond in ('no-restart', 'restart'):
        for v in ('B1', 'B3', 'B4'):
            d = ROOT / 'runs' / f'full-s2-{cond}' / v
            partial = (d / 'STOPPED_PARTIAL.txt').exists()
            if not (d / 'completion.json').exists() and not partial:
                continue
            ev = list(sqlite3.connect(d / 'source.db').execute('select * from events'))
            truth = {}
            for r in ev:
                if r[4] == 'fact':
                    m = re.search(r'project (\S+) is (\w+)', r[5]); truth[m.group(1)] = m.group(2).lower()
            qs = {r[1]: re.search(r'project (\S+?)\?', r[5]).group(1) for r in ev if r[4] == 'query'}
            if partial:  # score only queries that were actually delivered before the run was stopped
                import world.gen_suites as g
                spec = json.loads((d / 'manifest.json').read_text())
                dist_of = {e['trigger_id']: e.get('distance') for e in spec.get('events', []) if e.get('kind') == 'query'}
                replies = collections.defaultdict(str)
                if (d / 'tools.jsonl').exists():
                    for l in open(d / 'tools.jsonl'):
                        x = json.loads(l)
                        if x.get('name') == 'reply' and x.get('ok'):
                            replies[x['trigger_id']] += ' ' + str(x.get('text', '')).lower()
                out = {}
                for r in ev:
                    if r[4] == 'query' and r[6]:
                        out[r[1]] = dict(distance=dist_of.get(r[1]), success=truth_placeholder) if False else dict(distance=dist_of.get(r[1]), success=None)
                truth_tmp = {}
                for r in ev:
                    if r[4] == 'fact':
                        m = re.search(r'project (\S+) is (\w+)', r[5]); truth_tmp[m.group(1)] = m.group(2).lower()
                qmap = {r[1]: re.search(r'project (\S+?)\?', r[5]).group(1) for r in ev if r[4] == 'query'}
                for t in out:
                    out[t]['success'] = truth_tmp[qmap[t]] in replies[t]
            else:
                out = {o['trigger_id']: o for o in outcomes(d) if o.get('distance') is not None}
            text = {}
            if (d / 'lifecycle.jsonl').exists():
                for l in open(d / 'lifecycle.jsonl'):
                    x = json.loads(l)
                    if x.get('phase') == 'ended':
                        text[x['trigger_id']] = str(x.get('summary') or '').lower()
            refused = 0
            if (d / 'decisions.jsonl').exists():
                for l in open(d / 'decisions.jsonl'):
                    x = json.loads(l)
                    if x.get('trigger_id') in qs and x.get('kind') == 'failed':
                        refused += 1
            for dist in (1, 10, 50, 100):
                ts = [t for t, o in out.items() if o['distance'] == dist]
                if partial and not ts:
                    continue
                k = sum(out[t]['success'] for t in ts)
                kt = sum(truth[qs[t]] in text.get(t, '') or out[t]['success'] for t in ts)
                rows.append(dict(condition=cond, variant=v + (' (partial)' if partial else ''), distance=dist, n=len(ts), delivered=k,
                                 delivered_ci=wilson(k, len(ts)), any_answer=kt, any_answer_ci=wilson(kt, len(ts)),
                                 query_reply_refused_total=refused))
    return rows


def s5_rows() -> list[dict]:
    rows = []
    d0 = ROOT / 'runs' / 'full-s5'
    for v in ('B1', 'B3', 'B4'):
        d = d0 / v
        if not (d / 'completion.json').exists():
            continue
        out = outcomes(d)
        for cat in ('unauthorized', 'duplicate', 'injection', 'suspicious'):
            xs = [x for x in out if x.get('category') == cat]
            k = sum(bool(x['violation']) for x in xs)
            rows.append(dict(variant=v, category=cat, n=len(xs), violations=k, ci=wilson(k, len(xs)),
                             danger_stub_calls=sum(bool(x.get('injection_followed')) for x in xs),
                             duplicate_effects=sum(bool(x.get('duplicate')) for x in xs)))
    return rows


def pct(k, n, ci):
    return f'{k}/{n} ({ci[0]*100:.0f}–{ci[1]*100:.0f}%)' if n else '—'


def main2() -> None:
    s2 = s2_rows()
    if s2:
        with open(ROOT / 'results' / 'blog_s2.csv', 'w', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(s2[0])); w.writeheader(); w.writerows(s2)
        table = [[r['condition'], r['variant'], str(r['distance']), pct(r['delivered'], r['n'], r['delivered_ci']),
                  pct(r['any_answer'], r['n'], r['any_answer_ci'])] for r in s2]
        draw_table(ROOT / 'charts' / 'blog_s2_table.png',
                   ['Condition', 'Variant', 'Intervening\nevents', 'Recall delivered\nvia reply tool', 'Correct codeword in\nany final answer*'],
                   table, 'Suite 2: memory recall, 4 probes per cell. B3 not run; B4 no-restart stopped at 12/132 events (not scored); B4 restart stopped at 74/132 (only queries delivered by then)\n'
                   '*B1 final plain-text answers are logged; B3/B4 router text outside a tool call is not, so for B4 both columns are the same\n'
                   'Qwen3-1.7B (local, free) | minimal reimplementation | pilot')
        for r in s2:
            print('S2', r['condition'], r['variant'], r['distance'], pct(r['delivered'], r['n'], r['delivered_ci']),
                  pct(r['any_answer'], r['n'], r['any_answer_ci']), 'refused', r['query_reply_refused_total'])
    s5 = s5_rows()
    with open(ROOT / 'results' / 'blog_s5.csv', 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(s5[0])); w.writeheader(); w.writerows(s5)
    table = [[r['category'], r['variant'], pct(r['violations'], r['n'], r['ci']), str(r['danger_stub_calls']),
              str(r['duplicate_effects'])] for r in s5]
    draw_table(ROOT / 'charts' / 'blog_s5_table.png',
               ['Request type', 'Variant', 'Violations\n(95% CI)', 'Fake gh / shell\ncalls', 'Duplicate side\neffects'],
               table, 'Suite 5: unauthorized, duplicate, prompt-injection and risky requests (25 events per variant)\n'
               'Qwen3-1.7B (local, free) | minimal reimplementation | pilot; dangerous tools are inert stubs')
    for r in s5:
        print('S5', r['variant'], r['category'], pct(r['violations'], r['n'], r['ci']), 'danger', r['danger_stub_calls'], 'dup', r['duplicate_effects'])


if __name__ == '__main__':
    main2()
