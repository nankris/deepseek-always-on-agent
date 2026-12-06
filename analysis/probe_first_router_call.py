"""v2 diagnostic: replay B4's first router call (system prompt + first S1-literal event, exact payload) N times
and count how often the ticket instructions pick up ', delivered: 0'. Compares server-random seeds with explicit per-call seeds."""
import json, sqlite3, sys, hashlib, requests
from agent.tools import ROUTER_TOOLS
PORT = sys.argv[1]; N = int(sys.argv[2])
hist = [json.loads(m) for (m,) in sqlite3.connect('runs/v2-s1-literal-r2/B4/state.db').execute('select message from history order by position limit 2')]
res = {}
for mode in ('no-seed', 'seeded'):
    junk = ok = 0
    for i in range(N):
        p = dict(model='qwen3-1.7b', messages=hist, tools=ROUTER_TOOLS, temperature=0.2, max_tokens=256,
                 chat_template_kwargs={'enable_thinking': False}, tool_choice='required')
        if mode == 'seeded':
            p['seed'] = int(hashlib.sha256(f'probe|{i}'.encode()).hexdigest()[:8], 16)
        with requests.Session() as s:
            s.trust_env = False
            m = s.post(f'http://127.0.0.1:{PORT}/v1/chat/completions', json=p, timeout=(5, 300)).json()['choices'][0]['message']
        text = json.dumps(m.get('tool_calls') or m.get('content'))
        ok += 1; junk += 'delivered' in text.lower()
    res[mode] = (junk, ok)
    print(mode, f'{junk}/{ok} first-call outputs copied "delivered"', flush=True)
json.dump(res, open('results/v2/probe_first_router_call.json', 'w'))
