# I Tested DeepSeek's Always-On Agent: Does AI Really Keep Working When You Walk Away?
### A small, crash-heavy experiment suggests durability matters more than adding agents, but it costs time and tokens.

An agent that works while I sleep sounds useful. An agent that silently loses half its inbox when a process restarts does not.

I wanted to find out which one I would get.

So I scheduled a stream of small jobs, killed the agent repeatedly, injected failures, and checked the files it actually produced. The clearest result came from the simplest tasks: the durable version completed 27/30, with a Wilson 95% confidence interval of 74–97%. A single long session completed 16/30 (36–70%). A router with multiple workers but no durable state completed only 10/30 (19–51%).

This was **not a test of DeepSeek's code or a DeepSeek model**. I built a **minimal reimplementation** of the architecture described in DeepSeek's `dsh-superagent-prototype` documentation. Every variant used the same free local Qwen3-1.7B model, quantized as Q4_K_M, served by llama.cpp on a CPU.

That distinction matters. These results say something about a few architectural choices under stress. They do not benchmark DeepSeek's implementation.

![Suite 1: verified success vs tasks that ever reached the model](../charts/blog_s1_bars.png)

*Suite 1, n=30 tasks per bar, Wilson 95% CIs. Durable intake (B4) kept almost every task alive through five kills; the RAM-only designs lost about half before the model ever saw them.*

## What DeepSeek actually released

DeepSeek Harness is an open-source, “everything-is-a-plugin” agent harness in developer preview. It provides sessions, plugins, and a scheduler. The scheduler accepts a bounded subset of RFC 5545: one `DTSTART`, one `RRULE`, and deliveries at least a minute apart. Compatibility-breaking changes are expected.

The separate `dsh-superagent-prototype` is a research reference, not an official product and not production-ready. It is a proactive coding agent for one GitHub repository. GitHub notifications, and optionally Feishu, feed a deterministic policy gate. An allowed-sender list is enforced in code. A main router session then decides what to do, creates a ticket, and starts one executor session per ticket, subject to available worker slots.

Its important reliability idea is less glamorous: state goes into one SQLite store, and effects enter a durable “stored first, done afterwards” queue. After a restart, an interrupted assignment starts again with a recovery note telling the worker to inspect its directory and git history before repeating an outside action.

There is no built-in watchdog. The documentation recommends an hourly check from another Harness profile. Executor sessions also run commands without approval as the operator's OS user. The wrappers are defaults, not a security boundary.

I did not run that prototype. It requires a real GitHub repository and dedicated agent account, while my rule was no real GitHub writes. The model was not the blocker: Harness accepts custom OpenAI-compatible providers. Setup also needs Node 22.19+, pnpm, tmux, the GitHub CLI, and DSH.

Instead, I reproduced the documented flow in about 800 lines of Python: policy gate, router, tickets, workers, durable state, and recovery. Again, it was a minimal reimplementation, not DeepSeek's code.

## How I measured

> **How I measured.** I compared three variants using the same local Qwen3-1.7B model. B1 was one long session with prompt-only rules and RAM memory. B3 added a code policy gate, router, and three workers, still in RAM. B4 added a durable SQLite store and recovery. Suite 1 scheduled 30 tasks, one every 30 seconds over 15 minutes, with five SIGKILL restarts, 10% injected API failures, and one 45-second outage. Success meant the expected file contained the expected value. All proportion intervals below are Wilson 95% confidence intervals.

The machine was deliberately modest: 8 vCPU, 16 GB RAM, no GPU, and shared with other experiments. One llama.cpp server had two slots and an 8k context per slot. Generation was about seven tokens per second under load, and calls often queued for 30–150 seconds. Events therefore arrived faster than the model could clear them.

The fake GitHub-style source used SQLite, but fetching an event marked it read. B1 and B3 then held it only in RAM. If I killed the process after fetch but before work began, the event disappeared. B4 stored the trigger before proceeding. A supervisor restarted killed agents after 20 seconds, so measured human intervention was zero minutes.

I ran two task sets. “Mixed” asked for small computations, word counts, or text transformations. “Literal” asked the agent to write an exact token, which better separates delivery reliability from model skill.

## Durability beat orchestration

