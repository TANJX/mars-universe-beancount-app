"""Regression checks for the phone's annual goals, card offers and payment timing."""

import datetime as dt

import pytest
from beancount import loader
from beancount_tooling import billing
from beancount_tooling.mobile import build_snapshot, parse_config


def _snapshot(journal, **config):
    entries, errors, _ = loader.load_string(journal)
    assert not errors
    return build_snapshot(entries, parse_config(config), dt.date(2030, 6, 18))


def test_annual_contributions_use_credited_dollars_and_tax_year():
    snapshot = _snapshot(
        """
2029-01-01 open Assets:Investment:Roth
2029-01-01 open Assets:Investment:Broker
2029-01-01 open Assets:Investment:Roth-Other
2029-01-01 open Assets:Checking:Main
2029-01-01 open Income:Rebate
2030-01-10 * "Previous year"
  tax-year: 2029
  Assets:Checking:Main  -500 USD
  Assets:Investment:Roth  500 USD
2030-01-20 * "Brokerage contribution with match"
  contribution: 100 USD
  Assets:Investment:Broker -100 USD
  Income:Rebate -3 USD
  Assets:Investment:Roth 103 USD
2030-02-01 * "Conversion"
  Assets:Investment:Broker -200 USD
  Assets:Investment:Roth 200 USD
2030-02-02 * "Match without metadata"
  Assets:Checking:Main -100 USD
  Income:Rebate -3 USD
  Assets:Investment:Roth 103 USD
2030-02-03 * "Other account"
  Assets:Checking:Main -300 USD
  Assets:Investment:Roth-Other 300 USD
2030-02-04 ! "Expected"
  Assets:Checking:Main -300 USD
  Assets:Investment:Roth 300 USD
2030-03-04 * "Tagged posting"
  Assets:Investment:Broker -400 USD
  Assets:Investment:Roth 400 USD
    contribution: 400 USD
""",
        goals=[
            {
                "id": str(year),
                "name": f"IRA {year}",
                "target": 1000,
                "measure": {
                    "type": "contributions",
                    "account": "Assets:Investment:Roth",
                    "year": year,
                },
            }
            for year in (2029, 2030, 2031)
        ],
    )
    assert [(g["year"], g["value"]) for g in snapshot["goals"]] == [
        (2029, 500),
        (2030, 600),
    ]
    assert [e["amount"] for e in snapshot["goals"][1]["entries"]] == [400, 100, 100]
    assert snapshot["plan"]["contributions"] == {
        "value": 600,
        "year": 2030,
        "target": 1000,
    }


def test_offer_uses_posted_net_charges_and_excludes_payments():
    snapshot = _snapshot(
        """
2030-01-01 open Liabilities:Credit:North
2030-01-01 open Assets:Checking:Main
2030-01-01 open Expenses:Home
2030-01-01 open Expenses:Fee
2030-01-01 open Income:Rebate:Card
2030-04-30 * "Before"
  Liabilities:Credit:North -20 USD
  Expenses:Home 20 USD
2030-05-01 * "Annual fee" ""
  Liabilities:Credit:North -100 USD
  Expenses:Fee 100 USD
2030-05-10 * "Mixed purchase"
  Liabilities:Credit:North -103 USD
  Expenses:Home 100 USD
  Expenses:Fee 3 USD
2030-05-11 * "Return"
  Liabilities:Credit:North 10 USD
  Expenses:Home -10 USD
2030-05-12 * "Payment"
  Liabilities:Credit:North 75 USD
  Assets:Checking:Main -75 USD
2030-05-13 ! "Pending"
  Liabilities:Credit:North -55 USD
  Expenses:Home 55 USD
2030-05-31 * "Dining credit"
  Liabilities:Credit:North 5 USD
  Income:Rebate:Card -5 USD
2030-06-01 * "After"
  Liabilities:Credit:North -50 USD
  Expenses:Home 50 USD
""",
        goals=[
            {
                "id": "offer",
                "name": "Offer",
                "target": 500,
                "due": "2030-05-31",
                "measure": {
                    "type": "card_spend",
                    "account": "Liabilities:Credit:North",
                    "since": "2030-05-01",
                    "exclude_payee_contains": ["annual fee"],
                },
            }
        ],
    )
    (goal,) = snapshot["goals"]
    assert goal["value"] == 88
    assert [e["amount"] for e in goal["entries"]] == [-5, -10, 103]
    assert goal["measure"] == "card_spend"
    assert goal["since"] == "2030-05-01"
    assert snapshot["plan"]["contributions"] is None


