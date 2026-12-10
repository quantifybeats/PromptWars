"""Autonomy guardrail: which orders may dispatch without a human.

Auto-dispatch only when ALL hold:
  * a safe route exists,
  * a vehicle is assigned,
  * the order is at most ``auto_approve_max_units`` units,
  * the route keeps more than ``hazard_buffer_km`` from every active hazard.
Anything else -> ``PENDING_HUMAN_APPROVAL`` with the first failing reason.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.models import OrderStatus, RouteDecision, RouteStatus


@dataclass(frozen=True, slots=True)
class GuardrailPolicy:
    auto_approve_max_units: int
    hazard_buffer_km: float


def decide(
    *,
    units: int,
    vehicle_id: str | None,
    route: RouteDecision | None,
    policy: GuardrailPolicy,
) -> tuple[OrderStatus, str]:
    if vehicle_id is None:
        return (
            OrderStatus.PENDING_HUMAN_APPROVAL,
            "no vehicle with capacity can meet the deadline",
        )
    if route is None or route.status is RouteStatus.NO_SAFE_ROUTE or route.route is None:
        why = route.reason if route is not None else "no route planned"
        return OrderStatus.PENDING_HUMAN_APPROVAL, f"NO_SAFE_ROUTE: {why}"[:300]
    if units > policy.auto_approve_max_units:
        return (
            OrderStatus.PENDING_HUMAN_APPROVAL,
            f"{units} units exceeds auto-approve limit of {policy.auto_approve_max_units}",
        )
    clearance = route.route.hazard_clearance_km
    if clearance is not None and clearance <= policy.hazard_buffer_km:
        return (
            OrderStatus.PENDING_HUMAN_APPROVAL,
            f"route passes {clearance:.2f} km from a hazard (buffer {policy.hazard_buffer_km} km)",
        )
    return (
        OrderStatus.DISPATCHED,
        "auto-approved: within unit limit and hazard-free route",
    )
