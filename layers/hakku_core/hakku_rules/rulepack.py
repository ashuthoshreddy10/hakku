"""Load and validate a versioned YAML rule pack."""
from __future__ import annotations

from pathlib import Path

import yaml

from .workcal import DATA_DIR

REQUIRED_TOP = ("id", "version", "jurisdiction", "sources", "gates", "checks", "judgment_items", "deadlines")
REQUIRED_ITEM = ("id", "label", "citation", "verify")
UNITS = {"working_days", "calendar_days"}
ANCHORS = {"intimation", "filed"}


class RulePackError(ValueError):
    pass


def load_rulepack(path: Path | str | None = None) -> dict:
    path = Path(path) if path else DATA_DIR / "rulepacks" / "tg-act21-2026.yaml"
    pack = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    validate(pack)
    return pack


def validate(pack: dict) -> None:
    for key in REQUIRED_TOP:
        if key not in pack:
            raise RulePackError(f"rule pack missing '{key}'")
    for section in ("gates", "checks", "judgment_items", "deadlines"):
        seen = set()
        for item in pack[section]:
            for key in REQUIRED_ITEM:
                if key not in item:
                    raise RulePackError(f"{section}: item {item.get('id')} missing '{key}'")
            if not isinstance(item["verify"], bool):
                raise RulePackError(f"{section}.{item['id']}: verify must be true/false")
            if item["id"] in seen:
                raise RulePackError(f"{section}: duplicate id {item['id']}")
            seen.add(item["id"])
    for d in pack["deadlines"]:
        if d.get("unit") not in UNITS:
            raise RulePackError(f"deadline {d['id']}: unit must be one of {UNITS}")
        if d.get("anchor") not in ANCHORS:
            raise RulePackError(f"deadline {d['id']}: anchor must be one of {ANCHORS}")
        if not isinstance(d.get("amount"), int) or d["amount"] < 1:
            raise RulePackError(f"deadline {d['id']}: amount must be a positive integer")
    # Anything sourced from the unread Rules must stay flagged.
    rules_read = pack["sources"].get("rules", {}).get("read_directly", False)
    if not rules_read:
        for section in ("gates", "checks", "judgment_items", "deadlines"):
            for item in pack[section]:
                if "Rule" in item["citation"] and not item["verify"]:
                    raise RulePackError(
                        f"{section}.{item['id']} cites the Rules, which are unread: verify must be true")


def by_id(pack: dict, section: str) -> dict[str, dict]:
    return {item["id"]: item for item in pack[section]}
