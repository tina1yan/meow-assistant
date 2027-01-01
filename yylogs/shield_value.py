"""Independent shield data. HP, companion HP, qi and accumulated damage are never substitutes."""

import math


def numeric(n):
    return type(n) in (int, float) and 0 <= n <= 1e15 and math.isfinite(n)


def read_shield(resources):
    """Optional public fields. A valid zero explicitly ends this shield."""
    if not isinstance(resources, dict):
        return None
    if resources.get("shieldActive") is False:
        return 0.0
    shield = resources.get("shield")
    nested = shield if isinstance(shield, dict) else {}
    if nested.get("active") is False:
        return 0.0
    current = resources.get("shieldCurrent", nested.get("current"))
    maximum = resources.get("shieldMax", nested.get("max"))
    if numeric(current) and numeric(maximum) and maximum > 0 and current <= maximum:
        return current / maximum
    percent = resources.get("shieldPercent", nested.get("percent"))
    if numeric(percent) and percent <= 100:
        return percent / 100
    ratio = resources.get("shieldRatio", nested.get("ratio"))
    if numeric(ratio) and ratio <= 1:
        return float(ratio)
    return None


def reported_active(resources):
    """Whether the publisher confirmed a shield with no numeric meter."""
    if not isinstance(resources, dict):
        return False
    shield = resources.get("shield")
    return (resources.get("shieldActive") is True or
            (isinstance(shield, dict) and shield.get("active") is True))