def test_split_deposit_only_covers_its_own_bank():
    snapshot = _snapshot(
        """
2030-01-01 open Assets:Checking:Main
2030-01-01 open Assets:Checking:Second
2030-01-01 open Income:Salary
2030-01-01 open Expenses:Home
2030-06-17 * "Opening"
  Assets:Checking:Main 5 USD
  Income:Salary -5 USD
2030-06-20 ! "Employer" "Pay"
  Income:Salary -300 USD
  Assets:Checking:Main 250 USD
  Assets:Checking:Second 50 USD
2030-06-20 ! "Power"
  Assets:Checking:Main -65 USD
  Expenses:Home 65 USD
2030-06-20 ! "Rent"
  Assets:Checking:Second -70 USD
  Expenses:Home 70 USD
2030-06-21 ! "Water"
  Assets:Checking:Main -30 USD
  Expenses:Home 30 USD
""",
        plan={
            "events": [
                {
                    "match": {"payee_prefix": "Employer"},
                    "merge": True,
                    "kind": "pay",
                    "paycheck": True,
                }
            ]
        },
    )
    pay, power, rent, water = snapshot["plan"]["events"]
    assert len(pay["funding"]) == 2
    assert power["funding"][0]["depositFirst"]
    assert power["funding"][0]["after"] == 190
    assert rent["funding"][0]["after"] == -20
    assert not rent["funding"][0]["depositFirst"]
    assert not water["funding"][0]["depositFirst"]
    assert water["funding"][0]["sameDayInflow"] == 0
    assert water["balance"] == 140


def test_transfers_move_banks_without_creating_cash():
    snapshot = _snapshot(
        """
2030-01-01 open Assets:Checking:Main
2030-01-01 open Assets:Saving:Reserve
2030-01-01 open Liabilities:Credit:North
2030-01-01 open Expenses:Home
2030-01-01 open Income:Salary
2030-06-17 * "Opening"
  Assets:Saving:Reserve 200 USD
  Income:Salary -200 USD
2030-06-19 ! "Transfer"
  Assets:Saving:Reserve -100 USD
  Assets:Checking:Main 100 USD
2030-06-20 ! "Upcoming charge"
  Liabilities:Credit:North -50 USD
  Expenses:Home 50 USD
2030-06-21 ! "Power"
  Assets:Checking:Main -60 USD
  Expenses:Home 60 USD
""",
        emergency_fund={"account": "Assets:Saving:Reserve", "target": 1000},
    )
    transfer, charge, bill = snapshot["plan"]["events"]
    assert transfer["balance"] == charge["balance"] == 200
    assert transfer["amount"] == charge["amount"] == 0
    assert [leg["after"] for leg in transfer["funding"]] == [100, 100]
    assert "funding" not in charge
    assert bill["balance"] == 140
    assert bill["funding"][0]["after"] == 40
    assert snapshot["goals"][0]["account"] == "Assets:Saving:Reserve"


def test_card_funding_uses_the_paying_bank_or_stays_unknown():
    entries, errors, _ = loader.load_string(
        """
2030-01-01 open Assets:Checking:Main
2030-01-01 open Liabilities:Credit:North
2030-01-01 open Liabilities:Credit:South
2030-01-01 open Expenses:Home
2030-01-01 open Income:Salary
2030-06-17 * "Opening"
  Assets:Checking:Main 250 USD
  Income:Salary -250 USD
2030-06-17 * "Groceries"
  Liabilities:Credit:North -100 USD
  Liabilities:Credit:South -60 USD
  Expenses:Home 160 USD
"""
    )
    assert not errors
    snapshot = build_snapshot(
        entries,
        parse_config({}),
        dt.date(2030, 6, 18),
        cc_cards={
            "Liabilities:Credit:North": {
                "fundingAccount": "Assets:Checking:Main",
                "paymentDueDay": 20,
            },
            "Liabilities:Credit:South": {"paymentDueDay": 21},
        },
    )
    north, south = snapshot["plan"]["events"]
    assert north["funding"][0]["after"] == 150
    assert north["funding"][0]["account"] == "Assets:Checking:Main"
    assert "funding" not in south
    assert south["balance"] == 90


def test_same_day_deposits_do_not_create_false_alerts_when_already_funded():
    s = _snapshot(
        """
2030-01-01 open Assets:Checking:Main
2030-01-01 open Income:Salary
2030-01-01 open Expenses:Home
2030-06-17 * "Opening"
  Assets:Checking:Main 100 USD
  Income:Salary -100 USD
2030-06-20 ! "Employer"
  Assets:Checking:Main 90 USD
  Income:Salary -90 USD
2030-06-20 ! "Water"
  Expenses:Home 60 USD
  Assets:Checking:Main -60 USD
2030-06-20 ! "Power"
  Assets:Checking:Main -50 USD
  Expenses:Home 50 USD
"""
    )
    _, water, power = s["plan"]["events"]
    assert not water["funding"][0]["depositFirst"]
    assert power["funding"][0]["depositFirst"]
    assert power["funding"][0]["after"] == 80


