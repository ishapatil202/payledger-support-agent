# PayLedger Support Agent — Architecture

## System overview

```mermaid
flowchart TD
    FE["Next.js frontend (Vercel)<br/>chat · voice · observability drawer"]
    subgraph BE["FastAPI backend (Google Cloud Run)"]
        AG["Agent graph<br/>tools · guardrails · memory"]
        RS["Plan-aware search<br/>chunks filtered by plan"]
        AG --> RS
    end
    DB[("Postgres + pgvector (Neon)<br/>policy chunks · sessions · accounts · actions")]
    LLM["LLM providers<br/>primary + backup model"]
    SP["Speech services<br/>speech-to-text · text-to-speech"]
    FE -- "SSE stream" --> BE
    BE --> DB
    BE --> LLM
    BE --> SP
```

## One request through the agent graph

The graph has two nodes: **agent** (stream the LLM) and **tools** (run the requested tools). They loop until the LLM answers without calling a tool, or for at most 5 rounds.

1. **Load memory**: the session from Postgres (last 20 messages, verification, pending action) plus a short "session facts" note.
2. **Verify identity** (`verify_identity`): Account ID + admin email + Support PIN. Skipped for general questions. 3 failures lock access for 30 minutes.
3. **Account status** (`get_account_status`): plan, contract status computed from dates (active, renewal due, grace period, expired), invoices with recorded billing errors, incidents, recent payrolls.
4. **Tier docs** (`search_policies`): vector search over policy chunks, filtered to the customer's plan plus "All plans". The plan comes from verification, not from the LLM.
5. **Confidence gate**: if the best similarity is below 0.60, the tool result tells the model not to answer from it and to offer a specialist.
6. **Propose** (`propose_action`): validates a credit, correction, ticket or secure link with the rules in `policy.py`. Amounts come from records, not from the LLM. Nothing changes yet.
7. **Confirm** (`confirm_action`): only in a later turn, after the customer says yes. Idempotent: it returns a reference such as `CR-…`.
8. **Stream and trace**: tokens, step status, LLM and tool traces (latency, tokens, cost, PIN masked) stream to the UI over SSE.
9. **Save memory**, even when the turn is interrupted.

Chat and voice use the same graph and the same session, so memory is shared.

## Decisions

| # | Decision | Choice | Main alternative |
|---|---|---|---|
| 1 | Agent framework | LangGraph (Python) | Custom state machine |
| 2 | Voice approach | Pipeline: speech-to-text → same agent graph → text-to-speech | Speech-to-speech model (e.g. a realtime voice API) |
| 3 | Backend hosting | Google Cloud Run (Docker container, scale to zero, secrets in Secret Manager, budget alert) | Render |
| 4 | Database | Neon Postgres with pgvector | Supabase |
| 5 | Frontend hosting | Vercel | — |
| 6 | Models | Main: `gpt-4.1-mini` (OpenAI) · Backups: `openai/gpt-oss-120b` (Groq), then `gemini-3.8-flash` · Embeddings: `gemini-embedding-2` · Voice: `gpt-4o-mini-transcribe`, `gpt-4o-mini-tts` | Gemini as main (changed after 503 and timeout errors in testing) |
