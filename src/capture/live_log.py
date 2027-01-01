"""Live-test lines for meow.log. No player names or capture payloads."""
from __future__ import annotations

import logging

LOG = logging.getLogger("meow.live")


def setup(handler):
    LOG.setLevel(logging.INFO)
    LOG.propagate = False
    if handler not in LOG.handlers:
        LOG.addHandler(handler)


def line(message, *args):
    LOG.info(message, *args)
