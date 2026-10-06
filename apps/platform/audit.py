"""
Audit vocabulary, the @audited decorator, and the human sentence for each row.

  @transaction.atomic
  @audited("po_stage_advanced", "purchase_order", ref=lambda r, a: r.code, ...)
  def advance_po_stage(...)

@audited sits INSIDE the transaction, so the audit row and the action commit
(or roll back) together. The actor is the function's `actor` argument (None =
System). Metadata builders are best-effort; the insert itself is not.
"""
import functools
import inspect
import logging
from decimal import Decimal, InvalidOperation

logger = logging.getLogger("ekatostore.audit")

# ------------------------------------------------------------------ target types
TARGET_TYPES = ["campaign", "order", "refund", "purchase_order", "shipment", "customer",
                "product", "supplier", "reconciliation", "role", "staff_user", "settings",
                "export_job", "invite", "import_job", "duty_class", "transfer",
                "refund_batch", "ledger", "review"]
_ALIASES = {"po": "purchase_order", "staff": "staff_user", "export": "export_job",
            "import": "import_job", "reconciliation_line": "reconciliation"}
MONEY_TARGETS = {"refund", "purchase_order", "reconciliation", "transfer", "refund_batch",
                 "ledger", "settlement"}


def canonical_target_type(value):
    v = (value or "").strip().lower()
    if "." in v:                       # "fulfillment.purchaseorder" style
        v = v.split(".", 1)[1]
    return _ALIASES.get(v, v)


# ------------------------------------------------------------------ decorator
def audited(action, target_type, *, ref=None, target_id=None, meta=None, pre=None,
            actor_arg="actor", when=None):
    """ref / target_id / meta: f(result, args) -> value. pre: f(args) -> dict captured
    before the call (for before/after values). when: f(result, args) -> bool."""
    def deco(fn):
        sig = inspect.signature(fn)

        @functools.wraps(fn)
        def wrapper(*a, **kw):
            bound = sig.bind_partial(*a, **kw)
            args = {k: p.default for k, p in sig.parameters.items()
                    if p.default is not inspect.Parameter.empty}
            args.update(bound.arguments)
            before = _safe(pre, args) if pre else {}
            result = fn(*a, **kw)
            if when is None or _safe(when, result, args):
                from .services import record_audit
                record_audit(action, actor=args.get(actor_arg),
                             target_type=target_type,
                             target_id=_safe(target_id, result, args) if target_id else None,
                             target_ref=_safe(ref, result, args) if ref else "",
                             metadata={**(before or {}),
                                       **((_safe(meta, result, args) or {}) if meta else {})})
            return result
        return wrapper
    return deco


def _safe(fn, *args):
    try:
        return fn(*args)
    except Exception:  # noqa: BLE001 - a metadata bug must not block a money action
        logger.exception("audit metadata builder failed")
        return None


# ------------------------------------------------------------------ sentences
def _money(v):
    try:
        return f"₵{Decimal(str(v)):,.2f}".replace(".00", "")
    except (InvalidOperation, TypeError, ValueError):
        return str(v)


def _g(m, *keys, default=""):
    for k in keys:
        if m.get(k) not in (None, ""):
            return m[k]
    return default


