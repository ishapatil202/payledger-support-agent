"""The agent's tools. Each returns a plain dict the LLM can read.

1. verify_identity       - Account ID + admin email + Support PIN
2. get_account_status    - plan, contract status, invoices, incidents (no secrets)
3. get_tier_docs         - plan-aware policy search (Step D)
4. propose_action / execute_action - simulated actions, two-phase:
   propose = validate with policy rules and describe it (nothing changes yet)
   execute = only after the customer confirms; saves it and returns a reference
"""

import hmac
import json
import secrets
from datetime import date, timedelta

from app.agent import policy
from app.db import connect
from app.rag.retriever import retrieve

ACTION_TYPES = ("billing_credit", "sla_credit", "paycheck_correction", "ticket", "secure_link")
TICKET_TYPES = ("escalation", "billing_review", "tax_notice", "specialist_callback", "deletion_request")


# ---------- helpers ----------

def _load_account(account_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT data FROM demo_accounts WHERE account_id = %s",
                           (account_id.strip().upper(),)).fetchone()
    return row[0] if row else None


def _offset_to_date(offset_days: int | None, on: date) -> date | None:
    return None if offset_days is None else on + timedelta(days=offset_days)


def _mask_email(email: str) -> str:
    name, domain = email.split("@", 1)
    return f"{name[0]}***@{domain}"


# ---------- 1. verify_identity ----------

def verify_identity(account_id: str, email: str, support_pin: str) -> dict:
    account = _load_account(account_id or "")
    admin = None
    if account:
        admin = next((a for a in account["admins"]
                      if a["email"].lower() == (email or "").strip().lower()), None)
    pin_ok = bool(account) and hmac.compare_digest(account["support_pin"], (support_pin or "").strip())

    if not (account and admin and pin_ok):
        # Same message whatever was wrong, so a guesser learns nothing.
        return {"verified": False, "message": "These details don't match our records."}

    return {
        "verified": True,
        "account_id": account["account_id"],
        "company_name": account["company_name"],
        "admin_name": admin["name"],
        "role": admin["role"],
    }


# ---------- 2. get_account_status ----------

def get_account_status(account_id: str) -> dict:
    account = _load_account(account_id)
    if not account:
        return {"error": "Account not found."}
    on = policy.today()
    contract = account["contract"]

    return {
        "account_id": account["account_id"],
        "company_name": account["company_name"],
        "plan": account["plan"],
        "contract": {
            "type": contract["type"],
            "start_date": _offset_to_date(contract["start_offset_days"], on).isoformat(),
            "cancelled": contract["cancelled"],
            **policy.contract_status(_offset_to_date(contract["end_offset_days"], on), on),
        },
        "active_employees": account["active_employees"],
        "states": account["states"],
        "pay_schedule": account["pay_schedule"],
        "monthly_fee": account.get("monthly_fee"),
        "account_manager": account.get("account_manager"),
        "admins": [{"name": a["name"], "role": a["role"]} for a in account["admins"]],
        "corrections_used_this_quarter": account["corrections_used_this_quarter"],
        "invoices": [
            {"invoice_id": i["invoice_id"], "date": _offset_to_date(i["offset_days"], on).isoformat(),
             "amount": i["amount"], "status": i["status"], "note": i["note"],
             "billing_error_amount": i.get("error_amount")}
            for i in account["invoices"]
        ],
        "incidents": [
            {"incident_id": i["incident_id"], "date": _offset_to_date(i["offset_days"], on).isoformat(),
             "downtime_minutes": i["downtime_minutes"], "description": i["description"]}
            for i in account["incidents"]
        ],
        "recent_payrolls": [
            {"pay_date": _offset_to_date(p["pay_date_offset_days"], on).isoformat(),
             **{k: v for k, v in p.items() if k != "pay_date_offset_days"}}
            for p in account["recent_payrolls"]
        ],
        "support_response_time": policy.SUPPORT_RESPONSE_TIME[account["plan"]],
    }


# ---------- 3. get_tier_docs ----------

