# PayLedger Support Agent

A full-stack customer support AI agent for **PayLedger**, a fictional B2B payroll platform (Starter, Business and Enterprise plans, with contracts that can be active, due for renewal, in a grace period, or expired).

It answers policy questions with RAG, verifies the customer, reads their account, applies plan-specific rules, and takes real (simulated) actions such as billing credits, SLA service credits, paycheck corrections and tickets. It works over **streaming chat** and **live voice with interruption**, and every step is visible in an **observability drawer**.

**Live demo:** https://payledger-support.vercel.app 

> The demo accounts and their PINs are listed in the app's demo panel and in [`data/DEMO_SCENARIOS.md`](data/DEMO_SCENARIOS.md). All companies, people and data are fictional.

## What makes it different

Payroll support is a domain where a wrong answer costs real money, so the design principle is **the LLM proposes, the code decides**:

- **Money is never decided by the LLM.** Credit amounts come from the billing record, SLA credits from the outage minutes, and fees and limits from pure Python functions in `policy.py` (unit-tested).
- **Every guardrail is enforced in code, not only in the prompt.** Verification gates, PIN lockout, two-phase confirmation, duplicate-credit protection and plan-filtered retrieval all live in the tool layer.
- **An eval suite proves it.** 26 end-to-end conversations plus a retrieval benchmark. The first runs caught 5 real bugs, which are described in [Evals](#evals).

## Features against the brief

| Requirement | How it is met |
|---|---|
| React/Next.js chat with SSE and live step status | Next.js 16 + React 19. The answer streams token by token over SSE, and each tool call appears as a live step ("Verifying identity… ✓") |
| Real-time voice toggle, waveform, live transcript, interruption | Browser voice-activity detection → speech-to-text → **the same agent** → sentence-by-sentence text-to-speech. Canvas waveform, live interim transcript, and barge-in: talking over the agent stops playback and cancels the turn |
| Observability drawer | Per turn: LLM prompt trace, tool inputs and outputs (PIN masked), latency per step, time to first token, tokens, estimated cost, which provider answered, fallbacks |
| Vector DB RAG over support policies | 10 policy documents → 48 chunks in **Postgres + pgvector (Neon)**, filtered by the customer's plan |
| Confidence threshold and escalation | Best match below **0.60** cosine similarity → the agent must not answer from it and offers a human. The threshold is calibrated by the eval (below) |
| 3+ chained tools | **LangGraph** state graph: `verify_identity` → `get_account_status` → `search_policies` (tier-specific docs) → `propose_action` → `confirm_action`, plus `escalate_to_human` |
| Fallbacks for timeouts, rate limits and tool failures | Provider chain OpenAI → Groq → Gemini. Rate limits are retried after `Retry-After`. Tool errors are returned to the model so it can apologize and escalate. All three can be **simulated from the drawer** |
| Session memory across chat and voice | One session per browser, stored in Postgres. Verify in chat, switch to voice, and it still knows you |

## Architecture

```mermaid
flowchart LR
    subgraph FE["Next.js frontend · Vercel"]
        CHAT["Chat (SSE)"]
        VOICE["Voice: VAD, waveform, barge-in"]
        OBS["Observability drawer"]
    end
    subgraph BE["FastAPI backend · Google Cloud Run"]
        API["/api/chat (SSE)<br/>/api/transcribe · /api/tts"]
        G["LangGraph agent<br/>agent ⇄ tools loop"]
        T["Tools + guardrails<br/>policy.py rules"]
        R["Plan-aware retriever"]
        API --> G --> T --> R
    end
    DB[("Neon Postgres + pgvector<br/>policy chunks · sessions · accounts · actions")]
    LLM["LLMs: gpt-4.1-mini<br/>→ Groq gpt-oss-120b → Gemini"]
    SPEECH["OpenAI speech<br/>gpt-4o-mini-transcribe / -tts"]
    CHAT & OBS --> API
    VOICE --> API
    T --> DB
    R --> DB
    G --> LLM
    API --> SPEECH
```

**One turn:**

1. The frontend POSTs `{session_id, message, mode}` to `/api/chat` and reads an SSE stream of `step`, `token`, `trace`, `fallback`, `notice` and `done` events.
2. `runner.run_turn` loads the session (last 20 messages, verification, pending action) and adds a short "session facts" note, so the model knows who is verified without re-reading old tool output.
3. The LangGraph loop runs: the **agent node** streams the LLM; if it calls tools, the **tools node** runs each one through `_run_tool`, where every rule is enforced, and loops back. It stops after at most 5 rounds.
4. The session is saved, even if the customer interrupts (the partial answer is kept and marked `[interrupted]`).

Voice is not a separate agent. It is the same `/api/chat` call with `mode="voice"`, which only adds "answer in 1–3 short spoken sentences." That is why memory is shared for free.

More detail: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## RAG and chunking choices

- **One chunk per `##` section.** The policies are written as short sections (about 40–150 words) that each state one rule, so a section is already a complete answer unit. Fixed-size chunking would split rules such as a fee table from its conditions.
- **Contextual header.** Each chunk is embedded as `document title — section title` followed by the body, so a short section like "Starter corrections" still carries its topic.
- **Plan metadata.** Every section has an `Applies to:` line, parsed into a `plans` array. The search filters with `plans && ARRAY[plan, 'all']`, so **a Starter customer never receives Enterprise rules**. The plan comes from verification, not from the LLM. The agent can ask about another plan explicitly (`about_plan`, for "what would Business cost?"), and those results are labeled "not your plan."
- **Embeddings:** `gemini-embedding-2` at 768 dimensions, with separate document and query task types. Cosine distance in pgvector. 48 chunks is small, so exact search is used (no index needed).
- **Idempotent ingestion:** chunks are keyed by a content hash, so re-running `ingest` only re-embeds what changed.
- **Confidence gate:** if the best similarity is below 0.60, the tool result tells the model not to answer from it and to offer a specialist.

## Guardrails (all enforced in code)

| Guardrail | Where |
|---|---|
| Account tools refuse to run until identity is verified (Account ID + admin email + 6-digit PIN, constant-time compare) | `graph._run_tool` |
| 3 failed attempts lock support access for 30 minutes. Empty or guessed arguments are rejected without counting as an attempt | `graph._run_tool` |
| Two-phase actions: `propose_action` validates and changes nothing; `confirm_action` only works in a **later** turn than the proposal | `graph._run_tool` |
| Credit amount comes from the billing record; the LLM cannot send one | `tools.propose_action` |
| Support approves at most $100 and only within 60 days. Above that, a billing-review ticket | `policy.check_billing_credit` |
| The same invoice or outage cannot be credited twice; executing a proposal twice returns the same reference | `tools.propose_action`, `execute_action` |
| Role limits: a Payroll Admin cannot cancel or change the plan | `tools`, policies |
| Bank details are never changed in chat; a secure dashboard link is offered instead | prompt + `secure_link` action |
| No tax or legal advice; employees are sent to their employer; off-topic questions are declined | prompt + policies |
| Tool output is treated as data, never as instructions (prompt-injection defense) | prompt + code checks above |

## Resilience

- **LLM fallback chain:** `gpt-4.1-mini` (OpenAI) → `openai/gpt-oss-120b` (Groq) → `gemini-3.8-flash`, with a 25 s timeout. A fallback is shown in the UI and the drawer.
- **Rate limits:** if the provider sends `Retry-After` of 12 s or less, the call waits and retries once; otherwise it falls back.
- **Tool failures:** caught per tool and returned to the model as an error, so it apologizes and offers a specialist instead of crashing.
- **Interruptions:** if the client disconnects (voice barge-in or a new message), the turn is cancelled and the session is still saved (`asyncio.shield`).
- **Fault injection:** the drawer has toggles for `llm_timeout`, `llm_rate_limit` and `tool_fail:any`, so all of this can be shown live.

## Evals

```bash
cd backend && python -m evals.run          # about 2 minutes, about $0.05
python -m evals.run --retrieval            # retrieval only, free
python -m evals.run --only A1 G4           # selected cases
```

Each case is a real multi-turn conversation through the full stack. Checks are mostly on **tool results** (for example, "no `confirm_action` returned `status: done`"), not only on the answer's wording, so they stay reliable even though the LLM phrases things differently every run. Demo data is reset before and after. Full report: [`backend/evals/RESULTS.md`](backend/evals/RESULTS.md).

| | Result |
|---|---|
| Agent cases | **25/26 passed (96%)**: Policy 5/5, Account flows 7/8, Guardrails 9/9, Resilience 3/3, Memory 1/1 |
| Retrieval | Recall@1 **100%**, Recall@3 **100%** on 18 labeled questions |
| Latency | p50 **3.7 s**, p95 **8.0 s** per turn (multi-tool turns are the slow ones) |
| Cost | about **$0.0016 per turn** on `gpt-4.1-mini` |

**Threshold calibration.** Every covered question scored at least **0.723**; every off-topic question (recipes, sports, weather…) scored at most **0.578**. Any threshold from 0.58 to 0.72 separates them perfectly, and **0.60** sits at the low end, so real questions are never wrongly refused. One limitation: in-domain questions with no policy ("Can I pay employees in Bitcoin?") score about 0.65–0.70, so similarity alone cannot catch them. The prompt rule "if the results don't explicitly answer it, say you don't know" handles those, and case G7 tests it.

**Bugs the evals found (and the fixes):**

1. **Made-up money.** The agent proposed a **$45** credit for a **$94** duplicate charge. It passed the policy check because $45 is under the $100 limit. Fix: the amount comes from the billing record, and the LLM no longer sends it. Validating limits was not enough; the value itself must come from the system of record.
2. **Wrong team for Enterprise renewals.** The agent skipped the policy lookup and offered a billing-team ticket; the policy says the account manager handles it. Fix: a stronger prompt, plus a "next step: get_account_status, then search_policies" hint inside the verification result, which the model follows more reliably than the system prompt alone.
3. **A knowledge-base bug, not a model bug.** The reactivation rule sat in a section labeled `Applies to: Business, Enterprise`, so plan filtering correctly hid it from a Starter customer. Fix: moved it to the all-plans section, and added computed `read_only_until` and `reactivate_until` dates.
4. **Invented policy.** "Does PayLedger support Bitcoin?" got a confident "No." Fix: "not in the documents" now means "I don't have that information," never "we don't."
5. **Missing reference numbers** after a confirmed action.

**The remaining failure (A1, turn 3):** when asked to credit the same invoice a second time, the agent declines from conversation memory with vague wording instead of calling the tool, which would cite the earlier reference. The money is safe, because the duplicate check is in code, but the answer could be clearer. LLM evals are not perfectly repeatable, so a case can pass in one run and fail in the next; the reported numbers are from a single full run.

## Trade-offs and decisions

| Decision | Why | Cost of the choice |
|---|---|---|
| **LangGraph** over a hand-written loop | Explicit agent ⇄ tools graph, state passed between nodes, a recursion limit, easy to extend (for example a verification node) | One more dependency; the graph is simple enough that a custom loop would also work |
| **Pipeline voice** (STT → same agent → TTS) over a speech-to-speech realtime model | One agent, one set of guardrails, one session for chat and voice; every tool call stays visible and testable | About 1–2 s more latency than a realtime model; interruption had to be built by hand |
| **Sentence-by-sentence TTS** | The first sentence starts playing while the rest is still being generated | More TTS requests |
| **Barge-in tuning** | Speaker echo was interrupting the agent itself. Fixed with a 700 ms grace period, an echo-adaptive threshold, and 400 ms of sustained speech before interrupting | A very quiet interruption in the first 0.7 s is ignored |
| **OpenAI as primary**, Groq and Gemini as backups | Started on Gemini's free tier; in testing it returned 503 "high demand" and timeouts, and Groq's free tier hit its tokens-per-minute limit. `gpt-4.1-mini` is reliable at about $0.0016 per turn | Small paid cost; backups keep the free tiers useful |
| **Gemini tool history is flattened to text** on fallback | Gemini 3 requires "thought signatures" on replayed tool calls, which other providers' history does not have | Gemini sees earlier tool results as text, not structured calls |
| **Neon Postgres + pgvector** for vectors, sessions, accounts and actions | One database for everything, real SQL filtering by plan, free tier | Not a dedicated vector DB; fine at this scale |
| **Cloud Run + Vercel** | Scale-to-zero container with secrets in Secret Manager and a budget alert; Vercel for the Next.js frontend | The first request after idle is a cold start (a few seconds) |
| **Session stores messages and facts, not raw tool output** | Account data is fetched fresh each turn, so it is never stale; history stays small (last 20 messages) | One extra database read per turn |

**What I would add next:** a second-pass verifier that checks every number in the answer against the tool results; streaming STT for lower voice latency; a reranker if the knowledge base grows; and auth with per-tenant data instead of demo accounts.

## Run it locally

Requirements: Python 3.12, Node 20+, a Neon database (free), and an OpenAI API key (Groq and Gemini keys are optional backups, but Gemini is used for embeddings).

```bash
# Backend
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env               # fill in the keys and DATABASE_URL
python -m scripts.ingest           # chunk + embed the policies into pgvector
python -m scripts.seed_demo        # load the 6 demo accounts
uvicorn app.main:app --reload --port 8080

# Frontend (new terminal)
cd frontend
npm install
cp .env.example .env.local         # NEXT_PUBLIC_API_URL=http://localhost:8080
npm run dev                        # http://localhost:3000
```

Useful scripts: `python -m scripts.chat_cli` (chat in the terminal), `python -m scripts.search "question" --plan starter` (inspect retrieval), `python -m pytest` (policy unit tests), `python -m scripts.seed_demo --reset` (clear executed actions).

**Deploy:** `backend/deploy.sh` stores the keys in Secret Manager and deploys to Cloud Run; the frontend deploys with `npx vercel --prod` and `NEXT_PUBLIC_API_URL` set to the Cloud Run URL.

## Repository layout

| Path | What it holds |
|---|---|
| `backend/app/agent/` | LangGraph graph, tools, guardrails (`graph.py`), policy rules (`policy.py`), prompts, sessions, turn runner |
| `backend/app/rag/` | Chunker, embeddings, plan-aware retriever |
| `backend/app/llm.py` | Provider chain, streaming, fallbacks, cost estimates |
| `backend/app/voice.py` | Speech-to-text and text-to-speech |
| `backend/evals/` | Eval cases, runner, latest `RESULTS.md` |
| `frontend/` | Next.js app: chat, voice (`lib/voice.ts`), observability drawer |
| `knowledge_base/` | 10 PayLedger policy documents |
| `data/` | Demo accounts (dates stored as offsets from today, so statuses never go stale) and scenarios |
| `docs/` | Architecture notes |

## License

[MIT](LICENSE) © 2026 Isha Patil
