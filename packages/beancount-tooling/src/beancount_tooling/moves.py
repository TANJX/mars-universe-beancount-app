"""Planned cash moves: the matching shared by the planner grid and the snapshot.

A planned move (a plan or one leg of a transfer in ``journal/plan/``) is paid
once a bank row moves its money: same account, within ``GRACE_DAYS`` of the
planned date, amount within ``TOLERANCE``. The web planner
(``ledger_data_api.merge``) and the Home/mobile snapshot
(``beancount_tooling.mobile.snapshot``) both decide that here, so the two
screens cannot disagree about which planned moves are still to come.
"""

from __future__ import annotations

import datetime
import re
from decimal import Decimal, InvalidOperation
from typing import Optional

GRACE_DAYS = 3
TOLERANCE = Decimal("0.50")

_SAFE_FORMULA = re.compile(r"^[\d+\-*/.\s()]+$")


def eval_amount(raw: Optional[str]) -> Decimal:
    """Evaluate a plan amount string. Supports formulas with `=` prefix.

    Returns 0 for empty / unparseable values (matching client `parseAmount`).
    """
    if raw is None or raw == "":
        return Decimal("0")
    if isinstance(raw, str) and raw.startswith("="):
        expr = raw[1:].strip()
        if not _SAFE_FORMULA.match(expr):
            return Decimal("0")
        try:
            result = eval(expr, {"__builtins__": {}}, {})  # noqa: S307
            return Decimal(str(result))
        except Exception:
            return Decimal("0")
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def is_bank_real(entry) -> bool:
    """Posted (`*`) or a bank-side pending row.

    A pending row is `!` with `pending:` on the transaction (fetch snapshot)
    or `rh-id:` on a posting (Robinhood connector).
    """
    if entry.flag == "*":
        return True
    return entry.flag == "!" and (
        bool((entry.meta or {}).get("pending"))
        or any((p.meta or {}).get("rh-id") for p in entry.postings)
    )


def annotate_past_state(
    plans_for_account: list,
    cleared_amounts_by_date_account: dict[tuple[str, str], list[Decimal]],
    today: datetime.date,
    day_tolerance: int = GRACE_DAYS,
    amount_tolerance: Decimal = TOLERANCE,
) -> tuple[dict[str, str], dict[str, tuple[tuple[str, str], Decimal]]]:
    """Match plans to cleared txns; return (status_map, claim_map).

    A plan is anything with ``id``, ``date`` (ISO), ``account`` and ``amount``
    (a signed amount string, see ``eval_amount``).

    `status_map[plan_id]` ∈ {"realized", "unrealized"} for plans dated <= today.
    `claim_map[plan_id] = ((date_iso, account), cleared_amount)` for plans
    that matched a cleared txn (status realized). Lets the row-build step
    look up which cleared bean entry each plan claimed — used to tag
    CC-payment cleared txns with their plan's card/cycle.

    Greedy match: each past plan claims the closest cleared amount that is
    also within `amount_tolerance`. Cleared entries can only be claimed
    once per account per day window. A plan with no in-tolerance amount
    nearby stays `unrealized` — it does NOT claim a wildly-off cleared
    txn (avoids e.g. a $354 Bilt plan claiming a $2909 paycheck just
    because nothing else is within the window).

    Today's plans are included so the row-build step can hide ones
    already realized by a same-day cleared bean txn. So are plans up to
    `day_tolerance` days in the future: a payment that posts (or shows as
    bank-pending) a day before its planned date realizes the plan early.
    Such a future plan is only ever marked `realized`; with no match it
    gets no status, since it isn't due yet.
    """
    status: dict[str, str] = {}
    claim: dict[str, tuple[tuple[str, str], Decimal]] = {}
    # Make a mutable copy so we can pop matched cleared amounts
    available = {k: list(v) for k, v in cleared_amounts_by_date_account.items()}
    today_iso = today.isoformat()
    horizon_iso = (today + datetime.timedelta(days=day_tolerance)).isoformat()
    past_plans = sorted(
        [p for p in plans_for_account if p.date <= horizon_iso], key=lambda p: p.date
    )

    for p in past_plans:
        plan_amount = eval_amount(p.amount)

        best_key = None
        best_diff = None
        plan_date = datetime.date.fromisoformat(p.date)
        for delta in range(-day_tolerance, day_tolerance + 1):
            d = (plan_date + datetime.timedelta(days=delta)).isoformat()
            key = (d, p.account)
            for amt in available.get(key, []):
                diff = abs(amt - plan_amount)
                if diff > amount_tolerance:
                    continue
                if best_diff is None or diff < best_diff:
                    best_diff = diff
                    best_key = (key, amt)

        if best_key is None:
            if p.date <= today_iso:
                status[p.id] = "unrealized"
            continue

        (matched_key, matched_amt) = best_key
        available[matched_key].remove(matched_amt)
        claim[p.id] = (matched_key, matched_amt)
        status[p.id] = "realized"

    return status, claim
