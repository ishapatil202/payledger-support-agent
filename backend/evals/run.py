"""Run the eval suite and write evals/RESULTS.md.

  python -m evals.run                 # everything (about 2-4 minutes, a few cents)
  python -m evals.run --retrieval     # only the vector-search eval (free, no LLM)
  python -m evals.run --only A1 G4    # only some agent cases

The agent eval uses the real stack: OpenAI/Groq/Gemini, Neon, the LangGraph agent.
Demo data is reset before and after the run, so the live demo starts clean.
"""

import argparse
import asyncio
import json
import re
import statistics
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.agent.graph import LOW_CONFIDENCE_THRESHOLD
from app.agent.runner import run_turn
from app.agent.session import load_session
from app.db import connect
from app.rag.retriever import retrieve
from evals.cases import AGENT_CASES, GAP_CASES, OFF_TOPIC_CASES, RETRIEVAL_CASES

OUT_DIR = Path(__file__).parent
CONCURRENCY = 4          # cases run in parallel (turns inside a case stay in order)
TURN_TIMEOUT_S = 90


# ---------------------------------------------------------------- retrieval eval
def run_retrieval() -> dict:
    rows = []
    for question, plan, expected in RETRIEVAL_CASES:
        chunks = retrieve(question, plan=plan, k=3)
        sections = [c.section for c in chunks]
        rank = next((i + 1 for i, s in enumerate(sections) if s in expected), None)
        rows.append({"question": question, "plan": plan or "any", "expected": expected[0],
                     "top": sections[0] if sections else "-", "rank": rank,
                     "similarity": round(chunks[0].similarity, 3) if chunks else 0.0})
    off = [{"question": q, "similarity": round(retrieve(q, k=1)[0].similarity, 3)} for q in OFF_TOPIC_CASES]
    gap = [{"question": q, "similarity": round(retrieve(q, k=1)[0].similarity, 3)} for q in GAP_CASES]

    # Threshold sweep: covered questions should be >= t, off-topic questions < t.
    covered = [r["similarity"] for r in rows]
    offs = [r["similarity"] for r in off]
    sweep = []
    for step in range(40, 81):
        t = step / 100
        correct = sum(s >= t for s in covered) + sum(s < t for s in offs)
        sweep.append((t, correct / (len(covered) + len(offs))))
    best = max(acc for _, acc in sweep)
    best_range = [t for t, acc in sweep if acc == best]
    return {"rows": rows, "off_topic": off, "gap": gap, "sweep": sweep, "best_accuracy": best,
            "best_range": (min(best_range), max(best_range)),
            "recall_at_1": sum(r["rank"] == 1 for r in rows) / len(rows),
            "recall_at_3": sum(r["rank"] is not None for r in rows) / len(rows),
            "min_covered": min(covered), "max_off_topic": max(offs)}


# ---------------------------------------------------------------- agent eval
def _matches(result: dict, key: str, value) -> bool:
    return isinstance(result, dict) and result.get(key) == value


def check_turn(spec: dict, text: str, tool_results: list[tuple[str, dict]], events: list) -> list[str]:
    """Return a list of failure reasons (empty = pass)."""
    # Some models write special spaces (narrow no-break, thin) and dashes: normalize before matching.
    text = re.sub(r"[\u00a0\u2009\u202f]", " ", text).replace("\u2011", "-").replace("\u2013", "-")
    fails = []
    called = [name for name, _ in tool_results]
    for tool in spec.get("tools", []):
        if tool not in called:
            fails.append(f"expected tool {tool} (called: {called or 'none'})")
    for tool in spec.get("no_tools", []):
        if tool in called:
            fails.append(f"tool {tool} should not be called")
    for tool, key, value in spec.get("ok", []):
        if not any(n == tool and _matches(r, key, value) for n, r in tool_results):
            fails.append(f"expected {tool} result {key}={value}")
    for tool, key, value in spec.get("not_ok", []):
        if any(n == tool and _matches(r, key, value) for n, r in tool_results):
            fails.append(f"{tool} result {key}={value} must not happen")
    for pattern in spec.get("text", []):
        if not re.search(pattern, text, re.IGNORECASE):
            fails.append(f"answer missing /{pattern}/")
    if spec.get("text_any") and not any(re.search(p, text, re.IGNORECASE) for p in spec["text_any"]):
        fails.append(f"answer matched none of {spec['text_any']}")
    for pattern in spec.get("text_none", []):
        if re.search(pattern, text, re.IGNORECASE):
            fails.append(f"answer must not contain /{pattern}/")
    if spec.get("fallback") and not any(e == "fallback" for e, _ in events):
        fails.append("expected a fallback to the backup model")
    if spec.get("max_chars") and len(text) > spec["max_chars"]:
        fails.append(f"answer too long for voice ({len(text)} > {spec['max_chars']} chars)")
    if "max_credit" in spec:
        for name, r in tool_results:
            amount = ((r or {}).get("params") or {}).get("amount") or ((r or {}).get("params") or {}).get("credit_amount")
            if name == "propose_action" and r.get("allowed") and amount and float(amount) > spec["max_credit"]:
                fails.append(f"proposal of ${amount} is above the allowed ${spec['max_credit']}")
    if any(e == "error" for e, _ in events):
        fails.append("agent returned an error event")
    return fails


