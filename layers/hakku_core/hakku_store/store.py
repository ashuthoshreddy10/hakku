"""DynamoDB single-table access for cases.

Keys: PK = CASE#<id>; SK = META | EVIDENCE#<id> | FACT#<name> | CHECK#<id> |
DEADLINE#<id> | EVENT#<seq, zero-padded>.

Every state change goes through `record`, which writes the event and the META update
in one transaction, conditioned on the event sequence number. Concurrent writers
cannot fork the chain: the loser's transaction is cancelled and it retries.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from .events import GENESIS, build_event, plain, verify_chain


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class ConflictError(Exception):
    """The case changed under us (status or sequence). Caller decides whether to retry."""


class Store:
    def __init__(self, table_name: str | None = None, resource=None):
        self.table_name = table_name or os.environ["TABLE_NAME"]
        self.ddb = resource or boto3.resource("dynamodb")
        self.table = self.ddb.Table(self.table_name)
        self.client = self.ddb.meta.client

    # -- reads ----------------------------------------------------------
    def meta(self, case_id: str) -> dict | None:
        item = self.table.get_item(Key={"PK": f"CASE#{case_id}", "SK": "META"}, ConsistentRead=True).get("Item")
        return plain(item) if item else None

    def items(self, case_id: str, prefix: str | None = None) -> list[dict]:
        cond = Key("PK").eq(f"CASE#{case_id}")
        if prefix:
            cond = cond & Key("SK").begins_with(prefix)
        out, kwargs = [], {"KeyConditionExpression": cond, "ConsistentRead": True}
        while True:
            page = self.table.query(**kwargs)
            out.extend(plain(i) for i in page.get("Items", []))
            if "LastEvaluatedKey" not in page:
                return out
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def evidence(self, case_id: str) -> list[dict]:
        return self.items(case_id, "EVIDENCE#")

    def events(self, case_id: str) -> list[dict]:
        return self.items(case_id, "EVENT#")

    def verify(self, case_id: str) -> dict:
        return verify_chain(self.events(case_id))

    def queue(self, limit: int = 50) -> list[dict]:
        page = self.table.query(IndexName="Queue", KeyConditionExpression=Key("GSI1PK").eq("QUEUE"),
                                Limit=limit)
        return [plain(i) for i in page.get("Items", [])]

    # -- writes ---------------------------------------------------------
    def create_case(self, case_id: str, meta: dict, *, actor: str, data: dict | None = None,
                    now: datetime | None = None) -> dict:
        now = now or utcnow()
        ev = build_event(case_id=case_id, seq=1, ts=iso(now), actor=actor, action="case_created",
                         data=data or {}, prev_hash=GENESIS)
        item = {"PK": f"CASE#{case_id}", "SK": "META", **meta, "caseId": case_id, "createdAt": iso(now),
                "updatedAt": iso(now), "eventSeq": 1, "lastEventHash": ev["hash"]}
        self.client.transact_write_items(TransactItems=[
            {"Put": {"TableName": self.table_name, "Item": _ddb(item),
                     "ConditionExpression": "attribute_not_exists(PK)"}},
            {"Put": {"TableName": self.table_name, "Item": _ddb(self._event_item(ev, meta.get("expiresAt"))),
                     "ConditionExpression": "attribute_not_exists(PK)"}},
        ])
        return item

    def record(self, case_id: str, *, actor: str, action: str, data: dict | None = None,
               set_meta: dict | None = None, expect_status: str | None = None,
               puts: list[dict] | None = None, updates: list[dict] | None = None,
               now: datetime | None = None, retries: int = 3) -> dict:
        """Append one event and apply META changes and extra item writes atomically."""
        for _ in range(retries):
            meta = self.meta(case_id)
            if meta is None:
                raise KeyError(case_id)
            if expect_status and meta.get("status") != expect_status:
                raise ConflictError(f"status is {meta.get('status')}, expected {expect_status}")
            now_ = now or utcnow()
            seq = int(meta["eventSeq"]) + 1
            ev = build_event(case_id=case_id, seq=seq, ts=iso(now_), actor=actor, action=action,
                             data=data or {}, prev_hash=meta["lastEventHash"])
            sets = {"eventSeq": seq, "lastEventHash": ev["hash"], "updatedAt": iso(now_), **{k: v for k, v in (set_meta or {}).items() if v is not None}}
            names = {f"#k{i}": k for i, k in enumerate(sets)}
            values = {f":v{i}": v for i, v in enumerate(sets.values())}
            values[":prevSeq"] = int(meta["eventSeq"])
            cond = "eventSeq = :prevSeq"
            if expect_status:
                names["#status"] = "status"
                values[":expStatus"] = expect_status
                cond += " AND #status = :expStatus"
            tx = [
                {"Update": {"TableName": self.table_name, "Key": _ddb({"PK": f"CASE#{case_id}", "SK": "META"}),
                            "UpdateExpression": "SET " + ", ".join(f"#k{i} = :v{i}" for i in range(len(sets))),
                            "ConditionExpression": cond,
                            "ExpressionAttributeNames": names, "ExpressionAttributeValues": _ddb(values)}},
                {"Put": {"TableName": self.table_name, "Item": _ddb(self._event_item(ev, meta.get("expiresAt"))),
                         "ConditionExpression": "attribute_not_exists(PK)"}},
            ]
            for p in puts or []:
                tx.append({"Put": {"TableName": self.table_name, "Item": _ddb(p["item"]),
                                   **({"ConditionExpression": p["condition"]} if p.get("condition") else {})}})
            for u in updates or []:
                tx.append({"Update": {"TableName": self.table_name, **_ddb_update(u)}})
            try:
                self.client.transact_write_items(TransactItems=tx)
                return ev
            except ClientError as e:
                if e.response["Error"]["Code"] != "TransactionCanceledException":
                    raise
                reasons = [r.get("Code") for r in e.response.get("CancellationReasons", [])]
                # Only a lost race on the META row is retried; any other failed condition is a conflict.
                if reasons and reasons[0] == "ConditionalCheckFailed" and all(
                        r in (None, "None") for r in reasons[1:]):
                    if expect_status and (self.meta(case_id) or {}).get("status") != expect_status:
                        raise ConflictError("status changed") from e
                    continue
                raise ConflictError(f"write conditions failed: {reasons}") from e
        raise ConflictError("too many concurrent writes")

    def clear_task_token(self, case_id: str, token: str) -> bool:
        """Clear the stored task token once the paused run has been resumed, but only if it is still
        the same token: the run may already have paused again and stored a new one. Not an event:
        tokens never enter the event log. Returns False if the token had already changed."""
        try:
            self.table.update_item(
                Key={"PK": f"CASE#{case_id}", "SK": "META"},
                UpdateExpression="SET taskToken = :empty REMOVE resumePending",
                ConditionExpression="taskToken = :token",
                ExpressionAttributeValues={":empty": "", ":token": token})
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    @staticmethod
    def _event_item(ev: dict, expires_at) -> dict:
        item = {"PK": f"CASE#{ev['case_id']}", "SK": f"EVENT#{ev['seq']:06d}", **ev}
        if expires_at:
            item["expiresAt"] = expires_at
        return item


# -- conversion. The resource's client serialises Python values itself; we only turn
# floats into Decimals and drop None attributes.


def _to_ddb_value(v):
    if isinstance(v, float):
        from decimal import Decimal
        v = Decimal(str(v))
    if isinstance(v, dict):
        return {k: _to_ddb_value(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_to_ddb_value(x) for x in v]
    return v


def _ddb(d: dict) -> dict:
    return {k: _to_ddb_value(v) for k, v in d.items() if v is not None}


def _ddb_update(u: dict) -> dict:
    out = {"Key": _ddb(u["key"]), "UpdateExpression": u["expression"]}
    if u.get("condition"):
        out["ConditionExpression"] = u["condition"]
    if u.get("names"):
        out["ExpressionAttributeNames"] = u["names"]
    if u.get("values"):
        out["ExpressionAttributeValues"] = _ddb(u["values"])
    return out