def get_tier_docs(question: str, plan: str | None, k: int = 4) -> dict:
    chunks = retrieve(question, plan=plan, k=k)
    return {
        "plan_filter": plan or "none",
        "top_similarity": round(chunks[0].similarity, 3) if chunks else 0.0,
        "chunks": [
            {"id": c.id, "title": f"{c.doc_title} — {c.section}", "applies_to": c.plans,
             "similarity": round(c.similarity, 3), "text": c.content}
            for c in chunks
        ],
    }


# ---------- 4. propose_action / execute_action ----------

def propose_action(account_id: str, role: str, admin_email: str, action: str, params: dict) -> dict:
    """Validate an action with the policy rules. Changes nothing."""
    account = _load_account(account_id)
    if not account:
        return {"allowed": False, "reason": "Account not found."}
    if action not in ACTION_TYPES:
        return {"allowed": False, "reason": f"Unknown action '{action}'."}

    on = policy.today()
    plan = account["plan"]
    proposal = {"account_id": account["account_id"], "action": action, "params": dict(params)}

    if action == "billing_credit":
        invoice = next((i for i in account["invoices"] if i["invoice_id"] == params.get("invoice_id")), None)
        if not invoice:
            return {"allowed": False, "reason": "Invoice not found on this account."}
        with connect() as conn:
            already = conn.execute(
                """SELECT id FROM actions WHERE account_id = %s AND action_type = 'billing_credit'
                   AND params->>'invoice_id' = %s""",
                (account["account_id"], invoice["invoice_id"]),
            ).fetchone()
        if already:
            return {"allowed": False, "reason": f"Invoice {invoice['invoice_id']} was already credited "
                                                f"(reference {already[0]})."}
        # The amount comes from the billing record, never from the LLM.
        if not invoice.get("error_amount"):
            return {"allowed": False, "reason": "No billing error is recorded on this invoice, so support "
                                                "cannot credit it directly. The billing team can review it.",
                    "suggested_action": "ticket/billing_review"}
        amount = round(float(invoice["error_amount"]), 2)
        method = params.get("method", "credit")
        check = policy.check_billing_credit(_offset_to_date(invoice["offset_days"], on),
                                            invoice["amount"], amount, on)
        if not check["allowed"]:
            return {**check, "suggested_action": "ticket/billing_review" if check.get("needs_billing_team") else None}
        proposal["params"].update(amount=amount, method=method)
        how = "as a credit on the next invoice" if method == "credit" else "as a refund to the original payment method (5-10 business days)"
        proposal["summary"] = f"Return ${amount:.2f} for invoice {invoice['invoice_id']} {how}."

    elif action == "sla_credit":
        if plan != "enterprise":
            return {"allowed": False, "reason": "Service credits are only part of the Enterprise plan."}
        incident = next((i for i in account["incidents"] if i["incident_id"] == params.get("incident_id")), None)
        if not incident:
            return {"allowed": False, "reason": "No recorded incident with that ID. A reliability ticket can be opened instead.",
                    "suggested_action": "ticket/escalation"}
        with connect() as conn:
            already = conn.execute(
                """SELECT id FROM actions WHERE account_id = %s AND action_type = 'sla_credit'
                   AND params->>'incident_id' = %s""",
                (account["account_id"], incident["incident_id"]),
            ).fetchone()
        if already:
            return {"allowed": False, "reason": f"A service credit for {incident['incident_id']} was already "
                                                f"applied (reference {already[0]})."}
        result = policy.sla_credit(incident["downtime_minutes"], _offset_to_date(incident["offset_days"], on),
                                   account["monthly_fee"], on)
        if not result["allowed"]:
            return {"allowed": False, **result, "reason": "This incident does not qualify for a service credit."}
        proposal["params"].update(result)
        proposal["summary"] = (f"Apply a {result['credit_pct']}% service credit (${result['credit_amount']:.2f}) "
                               f"to the next invoice for incident {incident['incident_id']} "
                               f"(uptime that month: {result['uptime_pct']}%).")

    elif action == "paycheck_correction":
        missing = [f for f in ("employee_name", "pay_period", "description") if not params.get(f)]
        if missing:
            return {"allowed": False, "reason": f"Missing details: {', '.join(missing)}."}
        cause = params.get("cause", "customer")
        fee = policy.correction_fee(plan, account["corrections_used_this_quarter"], cause)
        proposal["params"].update(cause=cause, fee=fee["fee"],
                                  processing_time=policy.CORRECTION_PROCESSING_TIME[plan])
        fee_text = f"Fee: ${fee['fee']:.2f}." if fee["fee"] else "No fee."
        proposal["summary"] = (f"Open a paycheck correction for {params['employee_name']} "
                               f"({params['pay_period']}): {params['description']}. {fee_text} {fee['note']} "
                               f"Processed within {policy.CORRECTION_PROCESSING_TIME[plan]}.")

    elif action == "ticket":
        ticket_type = params.get("ticket_type", "escalation")
        if ticket_type not in TICKET_TYPES:
            return {"allowed": False, "reason": f"Unknown ticket type '{ticket_type}'."}
        if ticket_type == "deletion_request" and role != "owner":
            return {"allowed": False, "reason": "Only the account Owner can request data deletion."}
        response = {
            "tax_notice": f"tax team review within {policy.TAX_NOTICE_REVIEW_TIME[plan]}",
            "billing_review": "billing team reply within 3 business days",
            "deletion_request": "completed within 30 days (tax records kept 7 years)",
        }.get(ticket_type, f"reply {policy.SUPPORT_RESPONSE_TIME[plan]}")
        proposal["params"].update(ticket_type=ticket_type, expected_response=response)
        proposal["summary"] = f"Create a {ticket_type.replace('_', ' ')} ticket ({response}): {params.get('summary', '')}"

    elif action == "secure_link":
        proposal["params"].update(sent_to=_mask_email(admin_email))
        proposal["summary"] = (f"Email a secure dashboard link for {params.get('purpose', 'account settings')} "
                               f"to {_mask_email(admin_email)}. Changes are made in the dashboard with two-factor authentication.")

    proposal["allowed"] = True
    proposal["requires_confirmation"] = True
    proposal["proposal_id"] = new_proposal_id()
    return proposal


