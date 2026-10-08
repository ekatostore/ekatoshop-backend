"""
Who is calling: real client IP (through trusted proxies), a readable device,
and where from - shown as COUNTRY + NETWORK ("Ghana · MTN"), both reliable from IP data.
Towns are NOT shown: IP-to-town guesses are often wrong in Ghana (mobile networks route
through shared gateways), so a session in Accra could read "Prestea".

IP location runs entirely locally from an .mmdb file (DB-IP City Lite or
MaxMind GeoLite2 City - same format), so no visitor IP leaves the server.
If the file or the `maxminddb` package is missing, location is simply None.
"""
import ipaddress
import logging
import os
import re
from functools import lru_cache

from django.conf import settings

logger = logging.getLogger("ekatostore.accounts")


# --------------------------------------------------------------------------- client IP
@lru_cache(maxsize=1)
def _trusted_networks():
    nets = []
    for item in getattr(settings, "TRUSTED_PROXY_IPS", []) or []:
        try:
            nets.append(ipaddress.ip_network(item.strip(), strict=False))
        except ValueError:
            logger.warning("Ignoring invalid TRUSTED_PROXY_IPS entry %r", item)
    return nets


def _is_trusted(ip):
    try:
        addr = ipaddress.ip_address(ip)
    except (TypeError, ValueError):
        return False
    return any(addr in net for net in _trusted_networks())


