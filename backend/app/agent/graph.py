"""The agent as a LangGraph state machine.

    START -> agent --(tool calls?)--> tools -> agent -> ... -> END
    agent --(final answer, no tool calls)--> END

- agent node: calls the LLM with the conversation and the tool list. The LLM either
  answers (streamed word by word) or asks for tools.
- tools node: runs the requested tools with code-enforced guardrails, streams a
  "step" event for each one, and adds the results to the conversation.
- The loop stops when the LLM answers, or after MAX_ROUNDS tool rounds
  (then the LLM must answer without tools).
"""

import asyncio
import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from app import llm
from app.agent import tools
from app.agent.prompts import TOOLS

MAX_ROUNDS = 5
LOW_CONFIDENCE_THRESHOLD = 0.60   # provisional; calibrated from evals in Step J
LOCK_MINUTES = 30

STEP_LABELS = {
    "verify_identity": "Verifying your identity",
    "get_account_status": "Checking your account and contract",
    "search_policies": "Searching {plan} policies",
    "propose_action": "Checking the request against policy",
    "confirm_action": "Carrying out the action",
    "escalate_to_human": "Creating a ticket for a specialist",
}


class AgentState(TypedDict):
    messages: list[dict]   # this turn's working conversation (system + history + new)
    session: dict          # persistent memory (see session.py)
    rounds: int            # tool rounds used this turn
    final_text: str        # what the customer has been shown this turn


# ---------- agent node ----------