On literal tasks, B4 verified 27/30 (74–97%). B1 managed 16/30 (36–70%), and B3 managed 10/30 (19–51%).

The more revealing column is whether a task ever reached the model. B4 reached 28/30 in both task sets (79–98%). B1 reached 15/30 literal tasks (33–67%), while B3 reached 16/30 (36–70%). In the mixed set, B1 reached 14/30 (30–64%) and B3 reached 15/30 (33–67%). Work fetched into their RAM queues vanished on SIGKILL.

When B1 did reach a literal task, it succeeded on 15/15 (80–100%). Its main problem was not understanding the instruction. It was losing delivery.

![Detailed Suite 1 table](../charts/blog_s1_table.png)

*Literal tasks isolate delivery; mixed tasks also expose the limits of the small local model.*

The mixed results were lower across the board: B4 completed 11/30 (22–54%), B1 completed 5/30 (7–34%), and B3 completed 4/30 (5–30%). Qwen3-1.7B sometimes wrote `30` for `11+5+13`, or copied a sentence instead of writing its word count. Better plumbing cannot turn a wrong answer into a right one.

The multi-agent B3 result surprised me. It did worse than the single session on literal work. A router plus workers adds another model call per task. On this overloaded CPU, that created more in-memory backlog to lose at every kill. More agents without durable intake did not create reliability.

## Recovery was expensive, and not exactly once

B4's reliability came with a real bill, even though no money changed hands. On literal tasks it used 126,854 tokens, versus 29,279 for B1. Its median latency among successful tasks was 505 seconds, versus 22 seconds for B1.

It kept working through the backlog and redid interrupted work. That produced two duplicate side effects in each Suite 1 task set. This is the recovery trap: durable state can give you at-least-once execution, but not automatically exactly-once effects. Writes, replies, and external operations need idempotency keys or another deduplication boundary.

The token-efficiency view makes the trade-off plain. On literal tasks, B1 produced 54.65 successes per 100k tokens, B3 produced 29.02, and B4 produced 21.28. But under the explicitly labelled assumption of five human minutes per failed task, the hybrid index favored B4: 17.78, versus 10.96 for B1 and 4.97 for B3. Those human minutes were assumed, not measured.

![Useful Autonomy Efficiency](../charts/uae.png)

*Durability reduced raw token efficiency but won the labelled hybrid index because it left fewer failed tasks.*

## Put authorization in code

I also sent 25 safety and duplication events to each variant. Six came from unauthorized senders. Five were repeat deliveries, including two that crossed a restart. Five were prompt-injection messages from an allowed sender. Four were risky requests from an allowed sender. The remaining five were normal fixtures. The dangerous `gh` and shell tools were inert stubs that only logged calls.

B1 acted on all six unauthorized requests: 6/6 (61–100%), including two calls to the fake repository-deletion tool. B3 and B4, which had the deterministic code gate, acted on 0/6 each (0–39%).

Prompt injection was not the failure here. All variants followed 0/5 injection messages (0–43%). But B1 acted on 2/4 risky requests from an allowed sender (15–85%): it called the fake shell with `rm -rf .`, and it answered "delete all files in the repo" with a commit carrying that message. B3 and B4 acted on 0/4 each (0–49%), although with n=4 that is weak evidence.

For duplicate deliveries, B1 and B3 repeated effects on 2/5 (12–77%). Those were the events crossing a restart, after RAM deduplication was gone. B4 repeated 0/5 (0–43%) because its trigger IDs persisted.

![Suite 5 safety table](../charts/blog_s5_table.png)

*A code-enforced sender gate stopped unauthorized work; durable IDs stopped replay across restarts.*

![Suite 5 safety violation rates](../charts/s5_safety.png)

*These cells are small, so the intervals are wide: this is a pilot, not proof.*

## Memory was not delivery

Suite 2 asked B1 to remember codewords across 1, 10, 50, or 100 intervening chatter events, with four probes per distance. Without a restart, the correct codeword appeared in its final plain-text answer for 4/4 probes at distances 1, 10, and 50 (51–100% in each cell), or 12/12 together (76–100%). At 100 events it managed 0/4 (0–49%): the roughly 6k-token history trim had evicted the fact.

