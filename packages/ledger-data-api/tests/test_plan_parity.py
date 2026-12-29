"""The planner grid and the Home snapshot project the same per-bank balances.

Both read the planner's plans and transfers and decide what is already paid
with ``beancount_tooling.moves``; this pins them together (synthetic ledger)."""

import datetime
import json
from decimal import Decimal

from beancount import loader
from conftest import BANK
from ledger_data_api import dashboard

OTHER = "Assets:Checking:Other"
TODAY = datetime.date(2030, 6, 10)
END = datetime.date(2030, 6, 30)

LEDGER = """
2030-01-01 open Assets:Checking:Acme USD
2030-01-01 open Assets:Checking:Other USD
2030-01-01 open Expenses:Misc
2030-01-01 open Equity:Opening

2030-01-01 * "Opening"
  Assets:Checking:Acme   5000.00 USD
  Assets:Checking:Other  1000.00 USD
  Equity:Opening

2030-06-09 * "Power company" "already paid, a day early and a few cents off"
  Assets:Checking:Acme  -80.10 USD
  Expenses:Misc
"""


def _plan(pid, date, amount, account=BANK, description="bill"):
    return {
        "id": pid,
        "date": date,
        "account": account,
        "amount": amount,
        "description": description,
        "state": None,
        "transferId": None,
        "createdAt": "",
        "updatedAt": "",
    }


def _setup(h):
    h.write_ledger(LEDGER)
    h.write_plans(
        [
            _plan("paid", "2030-06-10", "-80.00"),
            _plan("bill", "2030-06-12", "-37.45"),
            _plan("repay", "2030-06-14", "-1500", description="friend"),
            _plan("refund", "2030-06-20", "=100/4", account=OTHER),
            _plan("late", "2030-06-05", "-40", account=OTHER),
        ]
    )
    transfer = {
        "op": "save",
        "id": "t1",
        "date": "2030-06-13",
        "fromAccount": OTHER,
        "toAccount": BANK,
        "amount": "700",
        "description": "",
        "state": None,
        "createdAt": "",
        "updatedAt": "",
    }
    (h.plan_dir / "transfers.jsonl").write_text(json.dumps(transfer) + "\n")


def _grid_end_balances(h):
    payload = h.grid(TODAY, end_date=END + datetime.timedelta(days=1))
    last = payload["rows"][-1]
    assert last["date"] == (END + datetime.timedelta(days=1)).isoformat()
    return {a: Decimal(b) for a, b in last["balances"].items()}


def _home_end_balances(h):
    entries, _, _ = loader.load_file(h.path)
    snap = dashboard.build_data(h.root, entries, TODAY)
    out = {BANK: Decimal("4919.90"), OTHER: Decimal("1000.00")}
    for event in snap["plan"]["events"]:
        if event["date"] > END.isoformat():
            continue
        for leg in event.get("funding", []):
            out[leg["account"]] = Decimal(str(leg["after"]))
    return out, snap["plan"]["events"]


def test_grid_and_home_end_on_the_same_balance_per_bank(h):
    _setup(h)
    grid = _grid_end_balances(h)
    home, events = _home_end_balances(h)
    assert home[BANK] == grid[BANK] == Decimal("4082.45")
    assert home[OTHER] == grid[OTHER] == Decimal("285.00")
    ids = [e.get("planId") for e in events if e.get("kind") == "step"]
    assert "paid" not in ids  # matched the posted row
    assert {"bill", "repay", "refund", "late", "t1"} <= set(ids)


def test_context_step_amounts_no_longer_move_home_cash(h):
    _setup(h)
    before, _ = _home_end_balances(h)
    ctx = {
        "plan": [
            {
                "id": "copy",
                "date": "2030-06-12",
                "title": "bill, typed again",
                "detail": "",
                "source": "doc",
                "status": "upcoming",
                "amount": -37.45,
                "account": BANK,
            }
        ]
    }
    path = h.root / "config" / "dashboard" / "context.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ctx))
    after, _ = _home_end_balances(h)
    assert after == before
