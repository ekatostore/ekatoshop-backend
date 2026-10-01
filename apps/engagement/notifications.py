"""Thin delivery shim (real providers in Phase 9)."""
import logging

logger = logging.getLogger("ekatostore.engagement")


def send_sms(to, message):
    logger.info("SMS -> %s: %s", to, message)
