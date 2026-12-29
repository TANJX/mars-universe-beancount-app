"""Card payments in the mobile snapshot follow the planner's override plans."""

import datetime as dt
from decimal import Decimal

from beancount.core import data
from beancount.core.amount import Amount
from beancount_tooling.mobile.config import MobileConfig
from beancount_tooling.mobile.snapshot import (
    _card_events,
    _index_card_plans,
    _Ledger,
    _move_events,
    _Names,
    _settled_moves,
    _transfer_legs,
)

ASOF = dt.date(2030, 6, 15)
CARD = "Liabilities:Credit:Summit"
HARBOR = "Assets:Checking:Harbor"
TIDE = "Assets:Checking:Tidewater"


def _txn(date, flag, account, amount, **meta):
    return data.Transaction(
        meta={"filename": "x", "lineno": 1, **meta},
        date=date,
        flag=flag,
        payee="Payment",
        narration="",
        tags=frozenset(),
        links=frozenset(),
        postings=[
            data.Posting(
                account, Amount(Decimal(amount), "USD"), None, None, None, None
            ),
            data.Posting(
                "Assets:Pending-Transfer",
                Amount(-Decimal(amount), "USD"),
                None,
                None,
                None,
                None,
            ),
        ],
    )


def _plan(pid, date, account, amount, sid="2030-05-20"):
    return {
        "id": pid,
        "date": date,
        "account": account,
        "amount": amount,
        "ccCardRef": CARD,
        "ccStatementId": sid,
    }


def _card(remaining=500.0):
    return {
        "account": CARD,
        "displayName": "Summit",
        "value": 900.0,
        "due": "2030-06-20",
        "statementId": "2030-05-20",
        "statementRemaining": remaining,
        "fundedBy": "Harbor",
        "fundedByName": "Harbor",
    }


def _events(plans, entries=(), remaining=500.0):
    led = _Ledger(list(entries), ASOF)
    idx = _index_card_plans(plans, _settled_moves(led, plans))
    return _card_events(_card(remaining), ASOF, "2030-12-31", None, idx, None, HARBOR)


def test_statement_follows_plan_bank():
    ev = _events([_plan("a", "2030-06-19", TIDE, "-500.00")])
    stmt = [e for e in ev if e["basis"] == "statement"]
    assert [(e["date"], e["fundedBy"], e["amount"]) for e in stmt] == [
        ("2030-06-19", "Tidewater", -500.0)
    ]


def test_two_banks_pay_one_statement():
    ev = _events(
        [
            _plan("a", "2030-06-18", TIDE, "-300.00"),
            _plan("b", "2030-06-19", HARBOR, "-200.00"),
        ]
    )
    stmt = [(e["fundedBy"], e["amount"]) for e in ev if e["basis"] == "statement"]
    assert stmt == [("Tidewater", -300.0), ("Harbor", -200.0)]


def test_uncovered_part_is_not_paid_and_unbilled_uses_default():
    ev = _events([_plan("a", "2030-06-19", TIDE, "-450.00")])
    assert [(e["basis"], e["fundedBy"], e["amount"]) for e in ev] == [
        ("statement", "Tidewater", -450.0),
        ("unbilled", "Harbor", -400.0),
    ]


def test_bank_pending_payment_marks_plan_paid():
    pending = _txn(dt.date(2030, 6, 14), "!", TIDE, "-300.00", pending="p1")
    led = _Ledger([pending], ASOF)
    plans = [
        _plan("a", "2030-06-16", TIDE, "-300.00"),
        _plan("b", "2030-06-19", HARBOR, "-200.00"),
    ]
    idx = _index_card_plans(plans, _settled_moves(led, plans))
    assert [p["paid"] for p in idx[CARD]] == [True, False]
    # The open statement already had the paid plan taken off (500 - 300).
    ev = _card_events(_card(200.0), ASOF, "2030-12-31", None, idx, None, HARBOR)
    stmt = [(e["fundedBy"], e["amount"]) for e in ev if e["basis"] == "statement"]
    assert stmt == [("Harbor", -200.0)]


def test_forecast_row_does_not_pay_a_plan():
    forecast = _txn(dt.date(2030, 6, 14), "!", TIDE, "-300.00")
    led = _Ledger([forecast], ASOF)
    plans = [_plan("a", "2030-06-16", TIDE, "-300.00")]
    idx = _index_card_plans(plans, _settled_moves(led, plans))
    assert idx[CARD][0]["paid"] is False


def test_robinhood_connector_pending_row_pays_a_plan():
    row = _txn(dt.date(2030, 6, 14), "!", TIDE, "-300.00")
    row.postings[0] = row.postings[0]._replace(meta={"rh-id": "abc"})
    plans = [_plan("a", "2030-06-16", TIDE, "-300.00")]
    idx = _index_card_plans(plans, _settled_moves(_Ledger([row], ASOF), plans))
    assert idx[CARD][0]["paid"] is True


# ---- the planner's own moves: one-off plans and transfers ----

SAVE = "Assets:Saving:Harbor"


def _move(pid, date, amount, account=HARBOR, description="Power bill"):
    return {
        "id": pid,
        "date": date,
        "account": account,
        "amount": amount,
        "description": description,
        "ccCardRef": None,
    }


