"""Progress from posted ledger entries, grouped by contribution year or offer."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal, InvalidOperation

from beancount.core import data

from beancount_tooling.mobile.config import Accounts, Goal

ZERO = Decimal(0)


def _number(tx: data.Transaction, posting: data.Posting, key: str) -> Decimal | None:
    """Posting metadata wins, as in the portfolio and runway views."""
    for meta in (posting.meta, tx.meta):
        value = (meta or {}).get(key)
        if value is None or isinstance(value, bool):
            continue
        if getattr(value, "currency", "USD") != "USD":
            continue
        try:
            number = Decimal(str(getattr(value, "number", value)))
        except InvalidOperation:
            continue
        if number.is_finite():
            return number
    return None


def contributions(
    transactions: list[data.Transaction], accounts: Accounts, account: str, year: int
) -> Iterator[tuple[data.Transaction, Decimal]]:
    """Actual deposits only. Matches, transfers and conversions are not deposits.

    An explicitly tagged contribution can come from a brokerage account. For
    untagged deposits, count salary or cash funding, capped at the USD received.
    """
    for tx in transactions:
        if tx.flag != "*":
            continue
        deposits = [
            p
            for p in tx.postings
            if (p.account == account or p.account.startswith(account + ":"))
            and p.units.currency == "USD"
            and p.units.number > 0
        ]
        if not deposits:
            continue
        main = max(deposits, key=lambda p: p.units.number)
        if (_number(tx, main, "tax-year") or tx.date.year) != year:
            continue
        explicit = _number(tx, main, "contribution")
        if explicit is not None:
            if explicit:
                yield tx, abs(explicit)
            continue
        funded = sum(
            (
                -p.units.number
                for p in tx.postings
                if p.account.startswith(
                    accounts.salary + accounts.cash + accounts.clearing
                )
                and p.units.currency == "USD"
                and p.units.number < 0
            ),
            ZERO,
        )
        if funded:
            yield tx, min(funded, sum(p.units.number for p in deposits))


def card_spend(
    transactions: list[data.Transaction], goal: Goal
) -> Iterator[tuple[data.Transaction, Decimal]]:
    """Posted charges less returns and purchase credits, within the offer window."""
    measure = goal.measure
    for tx in transactions:
        if tx.flag != "*" or (measure.since and tx.date < measure.since):
            continue
        if goal.due and tx.date > goal.due:
            continue
        payee = (tx.payee or tx.narration or "").lower()
        if any(term in payee for term in measure.exclude_payee_contains):
            continue
        if any(p.account.startswith(measure.exclude_accounts) for p in tx.postings):
            continue
        charge = -sum(
            (
                p.units.number
                for p in tx.postings
                if p.account == measure.account and p.units.currency == "USD"
            ),
            ZERO,
        )
        # A payment from checking or a clearing account is not a return.
        if charge < 0 and not any(
            p.account.startswith(("Expenses:", "Income:Rebate:")) and p.units.number < 0
            for p in tx.postings
        ):
            continue
        if charge:
            yield tx, charge