def test_small_balances_reconcile_to_the_cent():
    snapshot = _snapshot(
        """
2030-01-01 open Assets:Checking:Main
2030-01-01 open Assets:Checking:Spare
2030-01-01 open Liabilities:Credit:North
2030-01-01 open Liabilities:Credit:South
2030-01-01 open Equity:Opening
2030-06-17 * "Opening"
  Assets:Checking:Main 100.04 USD
  Assets:Checking:Spare 0.49 USD
  Liabilities:Credit:North -10.02 USD
  Liabilities:Credit:South -0.08 USD
  Equity:Opening
"""
    )
    accounts = snapshot["accounts"]
    listed = sum(
        group["total"] if group["kind"] == "asset" else -group["total"]
        for group in accounts["groups"]
    )
    assert accounts["unlistedBalance"] == 0.41
    assert (
        round(listed + accounts["unlistedBalance"], 2)
        == snapshot["netWorth"]["value"]
        == 90.43
    )


@pytest.mark.parametrize(
    ("bank", "date", "amount", "card", "repeat", "debits"),
    [
        ("Main", "2030-06-20", 85, "North", 1, 1),
        (None, "2030-06-20", 85, "North", 1, 1),
        ("Main", "2030-06-20", 85, "North", 2, 2),
        ("Other", "2030-06-20", 85, "North", 1, 2),
        ("Main", "2030-06-21", 85, "North", 1, 2),
        ("Main", "2030-06-20", 80, "North", 1, 2),
        ("Main", "2030-06-20", 85, "South", 1, 2),
    ],
)
def test_a_forecast_for_the_same_statement_debits_cash_once(
    bank, date, amount, card, repeat, debits
):
    journal = """
2030-01-01 open Assets:Checking:Main
2030-01-01 open Assets:Checking:Other
2030-01-01 open Liabilities:Credit:North
2030-01-01 open Liabilities:Credit:South
2030-01-01 open Expenses:Home
2030-01-01 open Income:Salary
2030-06-02 * "Pay"
  Assets:Checking:Main 500 USD
  Income:Salary -500 USD
2030-06-08 * "Shop"
  Liabilities:Credit:North -85 USD
  Expenses:Home 85 USD
"""
    rows = [
        f"  Assets:Checking:Main -{amount} USD",
        f"  Liabilities:Credit:{card} {amount} USD",
    ]
    if bank is None:
        rows.reverse()
    journal += (f'{date} ! "Scheduled payment"\n' + "\n".join(rows) + "\n") * repeat
    entries, errors, _ = loader.load_string(journal)
    assert not errors
    north = "Liabilities:Credit:North"
    statement = billing.Statement(
        north, "2030-06-10", "85", "2030-06-20", None, "fetch", ""
    )
    snapshot = build_snapshot(
        entries,
        parse_config({}),
        dt.date(2030, 6, 18),
        statements={north: [statement]},
        cc_cards={north: {"fundingAccount": f"Assets:Checking:{bank}"}}
        if bank
        else None,
    )
    events = snapshot["plan"]["events"]
    assert len(snapshot["upcoming"]) == repeat
    assert len(events) == debits
    assert events[-1]["balance"] == 500 - 85 - (debits - 1) * amount
    assert snapshot["plan"]["statementPayments"] == 85
    (payment,) = [e for e in events if e["kind"] == "card"]
    assert payment["funding"][0]["account"] == f"Assets:Checking:{bank or 'Main'}"


def test_estimates_and_unbilled_charges_stay_out_of_closed_statement_total():
    entries, errors, _ = loader.load_string(
        """
2030-01-01 open Assets:Checking:Main
2030-01-01 open Liabilities:Credit:North
2030-01-01 open Expenses:Home
2030-06-08 * "Groceries"
  Liabilities:Credit:North -95.00 USD
  Expenses:Home 95.00 USD
2030-06-12 * "Payment"
  Liabilities:Credit:North 20.00 USD
  Assets:Checking:Main -20.00 USD
2030-06-16 * "Housewares"
  Liabilities:Credit:North -40.00 USD
  Expenses:Home 40.00 USD
"""
    )
    assert not errors
    account = "Liabilities:Credit:North"
    statement = billing.Statement(
        account, "2030-06-10", "95.00", "2030-06-26", None, "fetch", ""
    )
    snapshot = build_snapshot(
        entries,
        parse_config({}),
        dt.date(2030, 6, 18),
        statements={account: [statement]},
        expected={
            account: {
                "id": "2030-07-10",
                "dueDate": "2030-07-22",
                "estimatedBalance": "48.50",
            }
        },
    )
    assert snapshot["cards"]["total"] == 115
    assert snapshot["plan"]["statementPayments"] == 75
    assert [
        (event["basis"], event["amount"]) for event in snapshot["plan"]["events"]
    ] == [("statement", -75), ("expected", -48.5)]
