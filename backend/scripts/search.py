"""Try plan-aware search from the terminal, before any chat model is involved.

Examples (run from the backend folder):
  python -m scripts.search "How much does a paycheck correction cost?" --plan starter
  python -m scripts.search "How much does a paycheck correction cost?" --plan business
  python -m scripts.search "What does the Business plan cost?"
"""

import argparse

from app.rag.retriever import retrieve


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("question")
    parser.add_argument("--plan", choices=["starter", "business", "enterprise"], default=None)
    parser.add_argument("-k", type=int, default=5)
    args = parser.parse_args()

    print(f'\nQuestion: "{args.question}"   plan filter: {args.plan or "none"}\n')
    for rank, chunk in enumerate(retrieve(args.question, plan=args.plan, k=args.k), start=1):
        print(f"{rank}. [{chunk.similarity:.3f}] {chunk.doc_title} — {chunk.section}  "
              f"(applies to: {', '.join(chunk.plans)})")


if __name__ == "__main__":
    main()