async def agent_node(state: AgentState, config: RunnableConfig) -> dict:
    ctx = config["configurable"]
    use_tools = state["rounds"] < MAX_ROUNDS
    result = await llm.stream_chat(state["messages"], TOOLS if use_tools else None,
                                   ctx["emit"], ctx.get("faults"))
    message = {"role": "assistant", "content": result.text or None}
    if result.tool_calls:
        message["tool_calls"] = [
            {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
            for c in result.tool_calls
        ]
    return {"messages": state["messages"] + [message], "final_text": state["final_text"] + result.text}


def route_after_agent(state: AgentState) -> str:
    return "tools" if state["messages"][-1].get("tool_calls") else END


# ---------- tools node (guardrails live here, in code) ----------

def _masked(args: dict) -> dict:
    return {k: ("******" if k == "support_pin" else v) for k, v in args.items()}


def _run_tool(name: str, args: dict, session: dict, faults: set[str]) -> dict:
    """Run one tool. Every rule here is enforced by code, not by the prompt."""
    if f"tool_fail:{name}" in faults or "tool_fail:any" in faults:
        raise RuntimeError(f"{name} is temporarily unavailable (simulated failure)")

    verified = session.get("verified")
    now = datetime.now(timezone.utc)

    if name == "verify_identity":
        locked_until = session.get("locked_until")
        if locked_until and now < datetime.fromisoformat(locked_until):
            return {"verified": False, "locked": True,
                    "message": "Too many failed attempts. Support access is locked for 30 minutes. "
                               "The Support PIN can be reset in the dashboard."}
        given = [str(args.get(k, "")).strip() for k in ("account_id", "email", "support_pin")]
        if not all(given) or any(v.lower() in ("", "unknown", "n/a", "none") for v in given):
            # The model tried to verify before the customer gave details: not a failed attempt.
            return {"verified": False, "error": "Missing details. Ask the customer for their Account ID, "
                                                "admin email, and 6-digit Support PIN. Do not guess them."}
        result = tools.verify_identity(*given)
        if result["verified"]:
            account = tools.get_account_status(result["account_id"])
            session.update(failed_attempts=0, verified={
                **result, "plan": account["plan"], "email": args["email"].strip().lower()})
            result["next_step"] = ("Call get_account_status now, then search_policies for the rules that apply, "
                                   "before answering.")
        else:
            session["failed_attempts"] = session.get("failed_attempts", 0) + 1
            if session["failed_attempts"] >= 3:
                session["locked_until"] = (now + timedelta(minutes=LOCK_MINUTES)).isoformat()
                result["locked"] = True
                result["message"] += " Too many failed attempts: support access is locked for 30 minutes."
        return result

    if name == "search_policies":
        # Default: the customer's own plan, taken from verification (not from the LLM).
        # about_plan lets the agent look up another plan's public info (e.g. upgrade pricing);
        # results are labeled with the plan they apply to.
        about = args.get("about_plan") if args.get("about_plan") in ("starter", "business", "enterprise") else None
        if not about and verified:
            # Safety net in code: if the question names exactly one other plan, search that plan.
            mentioned = [p for p in ("starter", "business", "enterprise")
                         if re.search(rf"\b{p}\b", args.get("question", ""), re.IGNORECASE)]
            if len(mentioned) == 1 and mentioned[0] != verified["plan"]:
                about = mentioned[0]
                args["about_plan"] = about
        plan = about or (verified["plan"] if verified else None)
        result = tools.get_tier_docs(args.get("question", ""), plan)
        if about and verified and about != verified["plan"]:
            result["note"] = (f"These results describe the {about} plan, not the customer's "
                              f"{verified['plan']} plan. Do not apply them to the customer's account.")
        if result["top_similarity"] < LOW_CONFIDENCE_THRESHOLD:
            result["low_confidence"] = True
            result["instruction"] = ("No policy closely matches this question. Do not answer from these "
                                     "results; say you can't help with that here and offer a specialist.")
        return result

    if name == "escalate_to_human":
        proposal = {"account_id": verified["account_id"] if verified else "UNVERIFIED",
                    "action": "ticket", "proposal_id": tools.new_proposal_id(),
                    "params": {"ticket_type": "escalation", "reason": args.get("reason"),
                               "summary": args.get("summary")},
                    "summary": f"Escalation ticket: {args.get('reason')}"}
        return tools.execute_action(proposal, session_id=session.get("id", ""))

    # Everything below needs a verified customer.
    if not verified:
        return {"error": "The customer is not verified yet. Ask for Account ID, admin email, and Support PIN."}

    if name == "get_account_status":
        return tools.get_account_status(verified["account_id"])

    if name == "propose_action":
        params = args.get("params") or {}
        if isinstance(params, str):
            params = json.loads(params or "{}")
        pending = session.get("pending")
        if pending and pending["action"] == args.get("action") and all(
                str(pending["params"].get(k)) == str(v) for k, v in params.items() if k != "method"):
            # Same action already proposed earlier: keep it, so the customer's "yes" still counts.
            if params.get("method"):
                pending["params"]["method"] = params["method"]
            return {**pending, "note": "This action was already proposed and is waiting for confirmation."}
        proposal = tools.propose_action(verified["account_id"], verified["role"], verified["email"],
                                        args.get("action", ""), params)
        if proposal.get("allowed"):
            session["pending"], session["pending_turn"] = proposal, session["turn"]
        return proposal

    if name == "confirm_action":
        pending = session.get("pending")
        if not pending:
            return {"error": "There is no pending action to confirm."}
        if session.get("pending_turn") == session["turn"]:
            # The customer has not replied since the proposal: they cannot have confirmed it.
            return {"error": "Not allowed in this turn: the customer has not replied to this proposal yet. "
                             "Do not call confirm_action again now. Describe the action and ask the customer to confirm."}
        result = tools.execute_action(pending, session_id=session.get("id", ""))
        session["pending"], session["pending_turn"] = None, None
        return result

    return {"error": f"Unknown tool {name}"}


async def tools_node(state: AgentState, config: RunnableConfig) -> dict:
    ctx = config["configurable"]
    emit, faults = ctx["emit"], ctx.get("faults") or set()
    session = state["session"]
    messages = list(state["messages"])

    for call in state["messages"][-1]["tool_calls"]:
        name = call["function"]["name"]
        try:
            args = json.loads(call["function"]["arguments"] or "{}")
        except json.JSONDecodeError:
            args = {}
        plan = args.get("about_plan") or (session.get("verified") or {}).get("plan", "all")
        if name == "search_policies" and not args.get("about_plan") and session.get("verified"):
            named = [p for p in ("starter", "business", "enterprise")
                     if re.search(rf"\b{p}\b", args.get("question", ""), re.IGNORECASE)]
            if len(named) == 1:
                plan = named[0]
        label = STEP_LABELS.get(name, name).format(plan=plan.capitalize() if plan != "all" else "all")
        emit("step", {"id": call["id"], "tool": name, "label": label, "status": "running"})

        started = time.perf_counter()
        try:
            result = await asyncio.to_thread(_run_tool, name, args, session, faults)
            status = "error" if result.get("error") else "done"
        except Exception as error:  # a tool failed: tell the model so it can recover gracefully
            result = {"error": f"Tool failed: {error}. Apologize, and offer to connect a specialist."}
            status = "error"
        latency = round((time.perf_counter() - started) * 1000)

        emit("step", {"id": call["id"], "tool": name, "label": label, "status": status, "latency_ms": latency})
        emit("trace", {"type": "tool", "tool": name, "args": _masked(args), "latency_ms": latency,
                       "status": status, "result": result})
        messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result)})

    return {"messages": messages, "session": session, "rounds": state["rounds"] + 1}


# ---------- graph ----------

def build_graph():
    builder = StateGraph(AgentState)
    builder.add_node("agent", agent_node)
    builder.add_node("tools", tools_node)
    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", route_after_agent, {"tools": "tools", END: END})
    builder.add_edge("tools", "agent")
    return builder.compile()


GRAPH = build_graph()
