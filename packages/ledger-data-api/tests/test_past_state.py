"""Plan ↔ cleared-txn matching in `annotate_past_state`."""

import datetime
from decimal import Decimal

import pytest
from conftest import BANK, BASE_LEDGER, entries, plan_row
from ledger_data_api.merge import annotate_past_state
from ledger_data_api.models import Plan

TODAY = datetime.date(2026, 11, 15)
ACCT = "Assets:Checking:Bank"


def _plan(pid: str, date: str, amount: str = "-120.00") -> Plan:
    return Plan(
        id=pid,
        date=date,
        account=ACCT,
        amount=amount,
        description="Card",
        state=None,
        transferId=None,
        createdAt="",
        updatedAt="",
    )


def test_future_plan_inside_grace_is_realized_by_early_txn():
    cleared = {("2026-11-15", ACCT): [Decimal("-120.00")]}
    status, claim = annotate_past_state([_plan("p", "2026-11-16")], cleared, TODAY)
    assert status == {"p": "realized"}
    assert claim["p"] == (("2026-11-15", ACCT), Decimal("-120.00"))


def test_future_plan_without_match_gets_no_status():
    status, claim = annotate_past_state([_plan("p", "2026-11-16")], {}, TODAY)
    assert status == {}
    assert claim == {}


def test_future_plan_beyond_grace_is_not_matched():
    cleared = {("2026-11-15", ACCT): [Decimal("-120.00")]}
    status, _ = annotate_past_state(
        [_plan("p", "2026-11-25")], cleared, TODAY, day_tolerance=3
    )
    assert status == {}


def test_past_plan_without_match_is_unrealized():
    status, _ = annotate_past_state([_plan("p", "2026-11-10")], {}, TODAY)
    assert status == {"p": "unrealized"}


@pytest.mark.parametrize(
    ("entry_meta", "posting_meta", "matched"),
    [
        ('  pending: "p1"\n', "", True),  # fetch pending snapshot
        ("", '    rh-id: "r1"\n', True),  # Robinhood connector row
        ('  tid: "t1"\n', "", False),  # forecast: not real money yet
    ],
)
def test_pending_bank_row_realizes_plan(h, entry_meta, posting_meta, matched):
    h.write_ledger(
        BASE_LEDGER
        + f"""
2030-06-03 ! "Transfer"
{entry_meta}  Assets:Checking:Acme  900.00 USD
{posting_meta}  Equity:Opening
"""
    )
    h.write_plans([plan_row("p", "2030-06-03", "900")])
    grid = h.grid(datetime.date(2030, 6, 8))
    on_day = [e for e in entries(grid) if e["date"] == "2030-06-03"]
    assert ("p" not in [e["id"] for e in on_day]) is matched
    row = next(r for r in grid["rows"] if r["date"] == "2030-06-04")
    # 5000 opening - 300 card payment + 900, plus the plan again if unmatched.
    assert float(row["balances"][BANK]) == (5600 if matched else 6500)
