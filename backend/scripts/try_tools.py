"""Run the four tools against the demo accounts (no LLM yet).

  python -m scripts.try_tools
"""

import json

from app.agent.tools import execute_action, get_account_status, get_tier_docs, propose_action, verify_identity


def show(title: str, data: dict) -> None:
    print(f"\n=== {title} ===")
    print(json.dumps(data, indent=2)[:1500])


def main() -> None:
    show("1a. verify_identity — Sunrise, correct details",
         verify_identity("PL-10421", "maria@sunrisebakery.example", "482913"))
    show("1b. verify_identity — wrong PIN (same message for any wrong field)",
         verify_identity("PL-10421", "maria@sunrisebakery.example", "000000"))

    status = get_account_status("PL-10421")
    show("2a. get_account_status — Sunrise (contract + invoices)",
         {k: status[k] for k in ("plan", "contract", "invoices", "corrections_used_this_quarter")})
    for account_id in ("PL-20933", "PL-10876", "PL-30458"):
        s = get_account_status(account_id)
        show(f"2b. contract status — {s['company_name']}", s["contract"])

    docs = get_tier_docs("I was charged twice this month", plan="starter", k=3)
    show("3. get_tier_docs — Starter, 'charged twice'",
         {"top_similarity": docs["top_similarity"], "titles": [c["title"] for c in docs["chunks"]]})

    show("4a. propose — Sunrise $94 duplicate (allowed, under $100)",
         p1 := propose_action("PL-10421", "owner", "maria@sunrisebakery.example", "billing_credit",
                              {"invoice_id": "INV-10421-0032", "amount": 94.00, "method": "credit"}))
    show("4b. propose — Greenleaf $129.60 overcharge (blocked: over $100)",
         propose_action("PL-20587", "owner", "james@greenleafdental.example", "billing_credit",
                        {"invoice_id": "INV-20587-0007", "amount": 129.60}))
    show("4c. propose — Northbay SLA credit (amount computed by code)",
         propose_action("PL-30112", "owner", "aisha@northbaylogistics.example", "sla_credit",
                        {"incident_id": "INC-7781"}))
    show("4d. propose — Sunrise SLA credit (blocked: not Enterprise)",
         propose_action("PL-10421", "owner", "maria@sunrisebakery.example", "sla_credit",
                        {"incident_id": "INC-7781"}))
    show("4e. propose — Sunrise paycheck correction ($25: free one already used)",
         propose_action("PL-10421", "owner", "maria@sunrisebakery.example", "paycheck_correction",
                        {"employee_name": "Ana Ruiz", "pay_period": "last pay period",
                         "description": "8 overtime hours missing", "cause": "customer"}))

    if p1.get("allowed"):
        show("4f. execute — after the customer says yes", execute_action(p1, session_id="try-tools"))
        show("4g. execute the same proposal again (idempotent: no double credit)",
             execute_action(p1, session_id="try-tools"))


if __name__ == "__main__":
    main()
