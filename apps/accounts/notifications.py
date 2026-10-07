"""
Out-of-band delivery. Email goes through the branded layout (apps/common/mailer)
and the configured backend (Resend when RESEND_API_KEY is set; console in dev,
locmem in tests). SMS goes through Sailup when SAILUP_API_KEY is set, else it's logged.
"""
import logging

from rest_framework.exceptions import APIException

logger = logging.getLogger("ekatostore.notifications")


class SmsUnavailable(APIException):
    """The text couldn't be sent. A DRF error (503), so any view that doesn't catch
    it still answers cleanly; customer code screens turn it into SendRefused."""
    status_code = 503
    default_detail = "We couldn't send the text message right now. Try again in a minute."
    default_code = "sms_unavailable"


def send_sms(to, message):
    """
    Send one SMS (sign-in / security codes) - Ghana through Sailup, other countries through
    Twilio (apps/common/sms.py). With no provider for that number, it's only logged
    (development). Returns the provider's message id. Raises SmsUnavailable on failure.
    """
    from apps.common import sms
    if not sms.configured_for(to):
        if sms.any_configured() and sms.provider_for(to) == "twilio":
            raise SmsUnavailable("We can't text numbers outside Ghana yet.")
        logger.info("SMS -> %s: %s", to, message)
        return ""
    try:
        res = sms.send(to, message)
    except sms.SmsError as exc:
        report_sms_problem(exc)
        raise SmsUnavailable() from exc
    if res.get("status") == "pending_balance":
        report_sms_problem(None, pending_balance=True)
        # It's queued at Sailup until the balance is topped up - far too late for a code.
        raise SmsUnavailable()
    return res.get("id", "")


def report_sms_problem(exc, *, pending_balance=False):
    """Tell settings admins when an SMS account itself has a problem (not one bad number).
    Sailup keeps its original alert keys (balance / http_<status>) so dedupe carries on."""
    from apps.notifications import staff_alerts
    provider = getattr(exc, "provider", None) or "sailup"
    if pending_balance:
        staff_alerts.safe(staff_alerts.sms_provider_problem, "balance",
                          title="SMS balance is empty",
                          body="Sailup is holding text messages until the balance is topped up. "
                               "Sign-in codes can't be delivered until then.")
    elif exc is not None and getattr(exc, "account_problem", False):
        status = getattr(exc, "status", "")
        if provider == "twilio":
            staff_alerts.safe(staff_alerts.sms_provider_problem, f"twilio_http_{status}",
                              title="Twilio is refusing text messages (numbers outside Ghana)",
                              body=f"{exc}. Check the Account SID / Auth Token, the Messaging Service sender "
                                   "and Geo permissions (the country must be enabled) in the Twilio console.")
        else:
            staff_alerts.safe(staff_alerts.sms_provider_problem, f"http_{status}",
                              title="SMS provider is refusing messages",
                              body=f"Sailup answered {status}. Check the API key, sender ID and balance "
                                   "in the Sailup dashboard.")

def send_email(to, subject, message, audience="customer"):
    """Plain message in the branded layout - prefer a dedicated apps.common.emails function."""
    from apps.common import emails
    from apps.common.mailer import send_branded
    send_branded(to, emails.generic(subject, message, audience=audience), tags={"type": "generic"})
