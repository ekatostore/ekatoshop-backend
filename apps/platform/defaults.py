"""Canonical setting keys (contract: frontend features/platform/settings/keys.ts).
DB payloads (Setting.payload) override these defaults. Built from one table so
DEFAULTS and SETTINGS_SCHEMA can't drift apart."""

I, N, B, S, C, T, O = "integer", "number", "boolean", "string", "choice", "time", "object"
ALERT_CHOICES = ["email_badge:owner,ops", "badge:ops", "email:finance,owner",
                 "email:owner,finance", "email_badge:all", "off"]

# (group, key, type, default, label, extra)
_KEYS = [
    ("campaign", "default_window_days", I, 14, "Default campaign window", {"unit": "days", "min": 1}),
    ("campaign", "min_window_days", I, 7, "Minimum window", {"unit": "days", "min": 1}),
    ("campaign", "max_units_per_buyer", I, 5, "Max units per buyer", {"min": 1}),
    ("campaign", "moq_suggestion", C, "supplier_min_plus_10", "MOQ suggestion",
     {"choices": ["supplier_min", "supplier_min_plus_10", "supplier_min_plus_20", "manual"]}),
    ("campaign", "default_tier_count", C, "3", "Default price tiers", {"choices": ["2", "3", "4"]}),
    ("campaign", "auto_extend_enabled", B, True, "Auto-extend near target", {}),
    ("campaign", "auto_extend_threshold_pct", I, 90, "Auto-extend threshold", {"unit": "%", "min": 1, "max": 100}),
    ("campaign", "extension_hours", I, 48, "Extension length", {"unit": "hours", "min": 1}),
    ("campaign", "max_extensions", I, 1, "Max extensions", {"min": 0}),
    ("campaign", "manual_extension_min_role", C, "ops_manager", "Manual extension needs", {"choices": ["ops_manager", "owner"]}),
    ("campaign", "keep_selling_after_moq", B, True, "Keep selling after MOQ", {}),
    ("campaign", "auto_relaunch_failed", B, False, "Auto-relaunch failed campaigns", {}),
    ("campaign", "publish_min_role", C, "ops_manager", "Publishing needs", {"choices": ["ops_manager", "owner"]}),
    ("campaign", "landed_cost_required_to_publish", C, "block", "Landed cost missing at publish", {"choices": ["block", "warn"]}),
    ("campaign", "thin_margin_warning_enabled", B, True, "Warn on thin margin", {}),
    ("campaign", "thin_margin_pct", N, 8, "Thin margin below", {"unit": "%", "min": 0, "step": 0.5}),

    ("refund", "sla_working_days", I, 5, "Refund SLA", {"unit": "working days", "min": 1}),
    ("refund", "free_cancellation", C, "until_target", "Free cancellation",
     {"choices": ["until_target", "until_24h_before_deadline", "never"]}),
    ("refund", "auto_cancel_at_deadline", C, "queue_for_review", "Missed MOQ at deadline",
     {"choices": ["cancel_and_refund", "queue_for_review"]}),
    ("refund", "destination", C, "original_only", "Refund destination", {"choices": ["original_only", "original_or_wallet"]}),
    ("refund", "policy_text", S, "", "Refund policy (English, legal)", {"max_length": 2000}),
    ("refund", "policy_text_i18n", O, {}, "Refund policy translations",
     {"help": '{"tw": {"text": "…", "status": "draft"|"published"}}, max 400 chars each',
      "languages": ["tw"]}),
    ("refund", "payout_batching", C, "daily_0900", "Payout batching", {"choices": ["daily_0900", "twice_daily", "manual"]}),
    ("refund", "payout_retry_attempts", I, 2, "Payout retry attempts", {"min": 0, "max": 10}),
    ("refund", "instant_limit", N, 2000, "Instant refund limit", {"unit": "GHS", "min": 0}),
    ("refund", "second_approval_from", N, 10000, "Second approver from", {"unit": "GHS", "min": 0}),
    ("refund", "spike_alert", I, 10, "Alert on refund spike", {"unit": "refunds in 2 hours", "min": 1}),
    ("refund", "review_after_refunds", I, 3, "Hold for review after", {"unit": "refunds in 30 days", "min": 1}),
    ("refund", "low_balance_alert", N, 5000, "Alert when Paystack balance is below", {"unit": "GHS", "min": 0}),
    ("refund", "payout_retry_hours", I, 24, "Retry after", {"unit": "hours", "min": 1}),
    ("refund", "approval_role", C, "owner_or_finance", "Refund approval", {"choices": ["owner_or_finance", "owner"]}),
    ("refund", "escalate_enabled", B, True, "Escalate overdue refunds", {}),
    ("refund", "escalate_after_days", I, 4, "Escalate after", {"unit": "days", "min": 1}),
    ("refund", "offer_store_credit", B, True, "Offer store credit", {}),
    ("refund", "allow_partial", B, False, "Allow partial refunds", {}),
    ("refund", "damage_window_hours", I, 48, "Damage claim window", {"unit": "hours", "min": 1}),
    ("refund", "damage_default_resolution", C, "replacement_next_container", "Damage default",
     {"choices": ["replacement_next_container", "refund", "store_credit"]}),

    ("money", "display_currency", C, "GHS", "Display currency", {"choices": ["GHS"]}),
    ("money", "supplier_currency", C, "CNY", "Supplier currency", {"choices": ["CNY", "USD"]}),
    ("money", "rounding", C, "nearest_10_tiers", "Price rounding",
     {"choices": ["none", "nearest_1", "nearest_10_tiers", "nearest_50_tiers"]}),
    ("money", "fx_source", C, "bog_daily", "FX source", {"choices": ["bog_daily", "manual"]}),
    ("money", "fx_buffer_pct", N, 2, "FX buffer", {"unit": "%", "min": 0, "step": 0.1}),
    ("money", "fx_recheck_enabled", B, True, "Re-check FX before PO", {}),
    ("money", "fx_recheck_threshold_pct", N, 3, "FX re-check threshold", {"unit": "%", "min": 0, "step": 0.1}),
    ("money", "bank_transfer_hold_enabled", B, True, "Hold bank transfers", {}),
    ("money", "bank_transfer_hold_hours", I, 2, "Bank transfer hold", {"unit": "hours", "min": 0}),
    ("money", "held_account", S, "", "Held account (bank · account no.)", {"max_length": 120}),
    ("money", "min_float_cover", N, 1.05, "Minimum float cover", {"unit": "× refund liability", "min": 0, "step": 0.01}),
    # Delivery = item size x zone (apps/orders/delivery.py has the defaults and the rules).
    ("money", "delivery_zones", O, None, "Delivery zones", {}),
    ("money", "delivery_rates", O, None, "Delivery prices (zone x size)", {}),
    ("money", "delivery_extra_unit", O, None, "Extra units", {}),
    ("money", "pickup", O, None, "Warehouse pickup", {}),
    ("money", "free_delivery_over", C, "never", "Free delivery over", {"choices": ["never", "1000", "2500", "5000"]}),
    ("money", "warehouse_pickup_enabled", B, False, "Warehouse pickup", {}),
    ("money", "deposit_pct", I, 30, "Supplier deposit", {"unit": "%", "min": 0, "max": 100}),

    ("tax", "vat_pct", N, 15, "VAT", {"unit": "%", "min": 0, "max": 100, "step": 0.5}),
    ("tax", "vat_display", C, "included", "VAT display", {"choices": ["included", "added"]}),
    ("tax", "nhil_pct", N, 2.5, "NHIL", {"unit": "%", "min": 0, "max": 100, "step": 0.5}),
    ("tax", "getfund_pct", N, 2.5, "GETFund", {"unit": "%", "min": 0, "max": 100, "step": 0.5}),
    ("tax", "tin", S, "", "TIN", {"max_length": 30}),
    ("tax", "receipt_format", C, "vat_invoice", "Receipt format", {"choices": ["vat_invoice", "simple"]}),
    ("tax", "clearing_agent_fee", N, 950, "Clearing agent fee", {"unit": "₵ per container", "min": 0}),
    ("tax", "port_handling_fee", N, 420, "Port handling fee", {"unit": "₵ per container", "min": 0}),
    ("tax", "freight_allocation", C, "per_unit_volume", "Freight allocation",
     {"choices": ["per_unit_volume", "per_unit_weight", "per_unit_value"]}),
    ("tax", "include_import_costs_in_price", B, True, "Include import costs in price", {}),
    ("tax", "recalc_landed_on_actuals", B, True, "Recalculate landed cost on actuals", {}),

    ("notifications", "quiet_hours_start", T, "21:00", "Quiet hours start (GMT)", {}),
    ("notifications", "quiet_hours_end", T, "07:00", "Quiet hours end (GMT)", {}),
    ("notifications", "max_marketing_per_week", I, 2, "Max marketing messages / week", {"min": 0}),
    ("notifications", "opt_out_policy", C, "always_except_money", "Opt-out policy",
     {"choices": ["always_except_money", "always"]}),
    ("notifications", "batch_shipment_updates", B, True, "Batch shipment updates", {}),
    ("notifications", "buyer_channel_choice", B, True, "Buyers choose their channel", {}),
    ("notifications", "staff_alert_target_reached", C, "email_badge:owner,ops", "Alert: target reached", {"choices": ALERT_CHOICES}),
    ("notifications", "staff_alert_refund_overdue", C, "email:finance,owner", "Alert: refund overdue", {"choices": ALERT_CHOICES}),
    ("notifications", "staff_alert_po_overdue", C, "badge:ops", "Alert: PO overdue", {"choices": ALERT_CHOICES}),
    ("notifications", "staff_alert_float_cover", C, "email:owner,finance", "Alert: float cover low", {"choices": ALERT_CHOICES}),
    ("notifications", "daily_digest_enabled", B, True, "Daily digest", {}),
    ("notifications", "daily_digest_time", T, "07:00", "Daily digest time (GMT)", {}),
    ("notifications", "sms_cost_per_segment", N, None, "SMS cost per segment",
     {"unit": "GHS", "min": 0, "step": 0.01, "help": "Blank = the SMS channel's configured cost."}),

    ("notifications", "otp_allowed_countries", S, "GH", "Code SMS countries",
     {"max_length": 60, "help": "ISO codes, comma-separated. GH uses Sailup; other countries use Twilio. Others are refused."}),
    ("notifications", "email_code_countries", S, "", "Countries that verify by email",
     {"max_length": 60, "help": "ISO codes, comma-separated. Numbers from these countries get their codes by email (e.g. US, CA while texting isn't available)."}),
    ("notifications", "otp_per_number_hour", I, 5, "Codes per number per hour", {"min": 1}),
    ("notifications", "otp_per_number_day", I, 10, "Codes per number per day", {"min": 1}),
    ("notifications", "otp_per_ip_hour", I, 20, "Codes per IP per hour", {"min": 1}),
    ("notifications", "otp_challenge_mode", C, "threshold", "Turnstile challenge",
     {"choices": ["off", "threshold", "always"],
      "help": "threshold = only after the limits below; needs TURNSTILE_SECRET_KEY."}),
    ("notifications", "otp_challenge_per_number_hour", I, 2, "Challenge after codes per number / hour",
     {"min": 1}),
    ("notifications", "otp_challenge_per_ip_hour", I, 5, "Challenge after codes per IP / hour",
     {"min": 1}),
    ("notifications", "otp_daily_cap", I, 2000, "Daily code SMS ceiling",
     {"min": 1, "help": "Above this, code SMSes pause for the day and staff are alerted."}),
    ("company", "name", S, "Ekatostore", "Company name", {"max_length": 120, "help": "Printed on receipts and purchase orders."}),
    ("company", "terms_version", S, "2026-09", "Terms version",
     {"max_length": 20, "help": "Recorded with each sign-up's acceptance."}),
    ("company", "terms_url", S, "", "Terms URL", {"max_length": 255}),
    ("company", "support_whatsapp", S, "", "Support WhatsApp", {"max_length": 30}),
    ("company", "support_phone", S, "", "Support phone", {"max_length": 30}),
    ("company", "support_email", S, "", "Support email", {"max_length": 254}),
    ("company", "support_hours", S, "", "Support hours", {"max_length": 80}),
    ("company", "support_days", S, "1,2,3,4,5,6", "Support days (1=Mon … 7=Sun)",
     {"max_length": 20}),
    ("company", "support_open", T, "08:00", "Support opens (GMT)", {}),
    ("company", "support_close", T, "19:00", "Support closes (GMT)", {}),
    ("company", "support_reply_minutes", I, 120, "Typical reply time", {"unit": "minutes", "min": 1}),
    ("company", "address", S, "", "Address", {"max_length": 255, "help": "Printed on purchase orders."}),
    ("company", "tin", S, "", "TIN", {"max_length": 30}),
    ("company", "email", S, "", "Email", {"max_length": 254, "help": "Reply-to on POs sent to suppliers."}),
    ("company", "phone", S, "", "Phone", {"max_length": 30}),
]

