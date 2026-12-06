"""Bar chart for the blog: verified success vs 'ever reached the model' (Wilson 95% CI), suite 1."""
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from analysis.blog_numbers import s1_rows

ROOT = Path(__file__).resolve().parents[1]
rows = s1_rows()
fig, axes = plt.subplots(1, 2, figsize=(16, 6.5), dpi=100, sharey=True)
names = {'B1': 'B1 single\nsession', 'B3': 'B3 router\n+3 workers', 'B4': 'B4 = B3 +\nSQLite recovery'}
for ax, ts in zip(axes, ('literal', 'mixed')):
    rs = [r for r in rows if r['task_set'] == ts]
    x = range(len(rs)); w = 0.38
    for off, key, ci, label, color in [(-w/2, 'touched', 'touched_ci', 'Ever reached the model', '#9db4d6'),
                                        (w/2, 'success', 'success_ci', 'Verified success', '#2f5d9b')]:
        vals = [r[key] / r['n'] for r in rs]
        err = [[v - r[ci][0] for v, r in zip(vals, rs)], [r[ci][1] - v for v, r in zip(vals, rs)]]
        bars = ax.bar([i + off for i in x], vals, w, yerr=err, capsize=4, label=label, color=color)
        for b, r in zip(bars, rs):
            ax.text(b.get_x() + b.get_width() / 2, 0.02, f"{r[key]}/{r['n']}", ha='center', color='white', fontsize=10, weight='bold')
    ax.set_xticks(list(x)); ax.set_xticklabels([names[r['variant']] for r in rs])
    ax.set_title(f'{ts} tasks', fontsize=12); ax.set_ylim(0, 1.05); ax.grid(axis='y', alpha=.3)
axes[0].set_ylabel('Share of 30 scheduled tasks (Wilson 95% CI)')
axes[0].legend(loc='upper left')
fig.suptitle('Suite 1: 30 tasks in 15 min with 5 SIGKILL restarts, 10% injected API failures and a 45 s outage\n'
             'Qwen3-1.7B (local, free) | minimal reimplementation of DeepSeek Super-agent prototype | pilot, n=30 per bar', fontsize=11)
fig.tight_layout()
fig.savefig(ROOT / 'charts' / 'blog_s1_bars.png')
