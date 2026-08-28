# ContextSync

Git for context, not code. A shared, versioned context store that several developers'
AI agents pull from and push to, so the second person on a feature starts with the
first person's decisions instead of an empty room.

This is the **vertical slice**: session log → extraction → three-tier merge → conflict
→ pull, working end to end. No dashboard yet.

## Run it

```bash
cp .env.example .env      # fill in LLM_API_KEY
docker compose up
```

| Service | URL |
|---|---|
| dashboard | http://localhost:8000 |
| core API | http://localhost:8000/api (docs at `/docs`) |
| MCP server | http://localhost:8081/mcp |
| postgres | localhost:5433 |

Source is bind-mounted with `--reload` / `tsx watch`, so edits to a prompt or a merge
rule take effect in about a second. No rebuild.

## See it work

```bash
python3 scripts/demo.py               # full path, needs LLM_API_KEY
python3 scripts/demo.py --structured  # merge engine only, no key needed
```

This runs §9 of the architecture doc: user1 picks Stripe + Redis, user2 picks PayPal +
PostgreSQL 30 minutes later, two conflicts get raised, one gets resolved.

## Dashboard

A single self-contained page at `dashboard/index.html`, served by core at `/`. No build
step, no fourth container — it is bind-mounted, so an edit is one refresh away. Polls
every 4s; the amber button pauses it.

Scope tabs across the top, conflicts first with side-by-side A/B and one-click resolve,
then the atom table in the order an agent receives it. A scope tab shows a green dot when
it is clean and a salmon square when something is disputed.

Deliberately not React+Vite. That earns its keep when the DAG explorer arrives and wants
a graph library; for a table and a resolve button it is a toolchain with nothing to do.
`dashboard/` is where a Vite app would go if you outgrow this.

## Connect an agent

```bash
claude mcp add --transport http contextsync http://localhost:8081/mcp
```

Four tools appear: `context_pull`, `context_propose`, `context_status`, `context_resolve`.
(Underscores rather than the spec's dots — clients namespace tool names into identifiers
and a dot doesn't survive that everywhere.)

`context_pull` returns grouped markdown rather than JSON, with conflicts first. An agent
about to act on a disputed decision needs to know that before anything else.

## Any LLM provider

Nothing here imports a vendor SDK. The code speaks OpenAI-compatible
`/chat/completions`, which covers OpenRouter, OpenAI, Groq, Together, DeepSeek, Mistral,
xAI, Gemini's compat endpoint, Ollama, LM Studio and vLLM. Switching provider is three
lines of `.env`:

```
LLM_BASE_URL=https://openrouter.ai/api/v1
LLM_API_KEY=sk-or-v1-...
EXTRACTION_MODEL=minimax/minimax-m3:free
CLASSIFIER_MODEL=minimax/minimax-m3:free
```

Currently pointed at OpenRouter's free tier, which costs nothing and is rate-limited.
Extraction is the quality-critical call — move it to a stronger model the moment you have
credits. The classifier only answers SAME/DIFFERENT and can stay cheap.

OpenRouter lets you A/B extraction models by editing one line, which is the tuning loop
§10 of the doc calls for.

## How the merge works

Every atom is keyed `(scope, subject)`. A partial unique index on `status='active'` makes
"two current answers for the same subject" unrepresentable, and turns conflict detection
into one index lookup.

**Tier 1** — no active atom for this subject, or identical value. Auto-merge.

**Tier 2** — values disagree, a deterministic rule decides:
`team_agreed` > `human_confirmed` > `agent_asserted`; `repo:` scope > `feature:` > `branch:`;
two `task_state` atoms are progress reports, so the newer one simply wins.

**Tier 3** — no rule applies. Ask a model whether the two statements actually contradict
or are the same claim worded differently. Same claim → take the newer phrasing. Real
contradiction → open a conflict.

Two deliberate choices in there:

- **A conflict never unseats the incumbent.** The existing atom stays `active`; the
  challenger is stored as `proposed`. The shared context always has exactly one current
  answer per subject, even while people argue about it.
- **The classifier fails closed.** If the LLM is unreachable, the merge reports a conflict
  rather than silently overwriting someone's decision.

## Subject-namespace convergence

§10.4 of the doc names the real risk: if one agent writes `auth.method` and another writes
`authentication.strategy`, the conflict is never detected and the whole system quietly
does nothing. Two defenses:

1. `normalize_subject()` — lowercase, dot-separated, punctuation stripped.
2. The extraction prompt is fed the subjects the scope already uses and told to reuse them
   verbatim. The vocabulary converges instead of fragmenting.

Whether that's *enough* is the first thing to measure.

## Layout

```
core/                 Python 3.12 · FastAPI · asyncpg
  schema.sql          idempotent, applied on every startup
  app/llm.py          the only file that talks to a model
  app/services/
    extraction.py     session log -> atoms
    merge_engine.py   the three tiers
  app/routers/        atoms · commits · conflicts · scopes
mcp-server/           TypeScript · streamable HTTP
  src/server.ts       the four tools
  src/render.ts       atoms -> markdown an agent can read
scripts/demo.py       the §9 two-dev scenario
```

## What the first real runs taught us

Three failures showed up the moment real extraction ran, all fixed, all worth knowing:

1. **Subjects encoded the answer.** The extractor produced `integrations.stripe.payments`.
   A teammate choosing PayPal writes `integrations.paypal.payments`, the keys never
   collide, and the disagreement is invisible — the silent failure that would kill this
   product. The prompt now says, at length: the subject names the QUESTION, never the
   ANSWER.
2. **The vocabulary hint became a conflict factory.** Feeding known subjects to the
   extractor to encourage reuse made it treat the list as a checklist and emit atoms like
   "no discount logic was discussed" — which then contradicted a teammate's real work.
   Three false conflicts out of four. The prompt now forbids absence atoms outright.
3. **The classifier was asked the wrong question.** "Do these contradict?" got
   "COMPATIBLE — implementing Stripe does not exclude implementing PayPal." True, and
   useless. Because the subject key already establishes these are two answers to one
   question, the classifier is now asked whether B is the SAME answer as A reworded, and
   defaults to DIFFERENT when unsure. A false positive costs a human five seconds; a
   false negative silently destroys a decision.

After all three: the §9 scenario produces exactly two conflicts, both real, zero false
positives — on a free model.

## Not built yet

Dashboard (React conflict queue + DAG explorer), WebSocket live updates, API-key auth,
alembic migrations, the `ctx` CLI, cross-scope inheritance (a `branch:` pull currently
does not see `repo:` atoms).
