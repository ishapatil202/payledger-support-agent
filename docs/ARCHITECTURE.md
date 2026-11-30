# PayLedger Support Agent — Architecture (Step B draft)

Status: all decisions confirmed (Step C).

## System overview

```mermaid
flowchart TD
    FE["Next.js frontend (Vercel)<br/>chat · voice · observability drawer"]
    subgraph BE["FastAPI backend (Google Cloud Run)"]
        AG["Agent graph<br/>tools · guardrails · memory"]
        RS["Plan-aware search<br/>chunks filtered by plan"]
        AG --> RS
    end
    DB[("Postgres + pgvector (Neon)<br/>policy chunks · sessions · traces")]
    LLM["LLM providers<br/>primary + backup model"]
    SP["Speech services<br/>speech-to-text · text-to-speech"]
    FE -- "SSE stream" --> BE
    BE --> DB
    BE --> LLM
    BE --> SP
```

## One request through the agent graph

1. **Understand** — classify the message: general policy question, account-specific request, or out of scope.
2. **Verify identity** (`verify_identity`) — Account ID + admin email + Support PIN. Skipped for general questions.
3. **Account status** (`get_account_status`) — plan, contract status (computed from dates), invoices, incidents.
4. **Tier docs** (`get_tier_docs`) — vector search over policy chunks, filtered to the customer's plan + "All plans".
5. **Confidence gate** — if search confidence is below the threshold, or the question is out of scope, escalate.
6. **Draft answer** — LLM writes the answer using only the retrieved chunks and tool results.
7. **Verify answer** — second check: every number and promise in the draft must come from a chunk or tool result.
8. **Confirm, then act** (`execute_action`) — risky actions (credits, corrections) need the customer's "yes" first.
9. **Stream + trace** — answer and every step stream to the UI; latency, tokens and cost are logged per step.

Chat and voice use the same graph and the same session, so memory is shared.

## Decisions

| # | Decision | Choice | Main alternative |
|---|---|---|---|
| 1 | Agent framework | LangGraph (Python) | Custom state machine |
| 2 | Voice approach | Pipeline: speech-to-text → same agent graph → text-to-speech | Speech-to-speech model (e.g. a realtime voice API) |
| 3 | Backend hosting | Google Cloud Run (free tier, Docker container, $1 budget alert) | Render (free hours shared with GetPaid) |
| 4 | Database | Neon Postgres with pgvector | Supabase |
| 5 | Frontend hosting | Vercel | — |
| 6 | Models | Main: `gemini-3.8-flash` (Gemini free tier) · Embeddings: `gemini-embedding-2` · Backup: `openai/gpt-oss-120b` on Groq (free tier) | OpenAI paid API |