def _transfer(tid, date, amount, src=SAVE, dst=HARBOR, description=""):
    return {
        "id": tid,
        "date": date,
        "fromAccount": src,
        "toAccount": dst,
        "amount": amount,
        "description": description,
    }


def _moves(plans=(), transfers=(), txns=(), limit="2030-07-31", card_plans=()):
    cfg = MobileConfig()
    led = _Ledger(list(txns), ASOF)
    own = list(plans) + _transfer_legs(list(transfers))
    settled = _settled_moves(led, [*card_plans, *own])
    return _move_events(led, cfg, _Names(cfg), own, settled, limit)


def test_a_one_off_plan_on_a_cash_account_is_an_event():
    (e,) = _moves([_move("a", "2030-06-20", "-37.45")])
    assert e["date"] == "2030-06-20" and e["amount"] == -37.45 and e["kind"] == "step"
    assert e["account"] == HARBOR and e["planId"] == "a" and e["label"] == "Power bill"
    assert e["note"].startswith("Planned, from ")
    (e,) = _moves([_move("in", "2030-06-20", "200")])
    assert e["note"].startswith("Planned, to ")


def test_a_ledger_link_in_the_description_is_not_shown():
    (e,) = _moves([_move("a", "2030-06-20", "-25", description="Friend ^2030-06-loan")])
    assert e["label"] == "Friend"


def test_a_formula_amount_is_evaluated():
    (e,) = _moves([_move("f", "2030-06-20", "=-100/2")])
    assert e["amount"] == -50.0


def test_a_transfer_between_two_cash_accounts_is_one_event():
    (e,) = _moves(transfers=[_transfer("t", "2030-06-20", "1200")])
    # Total cash does not change; each bank's own balance does.
    assert e["amount"] == 0.0 and e["moved"] == 1200.0 and e["planId"] == "t"
    assert e["_legs"] == [
        {"account": HARBOR, "amount": 1200.0},
        {"account": SAVE, "amount": -1200.0},
    ]
    # Both accounts are named Harbor, so the text says which is which.
    assert e["label"] == "Transfer to Harbor checking"
    assert e["note"] == "From Harbor saving"
    (e,) = _moves(
        transfers=[_transfer("t", "2030-06-20", "1200", description="Top up")]
    )
    assert e["label"] == "Top up"


def test_a_transfer_out_of_cash_keeps_its_single_leg():
    (e,) = _moves(transfers=[_transfer("t", "2030-06-20", "300", src=HARBOR, dst=CARD)])
    assert e["account"] == HARBOR and e["amount"] == -300.0 and e["planId"] == "t-from"
    assert e["note"].startswith("Transfer, from ")


def test_moves_that_do_not_count_are_left_out():
    plans = [
        _move("card-acct", "2030-06-20", "-50", account=CARD),
        _move("zero", "2030-06-20", "0"),
        _move("blank", "2030-06-20", ""),
        _move("undated", "nope", "-50"),
        _move("far", "2030-09-01", "-50"),
        {**_move("card-plan", "2030-06-20", "-50"), "ccCardRef": CARD},
    ]
    assert _moves(plans) == []


def test_an_overdue_move_slides_to_the_day_after_asof_then_goes_stale():
    (e,) = _moves([_move("late", "2030-06-01", "-80")])
    assert e["date"] == "2030-06-16"
    assert _moves([_move("stale", "2030-05-30", "-80")]) == []


def test_a_move_is_dropped_once_its_row_posts():
    posted = _txn(dt.date(2030, 6, 14), "*", HARBOR, "-1499.72")
    assert _moves([_move("a", "2030-06-16", "-1500")], txns=[posted]) == []
    # Another amount, another account, the other direction or a far date does not pay it.
    for other in (
        _txn(dt.date(2030, 6, 14), "*", HARBOR, "-900.00"),
        _txn(dt.date(2030, 6, 14), "*", TIDE, "-1500.00"),
        _txn(dt.date(2030, 6, 14), "*", HARBOR, "1500.00"),
        _txn(dt.date(2030, 6, 1), "*", HARBOR, "-1500.00"),
    ):
        assert len(_moves([_move("a", "2030-06-16", "-1500")], txns=[other])) == 1


def test_one_bank_row_pays_only_one_plan():
    """A card plan and a one-off plan for the same amount share one matcher,
    so a single posted row cannot settle both."""
    posted = _txn(dt.date(2030, 6, 15), "*", HARBOR, "-300.00")
    card_plan = _plan("card", "2030-06-15", HARBOR, "-300.00")
    events = _moves(
        [_move("bill", "2030-06-16", "-300")], txns=[posted], card_plans=[card_plan]
    )
    assert [e["planId"] for e in events] == ["bill"]


def test_a_settled_transfer_leg_leaves_the_other_leg_open():
    left = _txn(dt.date(2030, 6, 14), "*", SAVE, "-500.00")
    (e,) = _moves(transfers=[_transfer("t", "2030-06-15", "500")], txns=[left])
    assert e["planId"] == "t-to" and e["amount"] == 500.0
