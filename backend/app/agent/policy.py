"""PayLedger business rules, written as plain functions.

Design rule: the LLM never decides money, limits, windows, or contract status.
It can *propose* an action, but these functions decide whether it is allowed and
compute every number. They mirror the policy documents in knowledge_base/.
"""

import calendar
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TIMEZONE = ZoneInfo("America/Los_Angeles")

RENEWAL_WINDOW_DAYS = 30
GRACE_PERIOD_DAYS = 14
READ_ONLY_DAYS = 90
BILLING_ERROR_WINDOW_DAYS = 60
SUPPORT_CREDIT_LIMIT = 100.00
STARTER_CORRECTION_FEE = 25.00
SLA_REQUEST_WINDOW_DAYS = 30
SLA_MAX_CREDIT_PCT = 25

SUPPORT_RESPONSE_TIME = {
    "starter": "within 2 business days",
    "business": "within 1 business day",
    "enterprise": "within 4 hours",
}
CORRECTION_PROCESSING_TIME = {
    "starter": "4 business days",
    "business": "2 business days",
    "enterprise": "1 business day",
}
TAX_NOTICE_REVIEW_TIME = {
    "starter": "5 business days",
    "business": "5 business days",
    "enterprise": "2 business days",
}


def today() -> date:
    return datetime.now(TIMEZONE).date()


# ---------- Contract status ----------

def contract_status(end_date: date | None, on: date) -> dict:
    """Compute the contract status from the end date (see Contracts policy)."""
    if end_date is None:
        return {"status": "active", "end_date": None}

    days_left = (end_date - on).days
    result = {"end_date": end_date.isoformat()}

    if days_left > RENEWAL_WINDOW_DAYS:
        result["status"] = "active"
    elif days_left >= 0:
        result.update(status="renewal_due", days_until_end=days_left)
    elif days_left >= -GRACE_PERIOD_DAYS:
        grace_ends = end_date + timedelta(days=GRACE_PERIOD_DAYS)
        result.update(status="grace_period", days_since_end=-days_left,
                      grace_period_ends=grace_ends.isoformat())
    else:
        expired_on = end_date + timedelta(days=GRACE_PERIOD_DAYS)
        result.update(status="expired", days_since_end=-days_left,
                      read_only_until=(expired_on + timedelta(days=READ_ONLY_DAYS)).isoformat(),
                      reactivate_until=(expired_on + timedelta(days=READ_ONLY_DAYS)).isoformat(),
                      payroll_restarts="2 business days after reactivation")

    result["payroll_runs"] = result["status"] != "expired"
    result["plan_changes_allowed"] = result["status"] in ("active", "renewal_due")
    return result


# ---------- Billing-error credits ----------

def check_billing_credit(invoice_date: date, invoice_amount: float, amount: float, on: date) -> dict:
    """Can support issue this billing-error credit/refund itself?"""
    age = (on - invoice_date).days
    if amount <= 0:
        return {"allowed": False, "reason": "The amount must be greater than zero."}
    if amount > invoice_amount:
        return {"allowed": False, "reason": "The amount is larger than the invoice."}
    if age > BILLING_ERROR_WINDOW_DAYS:
        return {"allowed": False,
                "reason": f"Billing errors must be reported within {BILLING_ERROR_WINDOW_DAYS} days "
                          f"of the charge (this charge was {age} days ago)."}
    if amount > SUPPORT_CREDIT_LIMIT:
        return {"allowed": False, "needs_billing_team": True,
                "reason": f"Support can approve up to ${SUPPORT_CREDIT_LIMIT:.2f}. "
                          f"${amount:.2f} needs the billing team (reply within 3 business days)."}
    return {"allowed": True}


# ---------- Enterprise SLA credits ----------

def sla_credit(downtime_minutes: int, incident_date: date, monthly_fee: float, on: date) -> dict:
    """Uptime and service credit for the month of the incident (see Enterprise SLA)."""
    days_in_month = calendar.monthrange(incident_date.year, incident_date.month)[1]
    uptime_pct = 100 * (1 - downtime_minutes / (days_in_month * 24 * 60))

    if uptime_pct < 99.0:
        credit_pct = 25
    elif uptime_pct < 99.5:
        credit_pct = 10
    elif uptime_pct < 99.9:
        credit_pct = 5
    else:
        credit_pct = 0
    credit_pct = min(credit_pct, SLA_MAX_CREDIT_PCT)

    month_end = date(incident_date.year, incident_date.month, days_in_month)
    within_window = (on - month_end).days <= SLA_REQUEST_WINDOW_DAYS

    return {
        "uptime_pct": round(uptime_pct, 3),
        "credit_pct": credit_pct,
        "credit_amount": round(monthly_fee * credit_pct / 100, 2),
        "within_request_window": within_window,
        "allowed": credit_pct > 0 and within_window,
    }


# ---------- Paycheck corrections ----------

def correction_fee(plan: str, corrections_used_this_quarter: int, cause: str) -> dict:
    """Fee for a paycheck correction. cause: 'customer' or 'payledger_claimed'."""
    if cause == "payledger_claimed":
        return {"fee": 0.0, "note": "Cause under review by payroll operations (decision within "
                                    "2 business days). Free if PayLedger caused it."}
    if plan == "starter" and corrections_used_this_quarter >= 1:
        return {"fee": STARTER_CORRECTION_FEE,
                "note": "Starter includes 1 free correction per quarter, already used. "
                        "$25 is added to the next invoice."}
    return {"fee": 0.0, "note": "No fee for this correction."}