def client_ip(request):
    """REMOTE_ADDR, unless it's a trusted proxy: then walk X-Forwarded-For from
    the right and take the first address that isn't itself a trusted proxy."""
    meta = request.META
    remote = meta.get("REMOTE_ADDR")
    if not _is_trusted(remote):
        return remote
    chain = [p.strip() for p in meta.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
    for hop in reversed(chain):
        try:
            ipaddress.ip_address(hop)
        except ValueError:
            continue
        if not _is_trusted(hop):
            return hop
    real = meta.get("HTTP_X_REAL_IP", "").strip()
    if real:
        try:
            ipaddress.ip_address(real)
            return real
        except ValueError:
            pass
    return chain[0] if chain else remote


def client_user_agent(request):
    """The browser's UA. A trusted proxy (the BFF) may pass it on as
    X-Forwarded-User-Agent when its own fetch() replaces User-Agent."""
    meta = request.META
    if _is_trusted(meta.get("REMOTE_ADDR")) and meta.get("HTTP_X_FORWARDED_USER_AGENT"):
        return meta["HTTP_X_FORWARDED_USER_AGENT"][:1000]
    return meta.get("HTTP_USER_AGENT", "")[:1000]


# --------------------------------------------------------------------------- location
@lru_cache(maxsize=1)
def _reader():
    path = getattr(settings, "GEOIP_DB_PATH", "")
    if not path or not os.path.exists(path):
        return None
    try:
        import maxminddb
    except ImportError:
        logger.warning("maxminddb isn't installed; IP location disabled.")
        return None
    try:
        return maxminddb.open_database(path)
    except Exception:  # noqa: BLE001 - a corrupt/partial file must not break sign-in
        logger.exception("Could not open GeoIP database at %s", path)
        return None


@lru_cache(maxsize=1)
def _asn_reader():
    """The network-provider database (DB-IP ASN Lite / GeoLite2-ASN), or None."""
    path = getattr(settings, "GEOIP_ASN_DB_PATH", "")
    if not path or not os.path.exists(path):
        return None
    try:
        import maxminddb
        return maxminddb.open_database(path)
    except Exception:  # noqa: BLE001 - optional; never break sign-in
        logger.exception("Could not open the network (ASN) database at %s", path)
        return None


def reload_database():
    _reader.cache_clear()
    _asn_reader.cache_clear()


# The names people know, for the networks they'll see most (matched on the registered
# organisation name, which is often the company behind the brand).
NETWORK_NAMES = [
    (r"scancom|\bmtn\b", "MTN"),
    (r"vodafone ghana|ghana telecom|telecel", "Telecel"),
    (r"airteltigo|millicom|\btigo\b|airtel ghana|\bairtel\b", "AirtelTigo"),
    (r"glo mobile|globacom", "Glo"),
    (r"surfline", "Surfline"),
    (r"busy internet|\bbusy\b", "Busy"),
    (r"\bgcnet\b|ghana cyber", "GCNet"),
    (r"comsys", "Comsys"),
]
DATA_CENTRES = [
    (r"amazon|aws", "Amazon"), (r"google", "Google"), (r"microsoft|azure", "Microsoft"),
    (r"digitalocean", "DigitalOcean"), (r"hetzner", "Hetzner"), (r"\bovh", "OVH"),
    (r"linode|akamai", "Akamai"), (r"oracle", "Oracle"), (r"cloudflare", "Cloudflare"),
    (r"\bm247\b|datacamp|leaseweb|choopa|vultr|contabo", None),
]
_SUFFIX = re.compile(r"[,.]?\s+(?:ltd|limited|plc|inc|llc|l\.?l\.?c|co|company|s\.?a|gmbh|b\.?v|corp|corporation)\.?$", re.I)


def network_name(org):
    """'SCANCOM PLC' -> 'MTN'; 'Hetzner Online GmbH' -> 'Hetzner (data centre)'."""
    raw = re.sub(r"\s+", " ", str(org or "")).strip()
    if not raw:
        return None
    low = raw.lower()
    for pattern, name in NETWORK_NAMES:
        if re.search(pattern, low):
            return name
    for pattern, name in DATA_CENTRES:
        if re.search(pattern, low):
            return f"{name or _tidy(raw)} (data centre)"
    return _tidy(raw)


def _tidy(raw):
    name = raw
    for _ in range(2):
        name = _SUFFIX.sub("", name).strip()
    if name.isupper() and len(name) > 4:
        name = name.title()
    return name[:40]


def network(ip):
    reader = _asn_reader()
    if reader is None:
        return None
    try:
        rec = reader.get(str(ip)) or {}
    except Exception:  # noqa: BLE001
        return None
    return network_name(rec.get("autonomous_system_organization"))


def _name(rec, key):
    names = (rec or {}).get(key, {}).get("names", {}) if isinstance(rec, dict) else {}
    return names.get("en") or next(iter(names.values()), None)


def locate(ip):
    """-> {city, region, country, country_code, label} or None.
    Private / loopback addresses -> label "Local network"."""
    if not ip:
        return None
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if addr.is_private or addr.is_loopback or addr.is_link_local:
        return {"city": None, "region": None, "country": None, "country_code": None,
                "label": "Local network"}
    reader = _reader()
    if reader is None:
        return None
    try:
        rec = reader.get(str(addr)) or {}
    except Exception:  # noqa: BLE001
        return None
    city = _name(rec, "city")
    subs = rec.get("subdivisions") or []
    region = _name({"s": subs[0]}, "s") if subs else None
    country = _name(rec, "country")
    cc = (rec.get("country") or {}).get("iso_code")
    if not country:
        return None
    net = network(addr)
    # Label = what IP data gets right: the country and the network. (city/region are kept
    # for anyone who needs them, but never shown - they're often wrong in Ghana.)
    label = " · ".join(x for x in (country, net) if x)
    return {"city": city, "region": region, "country": country, "country_code": cc,
            "network": net, "label": label}


# --------------------------------------------------------------------------- device
_APP_PREFIXES = ("EkatostoreOps/", "EkatoshopOps/")   # current, legacy app builds


def describe_device(ua):
    """-> {label, type, browser, browser_version, os, os_version, brand, model}.
    type: app | mobile | tablet | desktop | bot | unknown."""
    ua = ua or ""
    info = {"type": "unknown", "browser": None, "browser_version": None, "os": None,
            "os_version": None, "brand": None, "model": None}
    prefix = next((p for p in _APP_PREFIXES if ua.startswith(p)), None)
    if prefix:
        # "EkatostoreOps/1.4.0 (Android 14; SM-A155F)"
        ver = ua[len(prefix):].split(" ", 1)[0]
        inside = ua[ua.find("(") + 1:ua.find(")")] if "(" in ua and ")" in ua else ""
        parts = [p.strip() for p in inside.split(";") if p.strip()]
        os_part = parts[0] if parts else ""
        info.update(type="app", browser="Ekatostore Ops app", browser_version=ver,
                    os=os_part.split(" ")[0] or None,
                    os_version=(os_part.split(" ", 1)[1] if " " in os_part else None),
                    model=parts[1] if len(parts) > 1 else None)
        info["label"] = " · ".join(x for x in (f"Ekatostore Ops {ver}".strip(), info["model"],
                                               os_part or None) if x)
        return info
    try:
        from user_agents import parse
    except ImportError:
        return _fallback(ua, info)
    u = parse(ua)
    info.update(
        type=("bot" if u.is_bot else "tablet" if u.is_tablet else "mobile" if u.is_mobile
              else "desktop" if u.is_pc else "unknown"),
        browser=u.browser.family if u.browser.family != "Other" else None,
        browser_version=u.browser.version_string or None,
        os=u.os.family if u.os.family != "Other" else None,
        os_version=u.os.version_string or None,
        brand=u.device.brand if u.device.brand not in (None, "Generic", "Other") else None,
        model=u.device.model if u.device.model not in (None, "Other", "Smartphone") else None)
    browser = " ".join(x for x in (info["browser"], (info["browser_version"] or "").split(".")[0]) if x)
    os_ = " ".join(x for x in (info["os"], info["os_version"]) if x)
    device = " ".join(x for x in (info["brand"], info["model"]) if x)
    info["label"] = " · ".join(x for x in (device, browser, os_) if x) or "Unknown device"
    return info


def _fallback(ua, info):
    os_ = ("iOS" if ("iPhone" in ua or "iPad" in ua) else "Android" if "Android" in ua else
           "Windows" if "Windows" in ua else "macOS" if "Mac OS X" in ua else
           "Linux" if "Linux" in ua else None)
    browser = ("Edge" if "Edg/" in ua else "Chrome" if "Chrome/" in ua else
               "Firefox" if "Firefox/" in ua else "Safari" if "Safari/" in ua else None)
    info.update(os=os_, browser=browser,
                type=("tablet" if "iPad" in ua else "mobile" if ("Mobile" in ua or
                                                                   "Android" in ua) else
                      "desktop" if os_ else "unknown"))
    info["label"] = " · ".join(x for x in (browser, os_) if x) or "Unknown device"
    return info
