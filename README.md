# PayLedger Support Agent

A full-stack customer support AI agent for **PayLedger**, a fictional B2B payroll platform. Streaming chat and live voice, RAG over plan-specific policies, multi-step tool orchestration with LangGraph, guardrails, observability, and evals.

> Work in progress. Full README (architecture, chunking choices, trade-offs, eval results) comes in Step K.

## Repository layout

| Folder | What it holds |
|---|---|
| `backend/` | FastAPI service (agent, tools, retrieval), deployed on Google Cloud Run |
| `frontend/` | Next.js app (chat, voice, observability drawer), deployed on Vercel |
| `knowledge_base/` | PayLedger policy documents the agent retrieves from |
| `data/` | Mock customer accounts and demo scenarios |
| `docs/` | Architecture and design decisions |
