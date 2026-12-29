"""Build the mobile snapshot from loaded beancount entries.

The snapshot is one JSON-serialisable dict. Its top-level fields from schema
version 1 (``netWorth``, ``cash``, ``cards``, ``spend``, ``recent``, ...) keep
their names and meanings; version 2 adds ``meta``, ``accounts``, ``activity``
and ``plan``. The field-by-field reference lives with the app that reads it.

Sign conventions, in one place:

- Top-level ``cards`` values, liability groups under ``accounts`` and loan
  balances are amounts owed: positive means you owe, negative means a credit.
- Asset values are what you hold: negative means overdrawn.
- ``spend`` and ``recent`` amounts are spending: positive is money spent.
- ``activity.transactions[].amount`` is the cash effect on the row's account:
  negative is money leaving it (a purchase, a transfer out, a buy inside a
  brokerage account), positive is money arriving (income, a card payment
  landing on the card, a contribution, a sale).
- ``plan.events[].amount`` is the effect on cash: negative is money going out.

"Cash" everywhere means checking and savings accounts minus the configured
``accounts.cash_exclude`` (benefit balances that cannot be spent freely). An
excluded account is listed under the ``other`` group and still counts toward
net worth.
"""

from __future__ import annotations

import calendar
import collections
import datetime as dt
import re
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from beancount.core import data, prices

from beancount_tooling import billing, moves
from beancount_tooling.mobile.config import (
    MEASURE_BALANCE,
    MEASURE_CARD_SPEND,
    MEASURE_CONTRIBUTIONS,
    Goal,
    MobileConfig,
)
from beancount_tooling.mobile.equity import build_equity, vest_key_date
from beancount_tooling.mobile.goals import card_spend, contributions
from beancount_tooling.mobile.leave import LeaveFiles, build_leave
from beancount_tooling.mobile.logos import LogoResolver, url_template
from beancount_tooling.mobile.payees import PayeeLabel, RowContext
from beancount_tooling.mobile.payees import display as payee_display

SCHEMA_VERSION = 2

# Balances smaller than this are left out of account lists.
TRIVIAL = Decimal("0.5")
# Months of net-worth history, months of spending history.
SERIES_MONTHS = 24
SPEND_MONTHS = 13
RECENT_LIMIT = 40

ZERO = Decimal(0)
BALANCE_SHEET = ("Assets", "Liabilities")

KIND_EXPENSE = "expense"
KIND_INCOME = "income"
KIND_TRANSFER = "transfer"
KIND_CARD_PAYMENT = "card payment"
KIND_INVESTMENT = "investment"
KIND_LOAN_PAYMENT = "loan payment"

GROUPS = (
    # id, name, kind, has a meaningful 30-day change
    ("cash", "Cash", "asset", True),
    ("cards", "Credit cards", "liability", False),
    ("investments", "Investments", "asset", True),
    ("loans", "Loans", "liability", True),
    ("receivables", "Receivables", "asset", False),
    ("payables", "Payables", "liability", False),
    ("other", "Other", "asset", True),
)


def _r2(x: Any) -> float:
    return round(float(x), 2)


def _month_end(y: int, m: int) -> dt.date:
    return dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)


def _add_months(ym: tuple[int, int], n: int) -> tuple[int, int]:
    i = ym[0] * 12 + ym[1] - 1 + n
    return i // 12, i % 12 + 1


def _exp_cat(account: str) -> str:
    parts = account.split(":")
    return parts[1] if len(parts) > 1 else parts[0]


def _label(t: data.Transaction) -> tuple[str, str]:
    """(payee, note): the narration stands in for a missing payee."""
    return (t.payee or t.narration or ""), (t.narration or "" if t.payee else "")


class _Ledger:
    """Transactions, prices and USD balances at the dates the snapshot needs."""

    def __init__(self, entries: list, asof: dt.date):
        self.asof = asof
        self.price_map = prices.build_price_map(entries)
        self.txs = sorted(
            (e for e in entries if isinstance(e, data.Transaction)),
            key=lambda t: t.date,
        )
        self.commodity_names = {
            e.currency: e.meta.get("name")
            for e in entries
            if isinstance(e, data.Commodity) and e.meta.get("name")
        }

        y, m = _add_months((asof.year, asof.month), -SERIES_MONTHS)
        month_ends = []
        while (y, m) < (asof.year, asof.month):
            month_ends.append(_month_end(y, m))
            y, m = _add_months((y, m), 1)
        self.year_start = dt.date(asof.year - 1, 12, 31)
        self.checkpoints = sorted(
            set(month_ends)
            | {asof - dt.timedelta(days=d) for d in (30, 7, 1)}
            | {asof, self.year_start}
        )
        self.series_dates = sorted(
            set(month_ends) | {asof - dt.timedelta(days=d) for d in (30, 7, 1)} | {asof}
        )

        units: dict[str, dict[str, Decimal]] = collections.defaultdict(
            lambda: collections.defaultdict(Decimal)
        )
        self.snaps: dict[dt.date, dict[str, Decimal]] = {}
        self.units_now: dict[str, dict[str, Decimal]] = {}
        ci = 0
        for t in [*self.txs, None]:
            while ci < len(self.checkpoints) and (
                t is None or t.date > self.checkpoints[ci]
            ):
                d = self.checkpoints[ci]
                self.snaps[d] = {
                    a: sum((self.usd(c, n, d) for c, n in inv.items()), ZERO)
                    for a, inv in units.items()
                    if a.startswith(BALANCE_SHEET)
                }
                if d == asof:
                    self.units_now = {
                        a: dict(inv)
                        for a, inv in units.items()
                        if a.startswith(BALANCE_SHEET)
                    }
                ci += 1
            if t is None or t.date > asof:
                break
            for p in t.postings:
                units[p.account][p.units.currency] += p.units.number

        self.now = self.snaps[asof]
        self.past = [t for t in self.txs if t.date <= asof]
        self.future = [t for t in self.txs if t.date > asof]

    def price(self, cur: str, date: dt.date) -> tuple[dt.date | None, Decimal | None]:
        if cur == "USD":
            return None, Decimal(1)
        return prices.get_price(self.price_map, (cur, "USD"), date)

    def usd(self, cur: str, num: Decimal, date: dt.date) -> Decimal:
        if cur == "USD":
            return num
        _, p = self.price(cur, date)
        return num * p if p is not None else ZERO

    def val(self, p: data.Posting, date: dt.date) -> Decimal:
        """Posting value in USD. A USD price on the posting wins over the
        market price (foreign-currency legs booked with their USD cost)."""
        if p.units.currency == "USD":
            return p.units.number
        if p.price is not None and p.price.currency == "USD":
            return p.units.number * p.price.number
        return self.usd(p.units.currency, p.units.number, date)

    def trade_val(self, p: data.Posting, date: dt.date) -> Decimal:
        """Like :meth:`val`, but a lot's USD cost beats the market price."""
        if p.units.currency == "USD":
            return p.units.number
        if p.price is not None and p.price.currency == "USD":
            return p.units.number * p.price.number
        if (
            p.cost is not None
            and p.cost.currency == "USD"
            and p.cost.number is not None
        ):
            return p.units.number * p.cost.number
        return self.usd(p.units.currency, p.units.number, date)

    def total(self, d: dt.date, prefix: tuple[str, ...] | str = BALANCE_SHEET) -> float:
        return float(sum(v for a, v in self.snaps[d].items() if a.startswith(prefix)))

    def total_where(self, d: dt.date, keep) -> float:
        """Sum of the balances on ``d`` of the accounts ``keep`` accepts."""
        return float(sum(v for a, v in self.snaps[d].items() if keep(a)))

    def balance(self, prefix: str, d: dt.date | None = None) -> Decimal:
        snap = self.now if d is None else self.snaps[d]
        return sum((v for a, v in snap.items() if a.startswith(prefix)), ZERO)


class _Names:
    """Display names: the config's overrides, else the account path made readable."""

    def __init__(self, cfg: MobileConfig):
        self.cfg = cfg

    def display(self, account: str, fallback: str | None = None) -> str:
        if not account:
            return ""
        named = self.cfg.display_names.get(account)
        if named:
            return named
        # "Assets:Gift-Card:*": "{name} gift card" names a whole subtree.
        parts = account.split(":")
        for i in range(len(parts) - 1, 0, -1):
            pattern = self.cfg.display_names.get(":".join(parts[:i]) + ":*")
            if pattern:
                rest = " ".join(parts[i:]).replace("-", " ")
                return pattern.replace("{name}", rest)
        if fallback is None:
            fallback = ":".join(parts[2:]) or parts[-1]
        return fallback.replace("-", " ").replace(":", " ")

    def investment(self, account: str) -> str:
        """Name of the investment account an account path rolls up into."""
        parts = account.split(":")
        for g in self.cfg.investments:
            if account.startswith(g.prefix):
                if g.name is not None:
                    return g.name
                if g.component is not None and len(parts) > g.component:
                    return parts[g.component]
        return parts[2] if len(parts) > 2 else parts[-1]


