"""Chat with the agent in the terminal (before the web UI exists).

  python -m scripts.chat_cli
Type 'quit' to stop. Each run starts a new session.
"""

import asyncio
import uuid

from app.agent.runner import run_turn


def printer(event: str, data: dict) -> None:
    if event == "token":
        print(data["text"], end="", flush=True)
    elif event == "step":
        mark = {"running": "...", "done": "OK", "error": "FAILED"}[data["status"]]
        print(f"\n   [{mark}] {data['label']}", end="" if data["status"] == "running" else "\n", flush=True)
    elif event == "fallback":
        print(f"\n   [fallback] {data['from']} failed ({data['reason']}), switching to backup model\n")
    elif event == "notice":
        print(f"\n   [notice] {data['message']}")
    elif event == "error":
        print(f"\n   [error] {data['detail']}")


async def main() -> None:
    session_id = "cli-" + uuid.uuid4().hex[:8]
    print(f"PayLedger support (session {session_id}). Type 'quit' to stop.\n")
    while True:
        message = input("\nYou: ").strip()
        if message.lower() in ("quit", "exit"):
            break
        if message:
            print("Agent: ", end="")
            await run_turn(session_id, message, "chat", printer)
            print()


if __name__ == "__main__":
    asyncio.run(main())
