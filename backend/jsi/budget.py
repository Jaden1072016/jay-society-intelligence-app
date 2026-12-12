"""Credit guard: atomic reservations against owner-configured caps.

Ledger semantics per reservation_id:
  reserve +n  (before the call)        -> counts as outstanding
  release +n  (after the call settles) -> cancels the outstanding amount
  commit  +k  (actual credits used)    -> counts as spent
usage = sum(commit) + sum(reserve) - sum(release)
A transport failure on a paid call is *ambiguous*: we commit the reserved amount until the
next free balance reconciliation proves otherwise. Paid calls are never auto-retried.
"""
from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import Budget, CreditLedger


class BudgetRefused(Exception):
    pass


def _month_start(now: dt.datetime) -> dt.datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _day_start(now: dt.datetime) -> dt.datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def ensure_budget(db: Session, provider: str) -> Budget:
    b = db.get(Budget, provider)
    if b is None:
        s = get_settings()
        # several requests can arrive at once on a fresh database: insert-if-absent instead of a racing INSERT
        from sqlalchemy.dialects.postgresql import insert
        db.execute(insert(Budget).values(provider=provider, monthly_cap=s.vidiq_monthly_credit_cap,
                                         daily_cap=s.vidiq_daily_credit_cap, per_call_max=s.vidiq_per_call_max,
                                         enabled=True).on_conflict_do_nothing(index_elements=["provider"]))
        b = db.get(Budget, provider)
    return b


def usage_since(db: Session, provider: str, since: dt.datetime) -> int:
    signed = case(
        (CreditLedger.kind == "release", -CreditLedger.amount),
        else_=CreditLedger.amount,
    )
    v = db.execute(
        select(func.coalesce(func.sum(signed), 0)).where(CreditLedger.provider == provider, CreditLedger.at >= since)
    ).scalar_one()
    return int(v)


def reserve(db: Session, provider: str, amount: int, note: str = "") -> uuid.UUID:
    """Must run in its own short transaction; locks the budget row to serialize reservations."""
    if amount <= 0:
        raise ValueError("amount must be positive")
    ensure_budget(db, provider)
    b = db.execute(select(Budget).where(Budget.provider == provider).with_for_update()).scalar_one()
    now = dt.datetime.now(dt.timezone.utc)
    if not b.enabled:
        raise BudgetRefused(f"{provider} paid calls are disabled in settings")
    if amount > b.per_call_max:
        raise BudgetRefused(f"call costs {amount} credits; per-call limit is {b.per_call_max}")
    month = usage_since(db, provider, _month_start(now))
    if month + amount > b.monthly_cap:
        raise BudgetRefused(f"monthly cap {b.monthly_cap} would be exceeded ({month} used)")
    day = usage_since(db, provider, _day_start(now))
    if day + amount > b.daily_cap:
        raise BudgetRefused(f"daily cap {b.daily_cap} would be exceeded ({day} used today)")
    if b.provider_balance is not None and amount > b.provider_balance:
        raise BudgetRefused(f"provider balance {b.provider_balance} is below the call cost {amount}")
    rid = uuid.uuid4()
    db.add(CreditLedger(provider=provider, kind="reserve", amount=amount, reservation_id=rid, note=note[:200]))
    db.flush()
    return rid


def settle(db: Session, provider: str, rid: uuid.UUID, reserved: int, actual: int, call_id: int | None) -> None:
    db.add(CreditLedger(provider=provider, kind="release", amount=reserved, reservation_id=rid, call_id=call_id))
    if actual > 0:
        db.add(CreditLedger(provider=provider, kind="commit", amount=actual, reservation_id=rid, call_id=call_id))
    b = db.get(Budget, provider)
    if b is not None and b.provider_balance is not None and actual > 0:
        b.provider_balance = max(0, b.provider_balance - actual)
    db.flush()


def record_balance(db: Session, provider: str, balance: dict) -> None:
    b = ensure_budget(db, provider)
    total = balance.get("totalCredits")
    b.provider_balance = int(total) if isinstance(total, (int, float)) else None
    b.provider_balance_at = dt.datetime.now(dt.timezone.utc)
    reset = balance.get("renewableResetsAt")
    if isinstance(reset, str):
        try:
            b.provider_reset_at = dt.datetime.fromisoformat(reset.replace("Z", "+00:00"))
        except ValueError:
            pass
    b.provider_details = {k: balance.get(k) for k in ("type", "totalCredits", "renewableCredits",
                                                       "maxRenewableCredits", "addOnCredits", "maxAddOnCredits")}
    db.flush()


def summary(db: Session, provider: str) -> dict:
    b = ensure_budget(db, provider)
    now = dt.datetime.now(dt.timezone.utc)
    return {
        "provider": provider,
        "enabled": b.enabled,
        "monthly_cap": b.monthly_cap,
        "daily_cap": b.daily_cap,
        "per_call_max": b.per_call_max,
        "used_this_month": usage_since(db, provider, _month_start(now)),
        "used_today": usage_since(db, provider, _day_start(now)),
        "provider_balance": b.provider_balance,
        "provider_balance_at": b.provider_balance_at,
        "provider_reset_at": b.provider_reset_at,
        "provider_details": b.provider_details,
    }