# action -> (tone, f(metadata, ref) -> sentence)
ACTIONS = {
    # campaigns
    "campaign_published": ("good", lambda m, r: f"Published campaign #{r}"),
    "campaign_deadline_extended": ("neutral", lambda m, r: f"Extended #{r} deadline {_g(m, 'from')} → {_g(m, 'to')}"),
    "campaign_cancelled": ("bad", lambda m, r: f"Cancelled campaign #{r}"),
    "campaign_nudge": ("neutral", lambda m, r: f"Nudged #{r} buyers"),
    "campaign_broadcast": ("neutral", lambda m, r: f"Broadcast launch of #{r}"),
    "campaign_closing": ("neutral", lambda m, r: f"#{r} entered its last 24 hours"),
    "campaign_target_met": ("good", lambda m, r: f"#{r} reached MOQ ({_g(m, 'committed')}/{_g(m, 'moq')})"),
    "campaign_deadline_missed": ("bad", lambda m, r: f"#{r} closed below MOQ ({_g(m, 'committed')}/{_g(m, 'moq')}) - awaiting Finance"),
    "campaign_failed_refunded": ("bad", lambda m, r: f"Failed #{r} and queued {_g(m, 'refunds', default=0)} refunds"),
    # purchase orders
    "release_and_issue_po": ("good", lambda m, r: f"Released {_money(_g(m, 'released_ghs', default=0))} and issued {_g(m, 'po_code', default='PO')}"),
    "manual_po": ("neutral", lambda m, r: f"Created manual {r}"),
    "review_hidden": ("warn", lambda m, r: f"Hid a review ({r})"),
    "review_published": ("good", lambda m, r: f"Published a review ({r})"),
    "supplier_removed": ("warn", lambda m, r: f"Removed supplier {r}"),
    "supplier_restored": ("good", lambda m, r: f"Restored supplier {r}"),
    "supplier_payment": ("good", lambda m, r: f"Paid supplier {_money(_g(m, 'amount'))} ({_g(m, 'kind')}) on {r}"),
    "po_stage_advanced": ("neutral", lambda m, r: f"Moved {r} {_g(m, 'from')} → {_g(m, 'to')}"),
    "po_sent": ("neutral", lambda m, r: f"Sent {r} to {_g(m, 'to')}"),
    # shipments
    "shipment_created": ("neutral", lambda m, r: f"Created shipment {r}"),
    "shipment_stage_advanced": ("neutral", lambda m, r: f"Moved {r} {_g(m, 'from')} → {_g(m, 'to')}"),
    "shipment_exception": ("bad", lambda m, r: f"Flagged {r}: {_g(m, 'note', default='exception')}"),
    "shipment_exception_cleared": ("good", lambda m, r: f"Cleared exception on {r}"),
    "shipment_cost_recorded": ("neutral", lambda m, r: f"Recorded {_g(m, 'kind')} bill {_money(_g(m, 'amount'))} on {r}"),
    "last_mile_booked": ("neutral", lambda m, r: f"Booked {_g(m, 'courier')} for {r}"),
    "shipment_line_received": ("neutral", lambda m, r: f"Received {_g(m, 'units_received')}/{_g(m, 'units')} units on {r}"),
    # refunds & money
    "refund_process": ("neutral", lambda m, r: f"Sent refund {r}"),
    "refund_batch_run": ("neutral", lambda m, r: f"Ran refund batch: {_g(m, 'count', default=0)} refunds, {_money(_g(m, 'total', default=0))}"),
    "refund_resolve": ("neutral", lambda m, r: f"Resolved refund {r} ({_g(m, 'resolution')})"),
    "refund_number_approved": ("good", lambda m, r: f"Approved new payout number for {r}"),
    "refund_number_rejected": ("bad", lambda m, r: f"Rejected new payout number for {r}"),
    "refund_completed": ("good", lambda m, r: f"Refund {r} paid"),
    "refund_payout_failed": ("bad", lambda m, r: f"Refund {r} payout failed: {_g(m, 'reason', default='unknown')}"),
    "refund_store_credit": ("neutral", lambda m, r: f"Converted refund {r} to store credit ({_money(_g(m, 'amount'))})"),
    "order_cancelled_by_customer": ("neutral", lambda m, r: f"Buyer cancelled {r}"),
    "owner_sweep": ("neutral", lambda m, r: f"Swept {_money(_g(m, 'amount'))} to holding"),
    "fees_posted": ("neutral", lambda m, r: f"Posted {_money(_g(m, 'total', default=0))} collection fees"),
    # orders
    "order_held": ("bad", lambda m, r: f"Put {r} on hold{(': ' + m['reason']) if m.get('reason') else ''}"),
    "order_released": ("good", lambda m, r: f"Released hold on {r}"),
    "manual_payment_recorded": ("good", lambda m, r: f"Recorded {_money(_g(m, 'amount'))} {_g(m, 'channel')} payment on {r}"),
    "order_cancelled_by_staff": ("bad", lambda m, r: f"Cancelled {r} (refund {_g(m, 'refund_code')} to {_g(m, 'refund_to')})"),
    "order_quantity_changed": ("neutral", lambda m, r: f"Changed {r} quantity {_g(m, 'from')} → {_g(m, 'to')}"),
    "staff_order": ("good", lambda m, r: f"Placed {r} for a customer ({_g(m, 'method')})"),
    # ledger
    "reconciliation_accepted": ("good", lambda m, r: f"Accepted reconciliation {r}"),
    "reconciliation_line_resolved": ("neutral", lambda m, r: f"Resolved reconciliation line ({_g(m, 'resolution')})"),
    # admin, settings, data
    "settings_changed": ("neutral", lambda m, r: f"Changed {r} settings: {', '.join(m.get('keys', [])) or '-'}"),
    "duty_rate_changed": ("neutral", lambda m, r: f"Changed {r} duty {_g(m, 'old')}% → {_g(m, 'new')}%"),
    "role_created": ("neutral", lambda m, r: f"Created role {r}"),
    "role_updated": ("neutral", lambda m, r: f"Updated role {r}"),
    "staff_invited": ("neutral", lambda m, r: f"Invited {r} as {_g(m, 'role')}"),
    "staff_invite_resent": ("neutral", lambda m, r: f"Resent invite to {r}"),
    "staff_invite_cancelled": ("neutral", lambda m, r: f"Cancelled invite to {r}"),
    "staff_role_changed": ("neutral", lambda m, r: f"Changed {r} role {_g(m, 'old')} → {_g(m, 'new')}"),
    "staff_suspended": ("bad", lambda m, r: f"Suspended {r}"),
    "staff_reactivated": ("good", lambda m, r: f"Reactivated {r}"),
    "staff_sessions_revoked": ("neutral", lambda m, r: f"Signed {r} out everywhere ({_g(m, 'count', default=0)})"),
    "staff_session_revoked": ("neutral", lambda m, r: f"Ended a session of {r}"),
    "payout_number_updated": ("neutral", lambda m, r: f"Payout number updated for {r}"),
    "data_export": ("neutral", lambda m, r: f"Exported {r} ({_g(m, 'rows', default=0)} rows{', incl. customer details' if m.get('includes_pii') else ''})"),
    "catalog_import": ("neutral", lambda m, r: f"Imported catalog: {_g(m, 'created', default=0)} new, {_g(m, 'updated', default=0)} updated"),
}


def describe(row):
    """-> (summary, tone) for an AuditLog row."""
    m = row.metadata or {}
    entry = ACTIONS.get(row.action)
    if entry:
        try:
            return entry[1](m, row.target_ref or ""), entry[0]
        except Exception:  # noqa: BLE001
            pass
    words = row.action.replace(".", " ").replace("_", " ").strip().capitalize()
    tone = ("bad" if any(k in row.action for k in ("fail", "reject", "revers", "cancel"))
            else "good" if "release" in row.action else "neutral")
    return (f"{words} {row.target_ref}".strip(), tone)
