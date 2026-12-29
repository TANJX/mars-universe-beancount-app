"""plan-check lists overdue planned moves, double counts and copied amounts
(synthetic ledger in a temp dir; it only reads)."""

import datetime as dt
import json

from beancount import loader
from beancount_tooling import plan_check

ASOF = dt.date(2030, 6, 15)
HARBOR = "Assets:Checking:Harbor"
SAVE = "Assets:Saving:Harbor"

LEDGER = """
2030-01-01 open Assets:Checking:Harbor USD
2030-01-01 open Assets:Saving:Harbor USD
2030-01-01 open Expenses:Misc
2030-01-01 open Equity:Opening

2030-01-01 * "Opening"
  Assets:Checking:Harbor  5000.00 USD
  Assets:Saving:Harbor    5000.00 USD
  Equity:Opening

2030-06-02 * "Power company"
  Assets:Checking:Harbor  -80.00 USD
  Expenses:Misc

2030-05-27 * "Gym" "paid nine days early"
  Assets:Checking:Harbor  -45.00 USD
  Expenses:Misc

2030-06-20 ! "Car loan"
  tid: "car_loan:2030-06"
  Assets:Checking:Harbor  -300.00 USD
  Expenses:Misc
"""


def _plan(pid, date, amount, description, account=HARBOR, **extra):
    return {
        "op": "save",
        "id": pid,
        "date": date,
        "account": account,
        "amount": amount,
        "description": description,
        **extra,
    }


def _ledger(tmp_path, plans=(), transfers=(), docs=None):
    plan_dir = tmp_path / "journal" / "plan"
    plan_dir.mkdir(parents=True)
    journal = tmp_path / "journal" / "journal.beancount"
    journal.write_text(LEDGER)
    (plan_dir / "plans.jsonl").write_text("".join(json.dumps(p) + "\n" for p in plans))
    (plan_dir / "transfers.jsonl").write_text(
        "".join(json.dumps(t) + "\n" for t in transfers)
    )
    for rel, text in (docs or {}).items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    entries, errors, _ = loader.load_file(str(journal))
    assert not errors
    return plan_check.check(entries, tmp_path, ASOF)


def test_a_clean_ledger_reports_nothing(tmp_path):
    report = _ledger(tmp_path, [_plan("ok", "2030-06-01", "-80", "Power")])
    assert not report
    assert plan_check.render(report).startswith("plan-check: no overdue")


def test_an_unpaid_past_move_is_overdue_with_its_likely_row(tmp_path):
    report = _ledger(
        tmp_path,
        [
            _plan("gym", "2030-06-05", "-45", "Gym"),
            _plan("ghost", "2030-06-01", "-999", "Never happened"),
            _plan("fresh", "2030-06-13", "-10", "Inside the grace days"),
        ],
    )
    assert len(report.overdue) == 2
    gym, ghost = sorted(report.overdue, key=lambda r: "Gym" not in r)
    assert "Gym" in gym and "likely the -$45.00 row on 2030-05-27" in gym
    assert "Never happened" in ghost and "nothing posted" in ghost


def test_a_deleted_plan_and_an_edited_plan_use_the_last_line(tmp_path):
    report = _ledger(
        tmp_path,
        [
            _plan("gone", "2030-06-01", "-999", "Cancelled"),
            {"op": "delete", "id": "gone"},
            _plan("gym", "2030-06-05", "-45", "Gym"),
            _plan("gym", "2030-05-27", "-45", "Gym"),
        ],
    )
    assert not report.overdue


def test_a_plan_beside_a_forecast_is_a_double_count(tmp_path):
    report = _ledger(tmp_path, [_plan("loan", "2030-06-21", "-300.20", "Car loan")])
    (row,) = report.double
    assert "Car loan" in row and "2030-06-20" in row
    assert not _ledger(
        tmp_path / "b", [_plan("x", "2030-06-28", "-300", "Later")]
    ).double


def test_a_copied_amount_is_found_in_docs_and_context(tmp_path):
    docs = {
        "docs/ledger/running-items.md": "# Items\n\nPower bill: $37.45 from Harbor on 06-18.\n",
        "config/dashboard/context.json": '{"plan": [{"title": "Move $1,200"}]}\n',
        "docs/design/old.md": "An old note about $37.45.\n",
        "private/notes.md": "$37.45\n",
    }
    report = _ledger(
        tmp_path,
        [_plan("bill", "2030-06-18", "-37.45", "Power bill")],
        [
            {
                "op": "save",
                "id": "t",
                "date": "2030-06-17",
                "fromAccount": SAVE,
                "toAccount": HARBOR,
                "amount": "1200",
            }
        ],
        docs,
    )
    found = sorted(r.split(" repeats ")[0] for r in report.copies)
    # Only the default places are scanned; a round amount needs its date nearby.
    assert found == ["docs/ledger/running-items.md:3"]


def test_a_round_amount_counts_only_with_its_date_nearby(tmp_path):
    docs = {
        "docs/planning/plan.md": (
            "Policy: keep $1,500 as a buffer.\n\n\n\nRepay the $1,500 on Jun 18.\n"
        )
    }
    report = _ledger(tmp_path, [_plan("r", "2030-06-18", "-1500", "Friend")], docs=docs)
    assert [r.split(" repeats ")[0] for r in report.copies] == [
        "docs/planning/plan.md:5"
    ]


def test_paid_and_past_moves_are_not_scanned_for_copies(tmp_path):
    docs = {"docs/profile.md": "The power bill was $80.00 on 2030-06-01.\n"}
    report = _ledger(tmp_path, [_plan("ok", "2030-06-01", "-80", "Power")], docs=docs)
    assert not report.copies
