"""
One way to send an SMS, whatever the country: Ghana (+233) through Sailup, every other
country through Twilio. Which countries may receive sign-in codes at all is the Ops setting
Notifications -> otp_allowed_countries (the guard in accounts/customer_security.py).
"""
import phonenumbers


class SmsError(Exception):
    """The text couldn't be sent. provider = "sailup" | "twilio" | None (none configured)."""

    def __init__(self, message, *, provider=None, account_problem=False, pending_balance=False, status=None):
        super().__init__(message)
        self.provider, self.account_problem = provider, account_problem
        self.pending_balance, self.status = pending_balance, status


def _parse(phone):
    """Read a number with Ghana as the default: "054 845 2849" is Ghana, "+44..." stays UK.
    (Some numbers are stored the local way - e.g. older staff 2-step numbers.)"""
    try:
        return phonenumbers.parse(str(phone or "").strip(), "GH")
    except Exception:  # noqa: BLE001
        return None


def normalize(phone) -> str:
    """E.164 ("+233548452849") when it's a valid number; otherwise as given."""
    p = _parse(phone)
    if p is not None and phonenumbers.is_valid_number(p):
        return phonenumbers.format_number(p, phonenumbers.PhoneNumberFormat.E164)
    return str(phone or "").strip()


def region_of(phone) -> str | None:
    p = _parse(phone)
    return phonenumbers.region_code_for_number(p) if p is not None else None


def provider_for(phone) -> str:
    return "sailup" if region_of(phone) == "GH" or normalize(phone).startswith("+233") else "twilio"


def configured_for(phone) -> bool:
    from . import sailup, twilio
    return (sailup if provider_for(phone) == "sailup" else twilio).configured()


def any_configured() -> bool:
    from . import sailup, twilio
    return sailup.configured() or twilio.configured()


def send(to, body) -> dict:
    """{"provider", "id", "status"}; raises SmsError."""
    from . import sailup, twilio
    to = normalize(to)                     # both providers get "+233..." / "+44..."
    provider = provider_for(to)
    if provider == "sailup":
        if not sailup.configured():
            raise SmsError("Sailup isn't configured", provider=None)
        try:
            res = sailup.send_sms(to=to, body=body)
        except sailup.SailupError as exc:
            raise SmsError(str(exc), provider="sailup", account_problem=exc.account_problem, status=exc.status) from exc
        # "pending_balance" = queued at Sailup until topped up: returned (with its id), not raised -
        # callers decide (a sign-in code that late is useless; a notification can wait).
        return {"provider": "sailup", "id": res.get("id", ""), "status": res.get("status", "")}
    if not twilio.configured():
        raise SmsError("Twilio isn't configured - can't text numbers outside Ghana", provider=None)
    try:
        res = twilio.send_sms(to=to, body=body)
    except twilio.TwilioError as exc:
        raise SmsError(str(exc), provider="twilio", account_problem=exc.account_problem, status=exc.status) from exc
    return {"provider": "twilio", **res}