DEFAULTS, SETTINGS_SCHEMA = {}, {}
for _g, _k, _t, _d, _label, _extra in _KEYS:
    DEFAULTS.setdefault(_g, {})[_k] = _d
    SETTINGS_SCHEMA.setdefault(_g, {})[_k] = {"type": _t, "label": _label, **_extra}

GROUP_LABELS = {"campaign": "Campaigns", "refund": "Refunds", "money": "Money & FX",
                "tax": "Tax & duty", "notifications": "Notifications",
                "company": "Company profile"}

# Old key -> (new key, value converter). Applied to stored payloads by migration
# platform 0005 and to PUT bodies from older clients.
LEGACY_KEYS = {
    "campaign": {"extension_limit": ("max_extensions", int),
                 "default_tier_count": ("default_tier_count", str)},
    "refund": {"max_attempts": ("payout_retry_attempts", int),
               "retry_hours": ("payout_retry_hours", int),
               "free_cancel_until_target": ("free_cancellation",
                                            lambda v: "until_target" if v else "never")},
    "money": {"rounding_step": ("rounding", lambda v: {1: "nearest_1", 10: "nearest_10_tiers",
                                                       50: "nearest_50_tiers"}.get(int(v or 0),
                                                                                   "none"))},
    "tax": {"vat_percent": ("vat_pct", float)},
}
LEGACY_DROP = {"tax": {"nhil_getfund_percent", "tin_on_receipts"},
               "notifications": {"push_enabled", "sms_money_events_only"},
               "money": {"delivery_fee_accra", "delivery_fee_other"},   # replaced by size x zone
               "campaign": {"price_breakdown"}}   # retired: the "where your money goes" section


def upgrade_payload(group, payload):
    """Rename legacy keys; split nhil_getfund_percent into nhil_pct + getfund_pct."""
    out = dict(payload or {})
    for old, (new, conv) in LEGACY_KEYS.get(group, {}).items():
        if old in out:
            val = out.pop(old)
            out.setdefault(new, conv(val) if val is not None else val)
    if group == "tax" and "nhil_getfund_percent" in out:
        half = float(out["nhil_getfund_percent"] or 0) / 2
        out.setdefault("nhil_pct", half)
        out.setdefault("getfund_pct", half)
    for k in LEGACY_DROP.get(group, ()):
        out.pop(k, None)
    return out