def _common_prefix(accounts: list[str]) -> str:
    split = [a.split(":") for a in accounts]
    out = []
    for comps in zip(*split):
        if len(set(comps)) != 1:
            break
        out.append(comps[0])
    return ":".join(out)


# ---- accounts ----------------------------------------------------------------


def _group_of(account: str, cfg: MobileConfig) -> str:
    a = cfg.accounts
    if a.cash_excluded(account):
        return "other"
    for gid, prefixes in (
        ("cards", a.cards),
        ("loans", a.loans),
        ("payables", a.payables),
        ("cash", a.cash),
        ("investments", a.investments),
        ("receivables", a.receivables),
    ):
        if account.startswith(prefixes):
            return gid
    return "other"


def _entry_key(
    account: str, gid: str, names: _Names, cfg: MobileConfig
) -> tuple[str, str]:
    """(roll-up key, short name) for one ledger account inside its group."""
    parts = account.split(":")
    if gid == "other" and cfg.accounts.cash_excluded(account):
        # Keeps the name it had as a cash account ("Harbor", not "Checking:Harbor").
        return ":".join(parts[:3]), ":".join(parts[2:3])
    if gid == "investments":
        name = names.investment(account)
        return name, name
    if gid == "receivables":
        return ":".join(parts[:4]), ":".join(parts[2:4])
    if gid == "other":
        return account, ":".join(parts[1:])
    return ":".join(parts[:3]), ":".join(parts[2:3])


def _due_date(day: int, asof: dt.date) -> dt.date:
    def clamp(y: int, m: int) -> dt.date:
        return dt.date(y, m, min(day, calendar.monthrange(y, m)[1]))

    due = clamp(asof.year, asof.month)
    if due <= asof:
        y, m = _add_months((asof.year, asof.month), 1)
        due = clamp(y, m)
    return due


def _holdings(led: _Ledger, members: list[str]) -> list[dict]:
    units: dict[str, Decimal] = collections.defaultdict(Decimal)
    for a in members:
        for cur, n in led.units_now.get(a, {}).items():
            units[cur] += n
    if set(units) <= {"USD"}:
        return []
    out = []
    for cur, n in units.items():
        value = led.usd(cur, n, led.asof)
        if abs(n) < Decimal("0.00000001") or (
            cur == "USD" and abs(n) < Decimal("0.005")
        ):
            continue
        price_date, price = led.price(cur, led.asof)
        out.append(
            {
                "symbol": cur,
                "name": "Cash" if cur == "USD" else led.commodity_names.get(cur),
                "units": round(float(n), 8),
                "price": None if price is None else round(float(price), 6),
                "priceDate": price_date.isoformat() if price_date else None,
                "value": _r2(value),
            }
        )
    return sorted(out, key=lambda h: -h["value"])


def _card_billing(
    statements: list, day: Any, asof: dt.date
) -> tuple[dt.date | None, float | None, str | None] | None:
    """(due date, statement amount, statement id) for a card with closed statements on
    record, from the newest one closed on or before ``asof``. None when the
    card has none: the caller then synthesises both from the card settings.

    While that statement's due date has not passed, it gives both (a missing
    due date is predicted from the card's ``paymentDueDay``). Once it has
    passed, nothing is billed until the next statement closes: the due date
    is the next ``paymentDueDay`` and the amount and id are unknown (None). The typed
    ``statementBalance`` setting is never used for such a card: it stopped
    being maintained when the card got statement records."""
    closed = [s for s in statements if s.id <= asof.isoformat()]
    if not closed:
        return None
    stmt = max(closed, key=lambda s: s.id)
    if stmt.dueDate:
        due = dt.date.fromisoformat(stmt.dueDate)
    else:
        due = billing.predict_due(dt.date.fromisoformat(stmt.id), day)
    if due is not None and due >= asof:
        return due, float(stmt.statementBalance), stmt.id
    return (_due_date(day, asof) if billing.valid_day(day) else None), None, None


def _credited_since(led: _Ledger, card: str, closed: str) -> Decimal:
    """Payments and credits posted to a card after its statement closed."""
    since = dt.date.fromisoformat(closed)
    return sum(
        (
            p.units.number
            for t in led.past
            if t.date > since and t.flag == "*"
            for p in t.postings
            if p.account.startswith(card)
            and p.units.currency == "USD"
            and p.units.number > 0
        ),
        ZERO,
    )


# A planned move counts as paid once a bank row moves its money: same account,
# within the grace days of the plan date, amount within the tolerance. The web
# planner decides it with the same function (``moves.annotate_past_state``).
PLAN_GRACE_DAYS = moves.GRACE_DAYS
PLAN_TOLERANCE = moves.TOLERANCE

# An unmatched move this many days past its date stops counting in projected
# cash. The planner's default window starts the same number of days back.
MOVE_STALE_DAYS = 15

# A ledger link (``^name``) typed into a plan's description ties the plan to a
# ledger thread; it is not part of the label shown.
_LINK = re.compile(r"\s*\^\S+")


def _plan_amount(plan: dict) -> Decimal | None:
    try:
        return abs(Decimal(str(plan.get("amount")).strip()))
    except ArithmeticError:
        return None


def _valid_date(value: Any) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError:
        return None


def _account_type(account: str) -> str:
    """``Assets:Saving:Harbor`` -> ``saving``: the account's kind, lower-cased."""
    parts = account.split(":")
    return parts[1].lower() if len(parts) > 2 else parts[-1].lower()


def _transfer_legs(transfers: list[dict] | None) -> list[dict]:
    """Each planner transfer as two one-account moves, out of ``fromAccount``
    and into ``toAccount``, with the ids the planner grid gives its legs."""
    out: list[dict] = []
    for tr in transfers or []:
        amount = _plan_amount(tr)
        src, dst = tr.get("fromAccount"), tr.get("toAccount")
        if amount is None or not src or not dst or not tr.get("id"):
            continue
        base = {
            "date": tr.get("date"),
            "description": tr.get("description") or "",
            "_transfer": tr["id"],
        }
        # The arriving leg first: on the day's running total the money is
        # never missing between the two legs, so a transfer cannot set a false low.
        out.append(
            {
                **base,
                "id": f"{tr['id']}-to",
                "account": dst,
                "amount": str(amount),
                "_other": src,
            }
        )
        out.append(
            {
                **base,
                "id": f"{tr['id']}-from",
                "account": src,
                "amount": str(-amount),
                "_other": dst,
            }
        )
    return out


def _settled_moves(led: _Ledger, plans: list[dict]) -> set[str]:
    """Ids of the planned moves a bank row has already paid.

    One pass over every plan (card payments, one-off plans, transfer legs),
    so two plans never claim the same row. Bank rows are posted ones and
    bank-pending ones (``moves.is_bank_real``)."""
    rows: dict[tuple[str, str], list[Decimal]] = collections.defaultdict(list)
    for t in led.past:
        if not moves.is_bank_real(t):
            continue
        for p in t.postings:
            if p.account.startswith("Assets:") and p.units.currency == "USD":
                rows[(t.date.isoformat(), p.account)].append(p.units.number)
    usable = [
        SimpleNamespace(
            id=p["id"],
            date=str(p["date"]),
            account=p["account"],
            amount=p.get("amount"),
        )
        for p in plans
        if p.get("id") and p.get("account") and _valid_date(p.get("date"))
    ]
    status, _ = moves.annotate_past_state(usable, rows, led.asof)
    return {i for i, state in status.items() if state == "realized"}


def _index_card_plans(
    plans: list[dict] | None, settled: set[str]
) -> dict[str, list[dict]]:
    """The planner's card-payment plans by card, each copied with ``paid``
    (``_settled_moves``). Plans without a usable date, account or amount are
    dropped."""
    out: dict[str, list[dict]] = collections.defaultdict(list)
    for plan in sorted(plans or [], key=lambda p: str(p.get("date"))):
        if (
            _plan_amount(plan) is None
            or _valid_date(plan.get("date")) is None
            or not plan.get("account")
            or not plan.get("ccCardRef")
        ):
            continue
        out[plan["ccCardRef"]].append({**plan, "paid": plan.get("id") in settled})
    return out


