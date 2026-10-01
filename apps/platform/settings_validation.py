"""Type-check a settings payload against SETTINGS_SCHEMA."""
from rest_framework.exceptions import ValidationError

from .defaults import SETTINGS_SCHEMA, upgrade_payload

POLICY_MAX = 400


def _time_ok(v):
    return isinstance(v, str) and len(v) == 5 and v[2] == ":" and v[:2].isdigit() \
        and v[3:].isdigit() and int(v[:2]) < 24 and int(v[3:]) < 60


def validate_payload(group, payload):
    payload = upgrade_payload(group, payload)
    schema, errors, clean = SETTINGS_SCHEMA.get(group, {}), {}, {}
    for key, val in payload.items():
        meta = schema.get(key)
        if meta is None:
            errors[key] = ["Unknown setting."]
            continue
        t = meta["type"]
        if val is None and key == "sms_cost_per_segment":
            clean[key] = None
            continue
        try:
            if t == "boolean":
                if not isinstance(val, bool):
                    raise ValueError("Must be true or false.")
            elif t == "integer":
                if isinstance(val, bool) or int(val) != float(val):
                    raise ValueError("Must be a whole number.")
                val = int(val)
            elif t == "number":
                if isinstance(val, bool):
                    raise ValueError("Must be a number.")
                val = float(val)
            elif t == "choice":
                val = str(val)
                if val not in meta["choices"]:
                    raise ValueError(f"Use one of: {', '.join(meta['choices'])}.")
            elif t == "time":
                if not _time_ok(val):
                    raise ValueError("Use HH:MM.")
            elif t == "string":
                val = "" if val is None else str(val)
                if len(val) > meta.get("max_length", 2000):
                    raise ValueError(f"At most {meta.get('max_length')} characters.")
            elif t == "object" and key == "policy_text_i18n":
                val = _policy_i18n(val, meta.get("languages", []))
            if t in ("integer", "number"):
                if "min" in meta and val < meta["min"]:
                    raise ValueError(f"At least {meta['min']}.")
                if "max" in meta and val > meta["max"]:
                    raise ValueError(f"At most {meta['max']}.")
        except (TypeError, ValueError) as exc:
            errors[key] = [str(exc) if str(exc) else "Invalid value."]
            continue
        clean[key] = val
    if errors:
        raise ValidationError(errors)
    return clean


def _policy_i18n(val, languages):
    if not isinstance(val, dict):
        raise ValueError('Use {"tw": {"text": "…", "status": "draft"|"published"}}.')
    out = {}
    for lang, entry in val.items():
        if lang not in languages:
            raise ValueError(f"Unsupported language '{lang}'. Supported: {', '.join(languages)}.")
        if not isinstance(entry, dict):
            raise ValueError(f"{lang}: use {{text, status}}.")
        text = str(entry.get("text", ""))
        status = entry.get("status", "draft")
        if len(text) > POLICY_MAX:
            raise ValueError(f"{lang}: at most {POLICY_MAX} characters.")
        if status not in ("draft", "published"):
            raise ValueError(f"{lang}: status is draft or published.")
        out[lang] = {"text": text, "status": status}
    return out
