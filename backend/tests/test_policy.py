"""Unit tests for the business rules. Run: python -m pytest -q"""

from datetime import date, timedelta

from app.agent import policy

TODAY = date(2026, 12, 1)


def test_contract_status_all_states():
    status = lambda offset: policy.contract_status(TODAY + timedelta(days=offset), TODAY)["status"]
    assert policy.contract_status(None, TODAY)["status"] == "active"  # month-to-month
    assert status(165) == "active"
    assert status(20) == "renewal_due"
    assert status(0) == "renewal_due"
    assert status(-6) == "grace_period"
    assert status(-14) == "grace_period"
    assert status(-15) == "expired"


def test_grace_period_blocks_plan_changes_but_payroll_runs():
    result = policy.contract_status(TODAY - timedelta(days=6), TODAY)
    assert result["payroll_runs"] is True
    assert result["plan_changes_allowed"] is False


def test_expired_pauses_payroll():
    assert policy.contract_status(TODAY - timedelta(days=20), TODAY)["payroll_runs"] is False


def test_billing_credit_limits():
    invoice_date = TODAY - timedelta(days=12)
    assert policy.check_billing_credit(invoice_date, 94.0, 94.0, TODAY)["allowed"] is True       # Sunrise
    over = policy.check_billing_credit(invoice_date, 655.20, 129.60, TODAY)                     # Greenleaf
    assert over["allowed"] is False and over["needs_billing_team"] is True
    old = policy.check_billing_credit(TODAY - timedelta(days=61), 94.0, 50.0, TODAY)
    assert old["allowed"] is False
    assert policy.check_billing_credit(invoice_date, 94.0, 200.0, TODAY)["allowed"] is False   # more than invoice


def test_sla_credit_northbay():
    result = policy.sla_credit(330, TODAY - timedelta(days=12), 4200.0, TODAY)
    assert result["credit_pct"] == 10
    assert result["credit_amount"] == 420.0
    assert result["allowed"] is True


def test_sla_credit_tiers_and_window():
    month = date(2026, 11, 10)  # November: 30 days = 43,200 minutes
    assert policy.sla_credit(40, month, 1000, TODAY)["credit_pct"] == 0     # 99.907%
    assert policy.sla_credit(100, month, 1000, TODAY)["credit_pct"] == 5    # 99.77%
    assert policy.sla_credit(500, month, 1000, TODAY)["credit_pct"] == 25   # 98.84%
    late = policy.sla_credit(330, month, 1000, date(2027, 1, 5))           # 36 days after month end
    assert late["allowed"] is False


def test_correction_fees():
    assert policy.correction_fee("starter", 0, "customer")["fee"] == 0.0
    assert policy.correction_fee("starter", 1, "customer")["fee"] == 25.0
    assert policy.correction_fee("business", 5, "customer")["fee"] == 0.0
    assert policy.correction_fee("starter", 3, "payledger_claimed")["fee"] == 0.0