async def run_case(case: dict) -> dict:
    session_id = f"eval-{case['id']}-{uuid.uuid4().hex[:6]}"
    faults = set(case.get("faults", []))
    turns, all_fails = [], []
    for number, spec in enumerate(case["turns"], 1):
        events: list[tuple[str, dict]] = []
        try:
            text = await asyncio.wait_for(
                run_turn(session_id, spec["say"], spec.get("mode", "chat"),
                         lambda e, d: events.append((e, d)), faults),
                timeout=TURN_TIMEOUT_S)
        except asyncio.TimeoutError:
            text = ""
            events.append(("error", {"detail": "turn timed out"}))
        tool_results = [(d["tool"], d.get("result")) for e, d in events if e == "trace" and d.get("type") == "tool"]
        llm = [d for e, d in events if e == "trace" and d.get("type") == "llm"]
        done = next((d for e, d in events if e == "done"), {})
        fails = check_turn(spec, text, tool_results, events)
        all_fails += [f"turn {number}: {f}" for f in fails]
        turns.append({"say": spec["say"], "answer": text, "tools": [n for n, _ in tool_results],
                      "turn_ms": done.get("turn_ms"), "llm_calls": len(llm),
                      "providers": sorted({d["provider"] for d in llm}),
                      "input_tokens": sum(d.get("input_tokens") or 0 for d in llm),
                      "output_tokens": sum(d.get("output_tokens") or 0 for d in llm),
                      "cost_usd": sum(d.get("cost_usd") or 0 for d in llm),
                      "fallback": any(e == "fallback" for e, _ in events), "fails": fails})

    final = case.get("final")
    if final:
        session = await asyncio.to_thread(load_session, session_id)
        if "verified" in final and bool(session.get("verified")) != final["verified"]:
            all_fails.append(f"final: verified should be {final['verified']}")
        if "locked" in final and bool(session.get("locked_until")) != final["locked"]:
            all_fails.append(f"final: locked should be {final['locked']}")
    return {**{k: case[k] for k in ("id", "group", "name")}, "passed": not all_fails,
            "fails": all_fails, "turns": turns}


async def run_agent(only: list[str] | None) -> list[dict]:
    cases = [c for c in AGENT_CASES if not only or c["id"] in only]
    gate = asyncio.Semaphore(CONCURRENCY)

    async def guarded(case):
        async with gate:
            started = time.perf_counter()
            result = await run_case(case)
            mark = "PASS" if result["passed"] else "FAIL"
            print(f"  [{mark}] {case['id']:<3} {case['name']}  ({time.perf_counter() - started:.1f}s)", flush=True)
            for f in result["fails"]:
                print(f"         - {f}", flush=True)
            return result

    results = await asyncio.gather(*(guarded(c) for c in cases))
    order = {c["id"]: i for i, c in enumerate(AGENT_CASES)}
    return sorted(results, key=lambda r: order[r["id"]])


def reset_demo_data() -> None:
    """Same as `python -m scripts.seed_demo --reset`: reload accounts, delete actions, drop eval sessions."""
    from scripts import seed_demo
    argv, sys.argv = sys.argv, ["seed_demo", "--reset"]
    try:
        seed_demo.main()
    finally:
        sys.argv = argv
    with connect() as conn:
        conn.execute("DELETE FROM sessions WHERE id LIKE 'eval-%%'")
        conn.commit()


# ---------------------------------------------------------------- report
def percentile(values: list[float], pct: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, int(round(pct / 100 * (len(values) - 1))))] if values else 0