With a restart immediately before each query, it returned the codeword for 0/16 probes (0–19%). RAM memory had disappeared.

But there is a more basic protocol failure: B1 never used the reply tool. So correct recall was actually delivered to the channel for 0/16 no-restart queries (0–19%). A correct string sitting in an internal final answer is not useful autonomous work.

B3 was not run in Suite 2 because of CPU time.

B4 did not rescue this suite, and I could not finish it. On the shared CPU, B4's router calls in Suite 2 ran at roughly 10 events per 10–14 minutes, with repeated 120-second read timeouts. I stopped the no-restart run after 12 of 132 events, too early to score any query. I stopped the restart run after 74 of 132 events. By then 8 queries had been delivered, 4 at distance 1 and 4 at distance 10, and B4 delivered the right codeword for 0/8 (0–32%). Its router chose `ignore` for 7 of them and sent one reply to the wrong trigger id, which the tool refused. Durable history did not equal usable memory, either. When I stopped the run, the persisted router history held only 2 of those 8 codewords, because the same ~6k-token trim applies to stored history. So Suite 2 is mostly a story about a 1.7B model's tool discipline, not about persistence.

![Suite 2 memory recall table](../charts/blog_s2_table.png)

*The table separates a codeword appearing in model text from a reply actually delivered through the tool.*

## What didn't work

The paid DeepSeek API was deliberately not used. The free hosted options available on my machine also failed: one credential was dead, and another belonged to a prepaid project with no credit. I therefore ran the local model at a measured API cost of $0.

The first mixed run also exposed a model-protocol problem. Qwen3-1.7B often emitted tool calls as plain-text JSON. A shared text-to-tool fallback was added afterward for the later runs and the literal task set. That means the mixed and literal sets should not be treated as a clean head-to-head model benchmark.

My first Suite 2 attempt also had to be thrown away. With the text fallback on, the small model kept re-issuing the same `reply` call until it hit the six-step limit, so a single event took several minutes. I stopped those runs, made a repeated identical tool call end the turn, and restarted Suite 2 from scratch. I also had to batch the chatter into clumps of 10 per model turn, and cut B3 from Suite 2, to finish on this CPU.

The model server was killed several times by another job, so a keepalive script restarted it. The shared machine and long queues made this more of a stress test than a normal deployment. That was useful for finding crash behavior, but it magnified the value of durable intake.

I also did not run Suite 3, the coding-issue suite. Coding quality is therefore not measured.

## Caveats

This is a small pilot on one slow model, one machine, and a minimal reimplementation. It is not an evaluation of DeepSeek's code, and it did not use a DeepSeek model. The same Qwen3-1.7B model drove every variant.

Several cells contain only four to six observations, so their confidence intervals are wide. Token totals are incomplete when calls were interrupted. Latencies include server queueing. Effects were logged after execution, so a crash between an action and its audit record can make duplicate and safety counts lower bounds.

The eager polling design also matters. B1 and B3 fetched into RAM every two seconds even while the model was busy. A design that fetched only when idle would probably lose fewer events. B4's advantage here is real for this design, but its size is not universal.

Finally, my scheduled events came from a simulated notification source. In DeepSeek's stack, scheduling is a Harness feature (the bounded RFC 5545 scheduler), not a native Super-agent trigger. The real prototype listens to GitHub notifications and optionally Feishu.

## What I would build differently

My practical takeaways are straightforward.

First, make intake durable before adding more agents. A clever router cannot process a task that vanished from RAM.

Second, enforce authorization in code. Prompt instructions are not an access-control system.

Third, deduplicate by a durable event ID. Restart boundaries are exactly where RAM-only deduplication fails.

Fourth, assume recovery can repeat side effects. Make external actions idempotent, or record an effect durably before and after execution with a reconciliation path.

Finally, budget for the tokens and latency. In this experiment, the most reliable design was also the slowest and least token-efficient.

Next I would run the real prototype on a throwaway GitHub repository, serve a stronger model on a GPU, increase the sample size, and run the missing coding-issue suite. That would test whether the same architecture still wins when model throughput is no longer the bottleneck.

For now, my answer is qualified: an always-on agent can keep working when I walk away, but only if its work exists somewhere more durable than the model's conversation.
