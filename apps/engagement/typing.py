"""
"Typing..." in support chats (customer <-> staff), WhatsApp-style.

Each side tells us it's typing at most every few seconds; we keep that in the
cache (Redis) for TTL seconds, so it fades by itself if someone stops typing or
closes the tab. The other side checks every ~2 s. Nothing touches the database
except the access check on the thread. Sending a message (or clearing the box)
clears it at once.
"""
from django.core.cache import cache

TTL = 6  # seconds; senders refresh every ~3 s while typing
SIDES = ("customer", "staff")


def _key(thread_id, side):
    return f"support:typing:{thread_id}:{side}"


def first_name(full_name) -> str:
    return (full_name or "").strip().split(" ")[0][:40]


def set_typing(thread_id, side, name, typing=True):
    if side not in SIDES:
        raise ValueError(side)
    if typing:
        cache.set(_key(thread_id, side), first_name(name) or "", timeout=TTL)
    else:
        cache.delete(_key(thread_id, side))


def typing_state(thread_id, side) -> dict:
    """Is `side` typing in this thread? {"typing": bool, "name": first name or None}."""
    value = cache.get(_key(thread_id, side))
    return {"typing": value is not None, "name": (value or None) if value is not None else None}
