"""``plan-check``: a read-only look for planned cash moves that went wrong.

Each future cash move has one home: a recurring one in the forecast config,
anything else in the planner (``journal/plan/plans.jsonl`` and
``transfers.jsonl``). This lists what drifts away from that:

1. **Overdue**: a planned move past its date that no bank row paid, with the
   closest row that might be it.
2. **Double count**: a planned move and a forecast entry on the same account,
   within the grace days and the tolerance of each other. Both count in
   projected cash.
3. **Copies**: a line in a doc or in the dashboard context that repeats the
   exact amount of a move still to come.

It only reads files and prints warnings. Exit status is 0 unless the ledger
cannot be read; ``--strict`` makes any warning exit 1.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from beancount import loader
from beancount.core import data

from beancount_tooling import moves
from beancount_tooling.paths import get_journal_file, get_ledger_dir

PLANS_RELATIVE = Path("journal") / "plan" / "plans.jsonl"
TRANSFERS_RELATIVE = Path("journal") / "plan" / "transfers.jsonl"

#: Where a copied payment tends to end up. Globs under the ledger directory.
DEFAULT_DOCS = (
    "docs/profile.md",
    "docs/ledger/*.md",
    "docs/planning/*.md",
    "config/dashboard/context.json",
)

#: How far from its date an unpaid move's likely bank row may be.
LIKELY_DAYS = 14
#: Amounts below this are too common in prose to call a copy.
MIN_COPY_AMOUNT = Decimal(20)
#: A round amount is a copy only with the move's date within this many lines.
NEAR_LINES = 2


@dataclass(frozen=True)
class Move:
    """One planned move on one account (a plan, or one leg of a transfer)."""

    id: str
    date: str
    account: str
    amount: str
    description: str = ""
    card: str | None = None

    @property
    def value(self) -> Decimal:
        return moves.eval_amount(self.amount)


@dataclass
class Report:
    overdue: list[str] = field(default_factory=list)
    double: list[str] = field(default_factory=list)
    copies: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.overdue or self.double or self.copies)


def read_live(path: Path) -> list[dict]:
    """Live records of a planner event log: last ``save`` wins, ``delete`` removes."""
    live: dict[str, dict] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict) or not isinstance(ev.get("id"), str):
            continue
        if ev.get("op") == "delete":
            live.pop(ev["id"], None)
        elif ev.get("op") == "save":
            live[ev["id"]] = ev
    return list(live.values())


def _is_date(value) -> bool:
    try:
        dt.date.fromisoformat(str(value))
    except ValueError:
        return False
    return True


def load_moves(ledger_dir: Path) -> list[Move]:
    out: list[Move] = []
    for p in read_live(ledger_dir / PLANS_RELATIVE):
        if p.get("account") and _is_date(p.get("date")):
            out.append(
                Move(
                    p["id"],
                    str(p["date"]),
                    p["account"],
                    str(p.get("amount") or ""),
                    p.get("description") or "",
                    p.get("ccCardRef"),
                )
            )
    for t in read_live(ledger_dir / TRANSFERS_RELATIVE):
        src, dst = t.get("fromAccount"), t.get("toAccount")
        if not (src and dst and _is_date(t.get("date"))):
            continue
        amount = abs(moves.eval_amount(str(t.get("amount") or "")))
        text = t.get("description") or "transfer"
        out.append(Move(f"{t['id']}-from", str(t["date"]), src, str(-amount), text))
        out.append(Move(f"{t['id']}-to", str(t["date"]), dst, str(amount), text))
    return [m for m in out if m.value != 0]


def _rows(entries: list, asof: dt.date):
    """Bank rows up to ``asof`` and forecast rows after them, by account."""
    real: dict[tuple[str, str], list[Decimal]] = defaultdict(list)
    forecast: dict[str, list[tuple[dt.date, Decimal, str]]] = defaultdict(list)
    for t in entries:
        if not isinstance(t, data.Transaction):
            continue
        bank_real = moves.is_bank_real(t)
        for p in t.postings:
            if not p.account.startswith("Assets:") or p.units.currency != "USD":
                continue
            if bank_real and t.date <= asof:
                real[(t.date.isoformat(), p.account)].append(p.units.number)
            elif not bank_real and (t.meta or {}).get("tid"):
                forecast[p.account].append(
                    (t.date, p.units.number, t.payee or t.narration or "forecast")
                )
    return real, forecast


def _money(n: Decimal) -> str:
    return f"{'-' if n < 0 else ''}${abs(n):,.2f}"


def _likely(move: Move, real: dict, claimed: dict) -> str:
    """The closest unclaimed bank row for an unpaid move, in words."""
    day = dt.date.fromisoformat(move.date)
    taken = defaultdict(list)
    for key, amount in claimed.values():
        taken[key].append(amount)
    best = None
    for delta in range(-LIKELY_DAYS, LIKELY_DAYS + 1):
        d = (day + dt.timedelta(days=delta)).isoformat()
        free = list(real.get((d, move.account), []))
        for amount in taken.get((d, move.account), []):
            if amount in free:
                free.remove(amount)
        for amount in free:
            diff = abs(amount - move.value)
            if (amount < 0) != (move.value < 0) or diff > abs(move.value) / 10:
                continue
            rank = (diff, abs(delta))
            if best is None or rank < best[0]:
                best = (rank, d, amount)
    if best is None:
        return "nothing posted that looks like it"
    return f"likely the {_money(best[2])} row on {best[1]}"


def _amount_patterns(value: Decimal) -> list[re.Pattern]:
    n = abs(value).quantize(Decimal("0.01"))
    whole, cents = f"{n:,.2f}".split(".")
    plain = whole.replace(",", "")
    bodies = {f"{whole}.{cents}", f"{plain}.{cents}"}
    if cents == "00":
        bodies |= {whole, plain}
    return [
        re.compile(rf"(?<![\d.,]){re.escape(b)}(?![\d]|[.,]\d)") for b in sorted(bodies)
    ]


def _date_patterns(iso: str) -> list[re.Pattern]:
    """The ways a doc writes a day: 2030-06-07, 06-07, 6/7, Jun 7, June 7."""
    day = dt.date.fromisoformat(iso)
    month = day.strftime("%B")
    forms = [
        re.escape(iso),
        rf"(?<!\d)(?<!-){day.month:02d}-{day.day:02d}(?!\d)",
        rf"(?<![\d/]){day.month}/{day.day}(?![\d/])",
        rf"\b{month[:3]}[a-z]*\.? {day.day}(?!\d)",
    ]
    return [re.compile(f) for f in forms]


def check(
    entries: list,
    ledger_dir: Path,
    asof: dt.date,
    docs: Sequence[str] = DEFAULT_DOCS,
) -> Report:
    report = Report()
    planned = load_moves(ledger_dir)
    real, forecast = _rows(entries, asof)
    status, claimed = moves.annotate_past_state(planned, real, asof)

    for m in sorted(planned, key=lambda m: m.date):
        late = (asof - dt.date.fromisoformat(m.date)).days
        if status.get(m.id) == "unrealized" and late > moves.GRACE_DAYS:
            what = m.description or m.account
            report.overdue.append(
                f"{m.date} {_money(m.value)} {what} on {m.account}: {late} days "
                f"past, {_likely(m, real, claimed)}"
            )

    open_moves = [m for m in planned if status.get(m.id) != "realized"]
    for m in open_moves:
        day = dt.date.fromisoformat(m.date)
        for when, amount, label in forecast.get(m.account, ()):
            if (
                abs((when - day).days) <= moves.GRACE_DAYS
                and abs(amount - m.value) <= moves.TOLERANCE
            ):
                report.double.append(
                    f"{m.date} {_money(m.value)} {m.description or 'plan'} on "
                    f"{m.account} and the forecast '{label}' on {when}: both count"
                )

    future = [
        m
        for m in open_moves
        if m.date >= asof.isoformat() and abs(m.value) >= MIN_COPY_AMOUNT
    ]
    seen: set[tuple[str, int, str]] = set()
    files = sorted({f for g in docs for f in ledger_dir.glob(g) if f.is_file()})
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        rel = path.relative_to(ledger_dir).as_posix()
        for m in future:
            round_amount = m.value == m.value.to_integral_value()
            dates = _date_patterns(m.date)
            for pattern in _amount_patterns(m.value):
                for i, line in enumerate(lines, 1):
                    key = (rel, i, str(abs(m.value)))
                    if key in seen or not pattern.search(line):
                        continue
                    # A round figure turns up in prose all the time; call it a
                    # copy only when the move's date is written next to it.
                    near = " ".join(lines[max(0, i - 1 - NEAR_LINES) : i + NEAR_LINES])
                    if round_amount and not any(d.search(near) for d in dates):
                        continue
                    seen.add(key)
                    report.copies.append(
                        f"{rel}:{i} repeats {_money(abs(m.value))}, planned "
                        f"{m.date} ({m.description or m.account})"
                    )
    return report


def render(report: Report) -> str:
    if not report:
        return "plan-check: no overdue moves, double counts or copies."
    out: list[str] = []
    for title, rows in (
        ("Overdue: planned, past its date, not matched to a bank row", report.overdue),
        ("Double count: a plan and a forecast for the same move", report.double),
        ("Copies: a planned amount repeated outside its home", report.copies),
    ):
        if rows:
            out.append(f"{title} ({len(rows)})")
            out += [f"  - {r}" for r in rows]
    return "\n".join(out)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="plan-check",
        description="List overdue planned moves, plan/forecast double counts and "
        "copied amounts. Reads only.",
    )
    parser.add_argument(
        "--asof",
        type=dt.date.fromisoformat,
        default=None,
        metavar="YYYY-MM-DD",
        help="check as of this day (default: today)",
    )
    parser.add_argument(
        "--docs",
        action="append",
        default=None,
        metavar="GLOB",
        help="file glob under the ledger directory to scan for copied amounts "
        "(repeatable; replaces the defaults)",
    )
    parser.add_argument(
        "--strict", action="store_true", help="exit 1 when anything is listed"
    )
    args = parser.parse_args(argv)
    try:
        entries, _, _ = loader.load_file(str(get_journal_file()))
    except OSError as e:
        print(f"plan-check: cannot read the ledger: {e}", file=sys.stderr)
        return 2
    report = check(
        entries,
        get_ledger_dir(),
        args.asof or dt.date.today(),
        tuple(args.docs) if args.docs else DEFAULT_DOCS,
    )
    print(render(report))
    return 1 if args.strict and report else 0