def _plans_for(
    card_plans: dict[str, list[dict]],
    card: str,
    statement_id: str | None,
    due: str | None,
) -> list[dict]:
    """The override plans for one statement of a card, by date: tagged with
    the statement's id, or (legacy plans with no id) with its due month."""
    out = []
    for plan in card_plans.get(card, ()):
        sid = plan.get("ccStatementId")
        if sid:
            hit = statement_id is not None and sid == statement_id
        else:
            hit = due is not None and plan.get("ccCycleMonth") == due[:7]
        if hit:
            out.append(plan)
    return out


def _paid_total(plans: list[dict]) -> Decimal:
    return sum((_plan_amount(p) for p in plans if p["paid"]), ZERO)


def _main_funder(plans: list[dict]) -> str | None:
    """The account paying most of what the plans have yet to pay, or once
    they are all paid, the one that paid most."""
    open_ = [p for p in plans if not p["paid"]] or plans
    return max(open_, key=_plan_amount)["account"] if open_ else None


def _build_accounts(
    led: _Ledger,
    cfg: MobileConfig,
    names: _Names,
    cc_cards: dict,
    statements: dict | None = None,
    card_plans: dict[str, list[dict]] | None = None,
) -> dict[str, dict]:
    """Every balance-sheet account rolled up into its group, keyed by group id.

    A card's open statement is reduced by planner plans already paid from the
    bank (a payment can leave the bank before the card is credited), and its
    ``fundedBy`` follows those plans: the account paying most of the rest."""
    d30_date = led.asof - dt.timedelta(days=30)
    then = led.snaps[d30_date]
    rolled: dict[str, dict[str, dict]] = {gid: {} for gid, *_ in GROUPS}
    for account in sorted(set(led.now) | set(then)):
        gid = _group_of(account, cfg)
        key, name = _entry_key(account, gid, names, cfg)
        e = rolled[gid].setdefault(
            key, {"name": name, "members": [], "now": ZERO, "then": ZERO}
        )
        e["members"].append(account)
        e["now"] += led.now.get(account, ZERO)
        e["then"] += then.get(account, ZERO)

    loans = {loan.account: loan for loan in cfg.loans}
    groups: dict[str, dict] = {}
    for gid, gname, kind, has_d30 in GROUPS:
        sign = -1 if kind == "liability" else 1
        rows = []
        for key, e in rolled[gid].items():
            if abs(e["now"]) < TRIVIAL:
                continue
            path = _common_prefix(e["members"]) if gid == "investments" else key
            fallback = e["name"]
            row: dict[str, Any] = {
                "account": path,
                "name": e["name"],
                "displayName": "",
                "value": _r2(sign * e["now"]),
                "d30": _r2(sign * (e["now"] - e["then"])) if has_d30 else None,
                "holdings": _holdings(led, e["members"]),
            }
            if gid == "cash":
                savings = path.startswith(cfg.accounts.savings)
                row["type"] = "savings" if savings else "checking"
                if savings:
                    fallback += " savings"
            elif gid == "cards":
                meta = cc_cards.get(path, {})
                day = meta.get("paymentDueDay")
                funding = meta.get("fundingAccount") or ""
                fact = _card_billing((statements or {}).get(path, ()), day, led.asof)
                # The open statement, when one is on record: its closing date
                # and what is left of it after payments and credits since.
                # A plan paid from the bank but not yet credited to the card
                # counts as paid too (the larger of the two, never both).
                row["statementId"] = fact[2] if fact else None
                plans = _plans_for(
                    card_plans or {},
                    path,
                    fact[2] if fact else None,
                    fact[0].isoformat() if fact and fact[0] else None,
                )
                row["statementRemaining"] = (
                    _r2(
                        max(
                            Decimal(str(fact[1]))
                            - max(
                                _credited_since(led, path, fact[2]),
                                _paid_total(plans),
                            ),
                            ZERO,
                        )
                    )
                    if fact and fact[2]
                    else None
                )
                if fact:
                    # Statements on record win over the settings.
                    row["due"] = fact[0].isoformat() if fact[0] else None
                    row["statement"] = fact[1]
                    row["fundedBy"] = funding.split(":")[-1]
                    row["fundedByName"] = names.display(funding) if funding else None
                else:
                    row["due"] = _due_date(day, led.asof).isoformat() if day else None
                    row["statement"] = (
                        float(meta.get("statementBalance") or 0) if day else None
                    )
                    row["fundedBy"] = funding.split(":")[-1] if day else None
                    row["fundedByName"] = (
                        names.display(funding) if day and funding else None
                    )
                    plans = _plans_for(card_plans or {}, path, None, row["due"])
                funder = _main_funder(plans)
                if funder and row["due"]:
                    row["fundedBy"] = funder.split(":")[-1]
                    row["fundedByName"] = names.display(funder)
            elif gid == "loans":
                loan = loans.get(path)
                fallback = loan.name if loan else fallback
                row["original"] = loan.original if loan else None
                row["payment"] = loan.payment if loan else None
                row["payoff"] = (
                    loan.payoff.isoformat() if loan and loan.payoff else None
                )
            elif gid == "other" and cfg.accounts.cash_excluded(path):
                row["cashExcluded"] = True
            row["displayName"] = names.display(path, fallback)
            rows.append(row)
        rows.sort(key=lambda r: -abs(r["value"]))
        groups[gid] = {
            "id": gid,
            "name": gname,
            "kind": kind,
            "total": _r2(sum(r["value"] for r in rows)),
            "d30": _r2(sum(r["d30"] for r in rows)) if has_d30 else None,
            "accounts": rows,
        }
    return groups


# ---- spending ----------------------------------------------------------------


