"""Run the rule engine for a stored case and save the result (shared by the pipeline step and
the caseworker API). Reads rider-confirmed facts and caseworker overrides from DynamoDB."""
from __future__ import annotations

import hashlib
import json

from .facts import for_engine


def digest(result: dict) -> str:
    return hashlib.sha256(json.dumps(result, sort_keys=True, default=str).encode()).hexdigest()


def next_deadline(result: dict) -> str | None:
    due = sorted(d["due"] for d in result.get("deadlines", []) if d.get("status") == "computed")
    return due[0] if due else None


def evaluate(engine, items: list[dict], extra_facts: dict | None = None, overrides: dict | None = None):
    """Return (meta, facts, overrides, result). extra_facts/overrides are applied on top of stored ones."""
    meta, facts = for_engine(items)
    facts.update(extra_facts or {})
    stored = next((i.get("overrides") for i in items if i["SK"] == "OVERRIDES"), None) or {}
    ov = {**stored, **(overrides or {})}
    return meta, facts, ov, engine.evaluate(facts, ov)


def save_plan(case_id: str, meta: dict, facts: dict, result: dict) -> tuple[dict, dict, dict]:
    """(put for RULES#latest, set_meta for META, event summary)."""
    d = digest(result)
    nxt = next_deadline(result)
    set_meta = {"rulesDigest": d, "nextDeadline": nxt,
                "GSI1SK": f"{nxt or '9999-12-31'}#{meta['createdAt']}#{case_id}"}
    summary = {"rule_pack": result["rule_pack"], "applies": result["applies"], "result_sha256": d,
               "not_found": [c["id"] for c in result.get("checks", []) if c["result"] == "not_found_in_material"],
               "next_deadline": nxt}
    put = {"item": {"PK": f"CASE#{case_id}", "SK": "RULES#latest", "result": result, "facts": facts,
                    "sha256": d, "expiresAt": meta.get("expiresAt")}}
    return put, set_meta, summary


def run(store, engine, case_id: str, actor: str = "system:rules") -> dict:
    meta, facts, _, result = evaluate(engine, store.items(case_id))
    put, set_meta, summary = save_plan(case_id, meta, facts, result)
    store.record(case_id, actor=actor, action="rules_evaluated", data=summary, set_meta=set_meta, puts=[put])
    return {"case_id": case_id, **summary}