def new_proposal_id() -> str:
    return "P-" + secrets.token_hex(4).upper()


def execute_action(proposal: dict, session_id: str) -> dict:
    """Carry out a confirmed proposal. Running it twice returns the same reference."""
    if proposal["action"] == "billing_credit":
        p = proposal["params"]
        how = ("as a credit on the next invoice" if p.get("method", "credit") == "credit"
               else "as a refund to the original payment method (5-10 business days)")
        proposal["summary"] = f"Return ${p['amount']:.2f} for invoice {p['invoice_id']} {how}."
    prefix = {"billing_credit": "CR", "sla_credit": "SLA", "paycheck_correction": "COR",
              "ticket": "TK", "secure_link": "LNK"}[proposal["action"]]
    reference = f"{prefix}-{proposal['proposal_id'][2:]}"

    with connect() as conn:
        existing = conn.execute("SELECT id FROM actions WHERE id = %s", (reference,)).fetchone()
        if existing:
            return {"status": "already_done", "reference": reference}
        conn.execute(
            "INSERT INTO actions (id, account_id, action_type, params, session_id) VALUES (%s, %s, %s, %s, %s)",
            (reference, proposal["account_id"], proposal["action"], json.dumps(proposal["params"]), session_id),
        )
        if proposal["action"] == "paycheck_correction" and proposal["params"].get("cause") == "customer":
            conn.execute(
                """UPDATE demo_accounts
                   SET data = jsonb_set(data, '{corrections_used_this_quarter}',
                       to_jsonb((data->>'corrections_used_this_quarter')::int + 1))
                   WHERE account_id = %s""",
                (proposal["account_id"],),
            )
        conn.commit()
    return {"status": "done", "reference": reference, "summary": proposal["summary"]}