def _build_spend(led: _Ledger, cfg: MobileConfig) -> tuple[dict, dict, float, list]:
    """(spend, income, savingsRate3m, per-month spend by category)."""
    asof = led.asof
    monthly: dict = collections.defaultdict(lambda: collections.defaultdict(Decimal))
    daily: dict = collections.defaultdict(lambda: collections.defaultdict(Decimal))
    flex: dict = collections.defaultdict(lambda: collections.defaultdict(Decimal))
    income: dict = collections.defaultdict(Decimal)
    for t in led.past:
        ym = t.date.strftime("%Y-%m")
        for p in t.postings:
            is_expense = p.account.startswith("Expenses")
            if p.units.currency != "USD" and not is_expense:
                continue
            v = led.val(p, t.date)
            if is_expense:
                cat = _exp_cat(p.account)
                monthly[ym][cat] += v
                daily[ym][t.date.day] += v
                if cat not in cfg.day_to_day_exclude:
                    flex[ym][t.date.day] += v
            elif p.account.startswith("Income"):
                income[ym] -= v

    cur = asof.strftime("%Y-%m")
    months = [
        "{:04d}-{:02d}".format(*_add_months((asof.year, asof.month), -i))
        for i in range(SPEND_MONTHS - 1, -1, -1)
    ]
    first = min(monthly, default=cur)
    months = [m for m in months if m >= first]
    prior = [m for m in months if m < cur]
    totals = {m: sum(monthly[m].values(), ZERO) for m in prior}
    # "Usual" is the last 3 complete months that are not outliers (a one-off
    # month at twice the median would drag the comparison).
    usual_months: list[str] = []
    if totals:
        median = sorted(totals.values())[len(totals) // 2]
        usual_months = [m for m in prior if totals[m] < 2 * median][-3:]

    def cum(ym: str, upto: int, src: dict) -> list[int]:
        run, out = ZERO, []
        for d in range(1, upto + 1):
            run += src[ym].get(d, ZERO)
            out.append(round(float(run)))
        return out

    def usual_curve(src: dict) -> list[int]:
        if not usual_months:
            return [0] * 31
        curves = [cum(m, 31, src) for m in usual_months]
        return [round(sum(c) / len(usual_months)) for c in zip(*curves)]

    mtd_curve = cum(cur, asof.day, daily)
    avg_curve = usual_curve(daily)
    flex_mtd = cum(cur, asof.day, flex)
    flex_avg = usual_curve(flex)
    n_usual = max(len(usual_months), 1)
    cats = sorted(monthly[cur].items(), key=lambda kv: -kv[1])

    def day_total(d: dt.date) -> Decimal:
        return daily[d.strftime("%Y-%m")].get(d.day, ZERO)

    spend = {
        "mtd": _r2(sum(monthly[cur].values(), ZERO)),
        "usualByToday": avg_curve[asof.day - 1],
        "usualMonth": avg_curve[-1],
        "flex": {
            "mtd": flex_mtd[-1],
            "usualByToday": flex_avg[asof.day - 1],
            "usualMonth": flex_avg[-1],
            "mtdCurve": flex_mtd,
            "usualCurve": flex_avg,
        },
        "mtdCurve": mtd_curve,
        "usualCurve": avg_curve,
        "categories": [
            {
                "name": k,
                "value": _r2(v),
                "usual": _r2(
                    sum((monthly[m].get(k, ZERO) for m in usual_months), ZERO) / n_usual
                ),
            }
            for k, v in cats
            if v > 0
        ],
        "byMonth": [
            {"month": m, "value": round(float(sum(monthly[m].values(), ZERO)))}
            for m in months
        ],
        "dayToDayExclude": list(cfg.day_to_day_exclude),
        "today": _r2(day_total(asof)),
        "last7": [
            _r2(day_total(asof - dt.timedelta(days=i))) for i in range(6, -1, -1)
        ],
    }
    income_out = {
        "mtd": _r2(income[cur]),
        "byMonth": [{"month": m, "value": round(float(income[m]))} for m in months],
    }
    inc3 = sum((income[m] for m in usual_months), ZERO)
    exp3 = sum((totals[m] for m in usual_months), ZERO)
    savings_rate = round(float((inc3 - exp3) / inc3), 3) if inc3 else 0.0

    def split(total: Decimal, day_to_day: Decimal) -> dict:
        """A total with its fixed (excluded categories) and day-to-day parts."""
        return {
            "total": _r2(total),
            "fixed": _r2(total - day_to_day),
            "dayToDay": _r2(day_to_day),
        }

    def through(ym: str, src: dict) -> Decimal:
        """Spend in ``ym`` through the snapshot's day of month."""
        return sum((v for d, v in src[ym].items() if d <= asof.day), ZERO)

    by_month = [
        {
            "month": m,
            **split(sum(monthly[m].values(), ZERO), sum(flex[m].values(), ZERO)),
            # Where the month stood on this day of the month: a month in
            # progress compares with these, not with full months.
            "throughDay": {
                "day": asof.day,
                **split(through(m, daily), through(m, flex)),
            },
            "categories": [
                {"name": k, "value": _r2(v)}
                for k, v in sorted(monthly[m].items(), key=lambda kv: -kv[1])
                if abs(v) >= Decimal("0.005")
            ],
        }
        for m in months
    ]
    return spend, income_out, savings_rate, by_month


# ---- recent, upcoming, activity ----------------------------------------------


def _with_logo(row: dict, domain: str | None) -> dict:
    """Adds ``logoDomain`` to a row; the key is left out when there is none."""
    if domain:
        row["logoDomain"] = domain
    return row


def _shown(
    row: dict,
    labels: tuple[PayeeLabel, ...] | None,
    ctx: RowContext | None,
    *,
    title: str = "payee",
    note: str = "narration",
    raw: str = "rawPayee",
) -> dict:
    """Replaces a row's raw payee text with its display name (``payees``),
    keeping the original under ``raw`` when it changed. ``labels`` None turns
    the cleanup off. Only text fields change."""
    if labels is None:
        return row
    d = payee_display(row[title], row[note], ctx, labels)
    row[title], row[note] = d.payee, d.narration
    if d.changed:
        row[raw] = d.raw
    return row


def _build_recent(
    led: _Ledger,
    cfg: MobileConfig,
    logos: LogoResolver | None = None,
    labels: tuple[PayeeLabel, ...] | None = None,
) -> list[dict]:
    paying = cfg.accounts.cards + cfg.accounts.checking + cfg.accounts.paying
    out = []
    for t in reversed(led.past):
        if t.flag != "*":
            continue
        e = [p for p in t.postings if p.account.startswith("Expenses")]
        if not e:
            continue
        amount = sum((led.val(p, t.date) for p in e), ZERO)
        src = next((p.account for p in t.postings if p.account.startswith(paying)), "")
        payee, note = _label(t)
        top = max(e, key=lambda p: p.units.number).account
        row = _with_logo(
            {
                "date": t.date.isoformat(),
                "payee": payee,
                "note": note,
                "amount": _r2(amount),
                "category": _exp_cat(top),
                "account": src.split(":")[-1],
            },
            logos.domain(payee, accounts=(top,)) if logos else None,
        )
        ctx = RowContext(
            kind=KIND_EXPENSE, category=row["category"], amount=-row["amount"]
        )
        out.append(_shown(row, labels, ctx, note="note"))
        if len(out) == RECENT_LIMIT:
            break
    return out


def _build_upcoming(
    led: _Ledger,
    cfg: MobileConfig,
    horizon: dt.date,
    labels: tuple[PayeeLabel, ...] | None = None,
) -> list[dict]:
    """Future-dated entries (forecasts) that touch cash or a card. A label
    cleaned for display keeps the ledger's text in ``rawLabel``, which is what
    the plan's event rules match."""
    legs_in = cfg.accounts.cash + cfg.accounts.cards
    out = []
    for t in led.future:
        if t.date > horizon:
            continue
        legs = [
            p
            for p in t.postings
            if p.account.startswith(legs_in) and p.units.currency == "USD"
        ]
        if not legs:
            continue
        # Legs in accounts excluded from cash move no spendable money.
        outside = sum(
            (p.units.number for p in legs if cfg.accounts.cash_excluded(p.account)),
            ZERO,
        )
        net = sum((p.units.number for p in legs), ZERO) - outside
        only_outside = all(cfg.accounts.cash_excluded(p.account) for p in legs)
        if any(p.account.startswith(cfg.accounts.salary) for p in t.postings):
            kind = "income"
        elif only_outside:
            kind = "in" if outside > 0 else "out"
        elif abs(net) < Decimal("0.005") and any(
            p.account.startswith(cfg.accounts.cards) for p in legs
        ):
            kind = "card payment"
        elif abs(net) < Decimal("0.005"):
            kind = "transfer"
        else:
            kind = "in" if net > 0 else "out"
        amount = net if kind != "card payment" else max(p.units.number for p in legs)
        label, note = _label(t)
        row = {
            "date": t.date.isoformat(),
            "label": label,
            "note": note,
            "amount": _r2(amount),
            "kind": kind,
            "account": legs[0].account.split(":")[-1],
            "accountPath": legs[0].account,
        }
        if abs(outside) >= Decimal("0.005"):
            row["nonCashAmount"] = _r2(outside)
        cash_legs = [
            {"account": p.account, "amount": _r2(p.units.number)}
            for p in legs
            if cfg.accounts.is_cash(p.account)
        ]
        if cash_legs:
            row["cashLegs"] = cash_legs
        if kind == "card payment" and len(legs) == 2 and len(cash_legs) == 1:
            # The cash posting can appear first or last in the transaction.
            card = next(
                (p for p in legs if p.account.startswith(cfg.accounts.cards)), None
            )
            if (
                card is not None
                and card.units.number > 0
                and cash_legs[0]["amount"] < 0
            ):
                row["cardAccount"] = card.account
        out.append(
            _shown(row, labels, None, title="label", note="note", raw="rawLabel")
        )
    return out


def _salary_contributions(
    led: _Ledger, cfg: MobileConfig, names: _Names, horizon: dt.date
) -> list[dict]:
    """Forecast salary that lands somewhere other than cash: retirement and
    benefit accounts paid straight from the paycheck. One row per account per
    transaction, soonest first."""
    a = cfg.accounts
    out = []
    for t in led.future:
        if t.date > horizon:
            continue
        if not any(p.account.startswith(a.salary) for p in t.postings):
            continue
        payee, narration = _label(t)
        rule = next(
            (
                r
                for r in cfg.event_rules
                if r.matches(payee, narration) and not r.paycheck
            ),
            None,
        )
        landed: dict[str, Decimal] = collections.defaultdict(Decimal)
        for p in t.postings:
            if (
                p.units.currency == "USD"
                and p.account.startswith("Assets")
                and not a.is_cash(p.account)
                and not p.account.startswith(a.clearing)
            ):
                landed[p.account] += p.units.number
        for account, amount in landed.items():
            if amount < Decimal("0.005"):
                continue
            if account.startswith(a.investments):
                name = names.investment(account)
                path = account.removesuffix(":USD")
            else:
                name, path = names.display(account), account
            out.append(
                {
                    "name": rule.label if rule and rule.label else name,
                    "amount": _r2(amount),
                    "account": path,
                    "date": t.date.isoformat(),
                }
            )
    return out


def _classify(
    t: data.Transaction, led: _Ledger, cfg: MobileConfig
) -> tuple[str, Decimal, str, str | None, str | None]:
    """(kind, signed amount, primary account, category, subcategory)."""
    a = cfg.accounts
    ps = t.postings
    exp = [p for p in ps if p.account.startswith("Expenses")]
    inc = [p for p in ps if p.account.startswith("Income")]
    inv = [p for p in ps if p.account.startswith(a.investments)]
    sheet = [p for p in ps if p.account.startswith(BALANCE_SHEET)]
    outside = [p for p in sheet if not p.account.startswith(a.investments)]

    def first(prefixes: tuple[str, ...], pool: list | None = None) -> str | None:
        for prefix in prefixes:
            for p in sheet if pool is None else pool:
                if p.account.startswith(prefix):
                    return p.account
        return None

    def moved(account: str) -> Decimal:
        return sum((led.val(p, t.date) for p in ps if p.account == account), ZERO)

    def primary() -> str:
        return (
            first(a.cards + a.checking + a.savings + a.paying)
            or first(a.loans + a.investments + a.payables + a.receivables)
            or first(
                tuple(p.account for p in sheet if not p.account.startswith(a.clearing))
            )
            or first(a.clearing)
            or ""
        )

    if inv and (any(p.units.currency != "USD" for p in inv) or outside):
        cash_legs = [p for p in inv if p.units.currency == "USD"]
        if cash_legs and not outside:
            # A trade inside the account: its cash leg (a buy spends cash).
            amount = sum((p.units.number for p in cash_legs), ZERO)
        else:
            # Value arriving in (+) or leaving (-) the investment accounts.
            amount = sum((led.trade_val(p, t.date) for p in inv), ZERO)
        return KIND_INVESTMENT, amount, inv[0].account, None, None

    loan_legs = [p for p in ps if p.account.startswith(a.loans) and p.units.number > 0]
    payer = first(a.cash, [p for p in sheet if p.units.number < 0])
    if loan_legs and payer:
        return KIND_LOAN_PAYMENT, moved(payer), payer, None, None

    if exp:
        top = max(exp, key=lambda p: p.units.number).account
        parts = top.split(":")
        amount = -sum((led.val(p, t.date) for p in exp), ZERO)
        return (
            KIND_EXPENSE,
            amount,
            primary(),
            _exp_cat(top),
            ":".join(parts[2:]) or None,
        )
    if inc:
        amount = -sum((led.val(p, t.date) for p in inc), ZERO)
        account = primary()
        through = moved(account)
        if abs(amount) * 2 < abs(through):
            # Mostly money changing accounts (a repayment with a rounding
            # gain, a discounted gift card): show what moved, not the sliver.
            return KIND_TRANSFER, through, account, None, None
        parts = inc[0].account.split(":")
        return (
            KIND_INCOME,
            amount,
            account,
            _exp_cat(inc[0].account),
            ":".join(parts[2:]) or None,
        )

    card = first(a.cards, [p for p in sheet if p.units.number > 0])
    if card and all(p.account.startswith(a.cards + a.cash + a.clearing) for p in sheet):
        return KIND_CARD_PAYMENT, moved(card), card, None, None

    account = primary()
    return KIND_TRANSFER, moved(account), account, None, None


def _logo_domain(
    t: data.Transaction,
    kind: str,
    account: str,
    category: str | None,
    logos: LogoResolver,
) -> str | None:
    """The domain whose logo the web viewer shows for this transaction."""
    paths = [p.account for p in t.postings]
    sheet = [p for p in paths if p.startswith(BALANCE_SHEET)]
    if kind == KIND_EXPENSE:
        fallback = [
            max(
                (p for p in t.postings if p.account.startswith("Expenses")),
                key=lambda p: p.units.number,
            ).account
        ]
    elif kind == KIND_INCOME:
        # The income leg names the source; the bank it landed in comes last.
        fallback = [p for p in paths if p.startswith("Income")] + [
            p for p in paths if not p.startswith("Income")
        ]
    else:
        # Money changing accounts: the other side, then the row's own account.
        fallback = [p for p in sheet if p != account] + [account]
    pure_rebate = (
        kind == KIND_INCOME
        and category == "Rebate"
        and all(_exp_cat(p) == "Rebate" for p in paths if p.startswith("Income"))
        and len(sheet) <= 1
    )
    return logos.domain(
        t.payee or t.narration or "",
        kind=kind,
        accounts=fallback,
        pure_rebate=pure_rebate,
    )


def _counterpart(
    t: data.Transaction, account: str, cfg: MobileConfig, names: _Names
) -> str | None:
    """Display name of the one own account on the other side of a row, for a
    structure-derived title; None through a clearing account or when the
    other side is not exactly one own account."""
    a = cfg.accounts
    own = a.cash + a.cards + a.investments + a.loans
    others = {
        p.account
        for p in t.postings
        if p.account.startswith(BALANCE_SHEET) and p.account != account
    }
    if any(o.startswith(a.clearing) for o in others) or len(others) != 1:
        return None
    other = others.pop()
    if not other.startswith(own):
        return None
    if other.startswith(a.investments):
        return names.investment(other)
    return names.display(other)


def _build_activity(
    led: _Ledger,
    cfg: MobileConfig,
    names: _Names,
    spend_by_month: list,
    investment_paths: dict[str, str],
    logos: LogoResolver | None = None,
    labels: tuple[PayeeLabel, ...] | None = None,
) -> dict:
    start = led.asof - dt.timedelta(days=cfg.activity_days)
    rows = []
    ordinal: dict[dt.date, int] = collections.defaultdict(int)
    for t in led.past:
        if t.date < start or t.flag != "*":
            continue
        ordinal[t.date] += 1
        kind, amount, account, category, sub = _classify(t, led, cfg)
        if kind == KIND_TRANSFER and abs(amount) < Decimal("0.005"):
            continue  # $0 verification entries and the like
        domain = _logo_domain(t, kind, account, category, logos) if logos else None
        ctx = RowContext(
            kind=kind,
            category=category,
            amount=float(amount),
            counterpart=(
                _counterpart(t, account, cfg, names) if labels is not None else None
            ),
        )
        if account.startswith(cfg.accounts.investments):
            # Rows point at the rolled-up investment account, not the
            # per-ticker ledger account, so they join accounts.groups.
            short = names.investment(account)
            account = investment_paths.get(short, account)
            shown = names.display(account, short)
        else:
            short = account.split(":")[-1]
            shown = names.display(account)
        row = _with_logo(
            {
                "id": f"{t.date.isoformat()}-{ordinal[t.date]:03d}",
                "date": t.date.isoformat(),
                "payee": t.payee or t.narration or "",
                "narration": (t.narration or "") if t.payee else "",
                "amount": _r2(amount),
                "kind": kind,
                "category": category,
                "subcategory": sub,
                "account": short,
                "accountName": shown,
                "accountPath": account,
            },
            domain,
        )
        rows.append(_shown(row, labels, ctx))
    rows.reverse()
    return {
        "from": start.isoformat(),
        "to": led.asof.isoformat(),
        "transactions": rows,
        "spendByMonth": spend_by_month,
    }


# ---- goals and plan -----------------------------------------------------------


def _goal_activity(
    goal: Goal, led: _Ledger, cfg: MobileConfig, labels: tuple[PayeeLabel, ...] | None
) -> tuple[Decimal, list[dict]]:
    """Keep the amount and its ledger trail together. No inferred Swift matches."""
    m = goal.measure
    if m.type == MEASURE_BALANCE:
        return led.balance(m.account), []
    if m.type == MEASURE_CONTRIBUTIONS:
        items = contributions(
            led.past, cfg.accounts, m.account, m.year or led.asof.year
        )
    elif m.type == MEASURE_CARD_SPEND:
        items = card_spend(led.past, goal)
    else:
        raise ValueError(f"unknown measure {m.type}")
    rows = []
    value = ZERO
    for tx, amount in items:
        value += amount
        label, note = _label(tx)
        if labels is not None:
            label = payee_display(label, note, None, labels).payee
        rows.append(
            {"date": tx.date.isoformat(), "label": label, "amount": _r2(amount)}
        )
    return value, rows[::-1]


def _goal_row(
    gid: str,
    name: str,
    value: Decimal,
    target: float,
    due: dt.date | None,
    note: str | None,
) -> dict:
    row: dict[str, Any] = {
        "id": gid,
        "name": name,
        "value": _r2(value),
        "target": target,
    }
    if due is not None:
        row["due"] = due.isoformat()
    if note:
        row["note"] = note
    row["progress"] = round(float(value) / target, 4) if target else 0.0
    row["remaining"] = _r2(max(Decimal(str(target)) - value, ZERO))
    return row


def _build_goals(
    led: _Ledger, cfg: MobileConfig, labels: tuple[PayeeLabel, ...] | None
) -> list[dict]:
    goals = []
    ef = cfg.emergency_fund
    if ef is not None:
        row = _goal_row(
            "ef", ef.name, led.balance(ef.account), ef.target, None, ef.note
        )
        row.update(measure=MEASURE_BALANCE, account=ef.account)
        goals.append(row)
    for g in cfg.goals:
        m = g.measure
        if m.type == MEASURE_CONTRIBUTIONS and m.year and m.year > led.asof.year:
            continue
        value, items = _goal_activity(g, led, cfg, labels)
        row = _goal_row(g.id, g.name, value, g.target, g.due, g.note)
        if items:
            row["entries"] = items
        row.update(measure=m.type, account=m.account)
        if m.type == MEASURE_CONTRIBUTIONS:
            row["year"] = m.year or led.asof.year
        if m.since:
            row["since"] = m.since.isoformat()
        goals.append(row)
    return goals


def _card_events(
    c: dict,
    asof: dt.date,
    limit: str,
    expected: dict | None,
    card_plans: dict[str, list[dict]] | None = None,
    names: _Names | None = None,
    default_funder: str | None = None,
) -> list[dict]:
    """The dated payments one card row implies, through ``limit``.

    With an open statement on record the event is that statement: its due
    date and what is left of its balance (never more than is owed now).
    Whatever has been charged since is not billed yet; it falls due with the
    next statement, a month after this one, unless the planner holds an
    expected statement for the card (then that record's due date and, when
    given, its estimated balance). Without an open statement the event is the
    current balance on the next due day.

    When the planner holds override plans for a statement (``card_plans``),
    the payment follows them: one event per plan not yet paid, on its date
    (never before ``asof``) and from its bank, so a card paid from two banks
    gets two events. As in the web planner, the plans replace the statement
    payment: what they leave uncovered is not paid. Plans already paid
    reduce what is still owed, and no plan pays more than that.
    """
    if c["value"] <= 1:
        return []
    asof_iso = asof.isoformat()

    def event(
        date: str | None,
        amount: float,
        basis: str,
        funder: str | None = None,
        **extra: Any,
    ) -> list[dict]:
        if not date or amount <= 1 or date > limit:
            return []
        # The row's own fundedBy may follow this statement's plans; an event
        # the plans do not cover is paid from the card's default account.
        funder = funder or default_funder
        if funder:
            short = funder.split(":")[-1]
            funded = names.display(funder) if names else short
        else:
            short, funded = c.get("fundedBy"), c.get("fundedByName")
        row = {
            "date": date,
            "label": c["displayName"],
            "note": f"Card payment from {funded}" if funded else "Card payment",
            "kind": "card",
            "_paycheck": False,
            "account": c["account"],
            "fundedBy": short or None,
            "fundedByName": funded or None,
            "fundingAccount": funder or None,
            "amount": -_r2(amount),
            "basis": basis,
        }
        return [{**row, **extra}]

    def payment(
        date: str | None,
        amount: float,
        basis: str,
        statement_id: str | None,
        net_paid: bool = True,
        **extra: Any,
    ) -> list[dict]:
        """``amount`` due on ``date``, split across the statement's plans.
        ``net_paid`` takes plans already paid off it (an open statement's
        remaining amount has had them taken off already)."""
        plans = _plans_for(card_plans or {}, c["account"], statement_id, date)
        left = Decimal(str(amount))
        if net_paid:
            left -= _paid_total(plans)
        if not plans:
            return event(date, float(left), basis, **extra)
        out: list[dict] = []
        for plan in plans:
            if plan["paid"] or left <= 1:
                continue
            part = min(_plan_amount(plan), left)
            when = max(str(plan["date"]), asof_iso)
            out += event(when, float(part), basis, plan["account"], **extra)
            left -= part
        return out

    plan = (expected or {}).get(c["account"])
    plan = plan if isinstance(plan, dict) else {}
    plan_id, plan_due = plan.get("id"), plan.get("dueDate")
    usable = (
        isinstance(plan_id, str)
        and isinstance(plan_due, str)
        and plan_id > (c.get("statementId") or "")
        and plan_due > asof.isoformat()
    )
    try:
        estimate = float(plan["estimatedBalance"]) if usable else None
    except (KeyError, TypeError, ValueError):
        estimate = None

    remaining = c.get("statementRemaining")
    if remaining is None:
        if usable:
            return payment(
                plan_due,
                estimate if estimate is not None else c["value"],
                "expected",
                plan_id,
                statementId=plan_id,
            )
        return payment(c["due"], c["value"], "balance", None)

    billed = min(remaining, c["value"])
    out = payment(
        c["due"],
        billed,
        "statement",
        c["statementId"],
        net_paid=False,
        statementId=c["statementId"],
    )
    rest = c["value"] - max(billed, 0.0)
    if usable:
        out += payment(
            plan_due,
            estimate if estimate is not None else rest,
            "expected",
            plan_id,
            statementId=plan_id,
        )
    elif c["due"]:
        due = dt.date.fromisoformat(c["due"])
        y, m = _add_months((due.year, due.month), 1)
        following = dt.date(y, m, min(due.day, calendar.monthrange(y, m)[1]))
        out += event(following.isoformat(), rest, "unbilled")
    return out


def _move_events(
    led: _Ledger,
    cfg: MobileConfig,
    names: _Names,
    plans: list[dict] | None,
    settled: set[str],
    limit: str,
) -> list[dict]:
    """Plan events for the planner's own moves: one-off plans and transfer
    legs (``_transfer_legs``). Card-payment plans are not here; they shape
    the card events.

    A move counts when its account is counted as cash, its amount is not zero
    and no bank row has paid it (``settled``). A move still unpaid after its
    date moves to the day after ``asOf``; one more than ``MOVE_STALE_DAYS``
    past its date is left out.

    A transfer with both legs still open between two cash accounts is one
    event: total cash does not change, so its ``amount`` is 0, ``moved`` is
    the sum transferred and ``_legs`` moves each bank's own balance. With one
    leg already paid, or one side not cash, the other leg stands alone."""
    out: list[dict] = []
    floor = led.asof + dt.timedelta(days=1)
    for plan in sorted(plans or [], key=lambda p: str(p.get("date"))):
        account, day = plan.get("account"), _valid_date(plan.get("date"))
        if day is None or plan.get("ccCardRef") or plan.get("id") in settled:
            continue
        if not isinstance(account, str) or not cfg.accounts.is_cash(account):
            continue
        signed = moves.eval_amount(plan.get("amount")).quantize(Decimal("0.01"))
        if signed == 0 or (led.asof - day).days > MOVE_STALE_DAYS:
            continue
        date = max(day, floor).isoformat()
        if date > limit:
            continue
        direction = "from" if signed < 0 else "to"
        other = plan.get("_other")
        if other:
            toward = "to" if signed < 0 else "from"
            here, there = names.display(account), names.display(other)
            if here == there:
                # Two accounts at one bank: say which is which.
                here = f"{here} {_account_type(account)}"
                there = f"{there} {_account_type(other)}"
            label = plan.get("description") or f"Transfer {toward} {there}"
            note = f"Transfer, {direction} {here}"
        else:
            label = _LINK.sub(
                "", plan.get("description") or ""
            ).strip() or names.display(account)
            note = f"Planned, {direction} {names.display(account)}"
        out.append(
            {
                "date": date,
                "label": label,
                "note": note,
                "amount": float(signed),
                "kind": "step",
                "account": account,
                "planId": plan.get("id"),
                "_paycheck": False,
                "_transfer": plan.get("_transfer"),
            }
        )
    return _pair_transfers(out, names)


def _pair_transfers(events: list[dict], names: _Names) -> list[dict]:
    """Fold a transfer's two open legs on one day into a single event."""
    by_transfer: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
    for e in events:
        if e["_transfer"]:
            by_transfer[(e["_transfer"], e["date"])].append(e)
    out: list[dict] = []
    for e in events:
        tid = e.pop("_transfer")
        pair = by_transfer.get((tid, e["date"]), []) if tid else []
        if len(pair) != 2:
            out.append(e)
            continue
        if e is not pair[0]:
            continue
        into, outof = sorted(pair, key=lambda x: -x["amount"])
        moved = into["amount"]
        here, there = names.display(outof["account"]), names.display(into["account"])
        if here == there:
            here = f"{here} {_account_type(outof['account'])}"
            there = f"{there} {_account_type(into['account'])}"
        custom = into["label"] if not into["label"].startswith("Transfer ") else None
        out.append(
            {
                "date": e["date"],
                "label": custom or f"Transfer to {there}",
                "note": f"From {here}",
                "amount": 0.0,
                "moved": moved,
                "kind": "step",
                "account": None,
                "planId": tid,
                "_paycheck": False,
                "_legs": [
                    {"account": into["account"], "amount": into["amount"]},
                    {"account": outof["account"], "amount": outof["amount"]},
                ],
            }
        )
    return out


def _project_funding(
    events: list[dict], led: _Ledger, names: _Names, cfg: MobileConfig
) -> None:
    """Project named banks separately, keeping split deposits and intraday timing.

    A payment that would overdraw its source without that day's inflows
    depends on those deposits clearing first. Never guess an unknown source.
    """
    balances = {a: n for a, n in led.now.items() if cfg.accounts.is_cash(a)}
    inflows: dict[str, Decimal] = collections.defaultdict(Decimal)
    day = None
    for event in events:
        if event["date"] != day:
            day = event["date"]
            inflows.clear()
        legs = event.pop("_legs", [])
        if event["kind"] in ("step", "card"):
            account = (
                event.get("fundingAccount")
                if event["kind"] == "card"
                else event.get("account")
            )
            if account and cfg.accounts.is_cash(account):
                legs = [{"account": account, "amount": event["amount"]}]
        if not legs:
            continue
        funding = []
        for leg in legs:
            account = leg["account"]
            change = Decimal(str(leg["amount"]))
            before = balances.get(account, ZERO)
            after = before + change
            balances[account] = after
            funding.append(
                {
                    **leg,
                    "name": names.display(account),
                    "before": _r2(before),
                    "after": _r2(after),
                    "sameDayInflow": _r2(inflows[account]),
                    "depositFirst": change < 0
                    and after >= 0
                    and after < inflows[account],
                }
            )
            if change > 0:
                inflows[account] += change
        event["funding"] = funding


def _unmatched_forecasts(
    upcoming: list[dict], card_events: list[dict], names: _Names
) -> list[dict]:
    """Keep one cash debit when a forecast names the same planned card payment.

    Match one-to-one on card, day, amount and any known bank. The statement
    event retains its billing details. The ledger can supply a missing bank.
    Leave ambiguous multi-leg transfers and other dates alone.
    """
    matched: set[int] = set()
    remaining = []
    for row in upcoming:
        if not (card := row.get("cardAccount")):
            remaining.append(row)
            continue
        (leg,) = row["cashLegs"]
        bank = leg["account"]
        for i, event in enumerate(card_events):
            if (
                i not in matched
                and event["account"] == card
                and event["date"] == row["date"]
                and event["amount"] == leg["amount"]
                and event.get("fundingAccount") in (None, bank)
            ):
                matched.add(i)
                if not event.get("fundingAccount"):
                    event["fundingAccount"] = bank
                    event["fundedBy"] = bank.split(":")[-1]
                    event["fundedByName"] = names.display(bank)
                    event["note"] = f"Card payment from {event['fundedByName']}"
                break
        else:
            remaining.append(row)
    return remaining


def _build_events(
    cfg: MobileConfig,
    names: _Names,
    upcoming: list[dict],
    cards: list[dict],
    key_dates: list[dict],
    horizon: dt.date,
    start_cash: float,
    asof: dt.date,
    contributions: list[dict] | None = None,
    expected: dict | None = None,
    card_plans: dict[str, list[dict]] | None = None,
    cc_cards: dict | None = None,
    steps: list[dict] | None = None,
) -> tuple[list[dict], dict | None]:
    """Dated cash events through the horizon, with the running cash balance.
    ``steps`` are ready-made events for the planner's own moves (``_move_events``)."""
    out: list[dict] = []
    merged: dict[tuple[int, str], dict] = {}
    limit = horizon.isoformat()
    card_events = []
    for c in cards:
        default = (cc_cards or {}).get(c["account"], {}).get("fundingAccount")
        card_events += _card_events(
            c, asof, limit, expected, card_plans, names, default
        )
    for u in _unmatched_forecasts(upcoming, card_events, names):
        rule_i, rule = next(
            (
                (i, r)
                for i, r in enumerate(cfg.event_rules)
                if r.matches(u.get("rawLabel", u["label"]), u["note"])
            ),
            (None, None),
        )
        # A future card purchase doesn't leave cash until a payment is due.
        # A transfer can move money between two banks without changing cash.
        legs = u.get("cashLegs", [])
        cash_delta = _r2(sum((Decimal(str(leg["amount"])) for leg in legs), ZERO))
        default_kind = (
            "info" if cash_delta == 0 else "pay" if cash_delta > 0 else "bill"
        )
        if rule is not None and rule.merge:
            e = merged.setdefault(
                (rule_i, u["date"]),
                {
                    "date": u["date"],
                    "label": rule.label or u["label"],
                    "note": rule.note or "",
                    "amount": 0.0,
                    "kind": rule.kind,
                    "_paycheck": rule.paycheck,
                },
            )
            e["amount"] += cash_delta
            e.setdefault("_legs", []).extend(legs)
            continue
        e = {
            "date": u["date"],
            "label": (rule.label if rule and rule.label else u["note"] or u["label"]),
            "note": (
                rule.note
                if rule and rule.note is not None
                else names.display(u["accountPath"])
            ),
            "amount": cash_delta,
            "kind": (rule.kind if rule and rule.kind else default_kind),
            "_paycheck": bool(rule and rule.paycheck),
            "_legs": legs,
        }
        outside = u.get("nonCashAmount")
        if outside is not None and abs(u["amount"]) < 0.005:
            # Lands in (or leaves) an account that is not counted as cash:
            # shown, but it moves no projected cash.
            e["kind"] = "info"
            e["nonCashAmount"] = outside
            e["account"] = u["accountPath"]
            if not (rule and rule.note is not None):
                e["note"] = f"{e['note']}, not counted as cash".lstrip(", ")
        out.append(e)
    for e in merged.values():
        e["amount"] = _r2(e["amount"])
        e["kind"] = e["kind"] or ("pay" if e["amount"] > 0 else "bill")
        out.append(e)
    out += card_events
    for k in key_dates:
        if k["date"] <= limit:
            out.append({**k, "amount": 0.0, "kind": "info", "_paycheck": False})

    out += steps or []

    order = {"pay": 0, "info": 1, "bill": 2, "step": 2, "card": 3}
    out.sort(key=lambda e: (e["date"], order[e["kind"]]))

    # What each paycheck also pays into retirement and benefit accounts: a
    # contribution belongs to the latest paycheck on or before its own date
    # (a benefit deducted on payday can land days later).
    paydays = sorted({e["date"] for e in out if e["_paycheck"]})
    by_payday: dict[str, list[dict]] = {d: [] for d in paydays}
    for c in contributions or []:
        earlier = [d for d in paydays if d <= c["date"]]
        if earlier:
            by_payday[earlier[-1]].append(c)
    seen: set[str] = set()
    for e in out:
        if not e["_paycheck"] or e["date"] in seen:
            continue
        seen.add(e["date"])
        rows = by_payday[e["date"]]
        extra = _r2(sum(Decimal(str(c["amount"])) for c in rows))
        e["paycheck"] = {
            "net": e["amount"],
            "contributions": rows,
            "contributionsTotal": extra,
            "total": _r2(Decimal(str(e["amount"])) + Decimal(str(extra))),
        }

    balance = Decimal(str(start_cash))
    events = []
    next_pay = None
    for i, e in enumerate(out):
        balance += Decimal(str(e["amount"]))
        paycheck = e.pop("_paycheck")
        row = {"id": f"{e['date']}-{i:03d}", **e, "balance": _r2(balance)}
        events.append(row)
        if paycheck and next_pay is None:
            next_pay = row
    return events, next_pay


# ---- entry point ---------------------------------------------------------------


def build_snapshot(
    entries: list,
    cfg: MobileConfig,
    asof: dt.date,
    *,
    cc_cards: dict | None = None,
    statements: dict | None = None,
    meta: dict | None = None,
    expected: dict | None = None,
    card_plans: list[dict] | None = None,
    logos: LogoResolver | None = None,
    logo_token: str | None = None,
    clean_payees: bool = True,
    leave: LeaveFiles | None = None,
    plans: list[dict] | None = None,
    transfers: list[dict] | None = None,
) -> dict:
    """Build the snapshot dict.

    ``plans`` is the planner's live plans that are not card payments and
    ``transfers`` its live transfers (``journal/plan/plans.jsonl`` and
    ``transfers.jsonl``): each becomes a ``step`` plan event until a bank row
    pays it. The agent's ``context.json`` plan steps are tasks and never move
    projected cash.

    ``cc_cards`` is the planner's per-card settings (``journal/plan/cc-cards.json``:
    ``paymentDueDay``, ``statementBalance``, ``fundingAccount`` keyed by account).
    ``statements`` is the closed card statements on record, keyed by account
    (``billing.read_all``): a card that has any gets its due date and
    statement amount from the newest one, never from ``statementBalance``.
    ``meta`` is merged into the snapshot's ``meta`` block (generation time,
    ledger commit).
    ``expected`` is the planner's not-yet-closed statements
    (``journal/plan/cc-expected.json``, keyed by account): a card's charges
    since its last statement fall due on that record's date.
    ``card_plans`` is the planner's live card-payment plans
    (``journal/plan/plans.jsonl`` saves tagged ``ccCardRef``): a statement
    with plans is paid on their dates from their banks.
    ``logos`` resolves a transaction to a merchant logo domain; without it no
    row carries ``logoDomain``. ``logo_token`` is the logo service's
    publishable token: with it the snapshot's ``logos.urlTemplate`` is set.
    ``clean_payees`` shows raw bank payees by their display names (see
    ``payees.py``); off, every row shows the ledger's text unchanged.
    ``leave`` is the ledger's leave files (``leave.read_leave``): with them and
    a ``leave`` section in the config the snapshot gets a ``leave`` object,
    otherwise the key is left out.
    """
    led = _Ledger(entries, asof)
    names = _Names(cfg)
    labels = cfg.payees if clean_payees else None
    a = cfg.accounts
    own_moves = [p for p in plans or [] if not p.get("ccCardRef")] + _transfer_legs(
        transfers
    )
    settled = _settled_moves(led, [*(card_plans or []), *own_moves])
    plans_by_card = _index_card_plans(card_plans, settled)
    groups = _build_accounts(led, cfg, names, cc_cards or {}, statements, plans_by_card)
    horizon = cfg.horizon(asof)

    series = [
        {
            "date": d.isoformat(),
            "netWorth": round(led.total(d)),
            "invest": round(led.total(d, a.investments)),
            "cash": round(led.total_where(d, a.is_cash)),
        }
        for d in led.series_dates
    ]

    cash_rows = groups["cash"]["accounts"]
    cash = [
        {"name": r["name"], "value": r["value"]}
        for r in cash_rows
        if r["type"] == "checking"
    ] + [
        {"name": r["name"] + " savings", "value": r["value"]}
        for r in cash_rows
        if r["type"] == "savings"
    ]
    cards = []
    for r in groups["cards"]["accounts"]:
        c = {"name": r["name"], "value": r["value"]}
        if r["due"]:
            c.update(due=r["due"], statement=r["statement"], fundedBy=r["fundedBy"])
        c["displayName"] = r["displayName"]
        cards.append(c)
    invest = sorted(
        (
            {"name": r["name"], "value": r["value"]}
            for r in groups["investments"]["accounts"]
        ),
        key=lambda g: -g["value"],
    )

    spend, income, savings_rate, spend_by_month = _build_spend(led, cfg)
    recent = _build_recent(led, cfg, logos, labels)
    upcoming = _build_upcoming(led, cfg, horizon, labels)
    goals = _build_goals(led, cfg, labels)
    annual = [g for g in goals if g.get("year") == asof.year]
    key_dates = [
        {"date": k.date.isoformat(), "label": k.label, "note": k.note}
        for k in cfg.key_dates
        if k.date >= asof
    ]
    # The next option vest is computed, never typed into the config: it joins
    # the reminders (and, inside the horizon, the plan's info events).
    equity_section = build_equity(cfg.equity, asof)
    vest = vest_key_date(equity_section)
    if vest and not any(
        (k["date"], k["label"]) == (vest["date"], vest["label"]) for k in key_dates
    ):
        key_dates.append(vest)
        key_dates.sort(key=lambda k: k["date"])

    cash_total = _r2(sum(g["value"] for g in cash))
    card_total = _r2(sum(g["value"] for g in cards))
    reserve = (
        float(led.balance(cfg.emergency_fund.account)) if cfg.emergency_fund else 0.0
    )
    loan = None
    if cfg.loans:
        first = cfg.loans[0]
        loan = {
            "name": first.name,
            "balance": _r2(-led.balance(first.account)),
            "original": first.original,
            "payment": first.payment,
            "payoff": first.payoff.isoformat() if first.payoff else None,
        }

    events, next_pay = _build_events(
        cfg,
        names,
        upcoming,
        groups["cards"]["accounts"],
        key_dates,
        horizon,
        cash_total,
        asof,
        _salary_contributions(led, cfg, names, horizon),
        expected,
        plans_by_card,
        cc_cards,
        _move_events(led, cfg, names, own_moves, settled, horizon.isoformat()),
    )
    _project_funding(events, led, names, cfg)
    low = min(events, key=lambda e: e["balance"], default=None)
    if low is None or low["balance"] >= cash_total:
        low_out = {"date": asof.isoformat(), "balance": cash_total}
    else:
        low_out = {"date": low["date"], "balance": low["balance"]}

    net_now = led.total(asof)
    listed = sum(
        group["total"] if group["kind"] == "asset" else -group["total"]
        for group in groups.values()
    )
    statements_planned = -sum(
        e["amount"] for e in events if e.get("basis") == "statement"
    )
    invest_now = led.total(asof, a.investments)
    d30 = asof - dt.timedelta(days=30)
    out = {
        "meta": {
            "schemaVersion": SCHEMA_VERSION,
            "asOf": asof.isoformat(),
            "generatedAt": None,
            "ledgerCommit": None,
            "ledgerDirty": None,
            **(meta or {}),
        },
        "asOf": asof.isoformat(),
        "netWorth": {
            "value": round(net_now, 2),
            "d1": round(net_now - led.total(asof - dt.timedelta(days=1))),
            "d30": round(net_now - led.total(d30)),
            "ytd": round(net_now - led.total(led.year_start)),
            "series": series,
        },
        "cash": {"total": cash_total, "accounts": cash},
        "cards": {"total": card_total, "accounts": cards},
        "float": {
            "afterCards": _r2(cash_total - card_total),
            "reserve": _r2(reserve),
            "spendable": _r2(cash_total - reserve - card_total),
        },
        "invest": {
            "total": _r2(invest_now),
            "d30": round(invest_now - led.total(d30, a.investments)),
            "accounts": invest,
        },
        "loan": loan,
        "receivable": [
            {"name": r["name"], "value": r["value"]}
            for r in groups["receivables"]["accounts"]
        ],
        "payable": [
            {"name": r["name"], "value": r["value"]}
            for r in groups["payables"]["accounts"]
        ],
        "spend": spend,
        "income": income,
        "savingsRate3m": savings_rate,
        "recent": recent,
        "upcoming": upcoming,
        "goals": goals,
        "keyDates": key_dates,
        "accounts": {
            "groups": [groups[gid] for gid, *_ in GROUPS],
            "unlistedBalance": _r2(round(net_now, 2) - listed),
        },
        "activity": _build_activity(
            led,
            cfg,
            names,
            spend_by_month,
            {r["name"]: r["account"] for r in groups["investments"]["accounts"]},
            logos,
            labels,
        ),
        "plan": {
            "horizon": horizon.isoformat(),
            "statementPayments": _r2(statements_planned),
            "contributions": {
                "year": asof.year,
                "value": _r2(sum(g["value"] for g in annual)),
                "target": _r2(sum(g["target"] for g in annual)),
            }
            if annual
            else None,
            "startCash": cash_total,
            "events": events,
            "low": low_out,
            "nextPay": next_pay,
            "goals": goals,
            "keyDates": key_dates,
        },
        "equity": equity_section,
        "logos": (
            {"provider": "logo.dev", "urlTemplate": url_template(logo_token)}
            if logos is not None and logo_token
            else None
        ),
    }
    leave_section = build_leave(cfg.leave, leave, asof)
    if leave_section is not None:
        out["leave"] = leave_section
    return out