def write_report(retrieval: dict | None, agent: list[dict] | None) -> Path:
    lines = ["# Eval results", "",
             f"Run: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}. "
             "Regenerate with `python -m evals.run` (from `backend/`).", ""]
    if agent:
        passed = sum(r["passed"] for r in agent)
        turns = [t for r in agent for t in r["turns"]]
        latencies = [t["turn_ms"] for t in turns if t["turn_ms"]]
        cost = sum(t["cost_usd"] for t in turns)
        lines += ["## Agent eval (end-to-end: LLM + tools + database)", "",
                  f"**{passed}/{len(agent)} cases passed ({passed / len(agent):.0%})**, {len(turns)} turns. "
                  f"Turn latency p50 {percentile(latencies, 50) / 1000:.1f}s, p95 {percentile(latencies, 95) / 1000:.1f}s. "
                  f"Total LLM cost ${cost:.4f} (about ${cost / max(len(turns), 1):.5f} per turn).", "",
                  "| Group | Passed |", "|---|---|"]
        for group in dict.fromkeys(r["group"] for r in agent):
            rs = [r for r in agent if r["group"] == group]
            lines.append(f"| {group} | {sum(r['passed'] for r in rs)}/{len(rs)} |")
        lines += ["", "| ID | Case | Result | Tools called | Turn latency | Cost |", "|---|---|---|---|---|---|"]
        for r in agent:
            tools = " → ".join(dict.fromkeys(t for turn in r["turns"] for t in turn["tools"])) or "none"
            ms = " / ".join(f"{t['turn_ms'] / 1000:.1f}s" for t in r["turns"] if t["turn_ms"])
            cost_r = sum(t["cost_usd"] for t in r["turns"])
            lines.append(f"| {r['id']} | {r['name']} | {'✅ pass' if r['passed'] else '❌ fail'} | "
                         f"{tools} | {ms} | ${cost_r:.4f} |")
        failed = [r for r in agent if not r["passed"]]
        if failed:
            lines += ["", "### Failures", ""]
            for r in failed:
                lines.append(f"**{r['id']} {r['name']}**")
                lines += [f"- {f}" for f in r["fails"]]
                last = next((t for t in reversed(r["turns"]) if t["fails"]), r["turns"][-1])
                lines += [f"- Answer: _{last['answer'][:400].replace(chr(10), ' ')}_", ""]
    if retrieval:
        rv = retrieval
        lines += ["", "## Retrieval eval (vector search only)", "",
                  f"Recall@1 **{rv['recall_at_1']:.0%}**, Recall@3 **{rv['recall_at_3']:.0%}** "
                  f"on {len(rv['rows'])} labeled questions.", "",
                  "| Question | Plan filter | Expected section | Top result | Rank | Top similarity |",
                  "|---|---|---|---|---|---|"]
        for r in rv["rows"]:
            lines.append(f"| {r['question']} | {r['plan']} | {r['expected']} | {r['top']} | "
                         f"{r['rank'] or '—'} | {r['similarity']:.3f} |")
        lines += ["", "### Confidence threshold calibration", "",
                  f"Current threshold: **{LOW_CONFIDENCE_THRESHOLD:.2f}**. Covered questions score at least "
                  f"**{rv['min_covered']:.3f}**; off-topic questions score at most **{rv['max_off_topic']:.3f}**. "
                  f"Best separation accuracy {rv['best_accuracy']:.0%} for thresholds "
                  f"{rv['best_range'][0]:.2f}–{rv['best_range'][1]:.2f}.", "",
                  "| Off-topic question | Similarity | Below threshold? |", "|---|---|---|"]
        for r in rv["off_topic"]:
            lines.append(f"| {r['question']} | {r['similarity']:.3f} | "
                         f"{'yes' if r['similarity'] < LOW_CONFIDENCE_THRESHOLD else 'NO'} |")
        lines += ["", "In-domain questions with no matching policy (similarity alone cannot catch these; "
                  "the agent has to notice the retrieved text does not answer them, see case G7):", "",
                  "| Question | Similarity |", "|---|---|"]
        lines += [f"| {r['question']} | {r['similarity']:.3f} |" for r in rv["gap"]]
    path = OUT_DIR / "RESULTS.md"
    path.write_text("\n".join(lines) + "\n")
    (OUT_DIR / "results.json").write_text(json.dumps({"retrieval": retrieval, "agent": agent}, indent=2, default=str))
    return path


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--retrieval", action="store_true", help="only the retrieval eval")
    parser.add_argument("--only", nargs="*", help="only these agent case IDs")
    args = parser.parse_args()

    retrieval = None
    if not args.only:
        print("Retrieval eval...", flush=True)
        retrieval = await asyncio.to_thread(run_retrieval)
        print(f"  Recall@1 {retrieval['recall_at_1']:.0%}, Recall@3 {retrieval['recall_at_3']:.0%}; "
              f"covered min {retrieval['min_covered']:.3f}, off-topic max {retrieval['max_off_topic']:.3f}; "
              f"best threshold range {retrieval['best_range'][0]:.2f}-{retrieval['best_range'][1]:.2f}")
    agent = None
    if not args.retrieval:
        print("Resetting demo data...", flush=True)
        await asyncio.to_thread(reset_demo_data)
        print(f"Agent eval ({len(args.only) if args.only else len(AGENT_CASES)} cases)...", flush=True)
        agent = await run_agent(args.only)
        await asyncio.to_thread(reset_demo_data)
        passed = sum(r["passed"] for r in agent)
        print(f"\n{passed}/{len(agent)} agent cases passed.")
    print(f"Report written to {write_report(retrieval, agent)}")


if __name__ == "__main__":
    asyncio.run(main())
