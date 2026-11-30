"""Run one conversation turn: load memory -> run the graph -> save memory."""

import asyncio
import time
from datetime import datetime, timezone

from app.agent.graph import GRAPH
from app.agent.policy import today
from app.agent.prompts import SYSTEM_PROMPT
from app.agent.session import load_session, save_session
from app.llm import Emit


def _session_note(session: dict) -> str:
    """Facts the model needs from earlier turns (raw tool outputs are not kept)."""
    verified = session.get("verified")
    lines = []
    if verified:
        lines.append(f"The customer is verified: {verified['admin_name']} ({verified['role']}) of "
                     f"{verified['company_name']}, account {verified['account_id']}, plan {verified['plan']}.")
    else:
        lines.append("The customer is not verified yet.")
    if session.get("pending"):
        lines.append(f"Pending action awaiting the customer's confirmation: {session['pending']['summary']}")
    return "Session facts: " + " ".join(lines)


async def run_turn(session_id: str, user_message: str, mode: str, emit: Emit,
                   faults: set[str] | None = None) -> str:
    session = await asyncio.to_thread(load_session, session_id)
    session["id"] = session_id
    session["turn"] = session.get("turn", 0) + 1

    shown = []

    def capture(event: str, data: dict) -> None:
        if event == "token":
            shown.append(data["text"])
        emit(event, data)

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT.format(today=today().isoformat())},
        {"role": "system", "content": _session_note(session) + (
            " The customer is talking by voice: answer in 1-3 short spoken sentences, no lists."
            if mode == "voice" else "")},
        *[{"role": m["role"], "content": m["content"]} for m in session["history"]],
        {"role": "user", "content": user_message},
    ]
    started = time.perf_counter()
    stamp = datetime.now(timezone.utc).isoformat()
    session["history"].append({"role": "user", "content": user_message, "mode": mode, "at": stamp})

    try:
        state = await GRAPH.ainvoke(
            {"messages": messages, "session": session, "rounds": 0, "final_text": ""},
            config={"configurable": {"emit": capture, "faults": faults or set()}, "recursion_limit": 30},
        )
        session, answer = state["session"], state["final_text"].strip()
        if not answer:
            answer = "Sorry, I couldn't put together an answer. Would you like me to connect you with a specialist?"
            emit("token", {"text": answer})
        session["history"].append({"role": "assistant", "content": answer, "mode": mode})
        verified = session.get("verified")
        emit("done", {"text": answer, "turn_ms": round((time.perf_counter() - started) * 1000),
                      "customer": {k: verified[k] for k in ("admin_name", "company_name", "plan", "role")}
                      if verified else None,
                      "pending": (session.get("pending") or {}).get("summary")})
        return answer
    except asyncio.CancelledError:
        # The customer interrupted (voice barge-in or a new message): keep what they heard.
        partial = "".join(shown).strip()
        if partial:
            session["history"].append({"role": "assistant", "content": partial + " [interrupted]", "mode": mode})
        raise
    except Exception as error:
        message = ("Sorry, I'm having trouble right now. Please try again in a moment, "
                   "or I can connect you with a specialist.")
        emit("error", {"message": message, "detail": str(error)[:300]})
        session["history"].append({"role": "assistant", "content": message, "mode": mode})
        return message
    finally:
        await asyncio.shield(asyncio.to_thread(save_session, session_id, session))
