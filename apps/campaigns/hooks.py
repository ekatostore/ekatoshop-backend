"""Side effects when a campaign changes state: audit rows and staff alerts.
Called inside the transaction that changed the campaign."""


def on_target_met(campaign, *, via):
    from django.utils import timezone

    from apps.platform.services import record_audit
    if not campaign.target_met_at:
        campaign.target_met_at = timezone.now()
        type(campaign).objects.filter(pk=campaign.pk).update(target_met_at=campaign.target_met_at)
    record_audit("campaign_target_met", actor=None, target_type="campaign",
                 target_id=campaign.id, target_ref=campaign.code,
                 metadata={"committed": campaign.committed_units, "moq": campaign.moq_target,
                           "via": via})
    try:
        from apps.notifications import staff_alerts
        staff_alerts.campaign_target_met(campaign)
    except Exception:  # noqa: BLE001 - alerts must never block a payment
        import logging
        logging.getLogger("ekatostore.alerts").exception("target_met alert failed")


def on_closing(campaign):
    from apps.platform.services import record_audit
    record_audit("campaign_closing", actor=None, target_type="campaign", target_id=campaign.id,
                 target_ref=campaign.code,
                 metadata={"committed": campaign.committed_units, "moq": campaign.moq_target})
    try:
        from apps.notifications import staff_alerts
        staff_alerts.campaign_closing(campaign)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger("ekatostore.alerts").exception("closing alert failed")


def on_deadline_missed(campaign):
    try:
        from apps.notifications import staff_alerts
        staff_alerts.campaign_failed(campaign, awaiting_finance=True)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger("ekatostore.alerts").exception("deadline alert failed")
