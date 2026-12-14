"""テスト用のインメモリ DynamoDB / SSM フェイクおよびイベント生成ヘルパー。"""

from __future__ import annotations

import copy
import json
from typing import Any


class FakeClientError(Exception):
    """botocore.exceptions.ClientError 互換のフェイク例外。"""

    def __init__(
        self,
        code: str,
        message: str = "",
        cancellation_reasons: list[dict[str, str]] | None = None,
    ) -> None:
        super().__init__(message or code)
        self.response: dict[str, Any] = {
            "Error": {"Code": code, "Message": message or code}
        }
        if cancellation_reasons is not None:
            self.response["CancellationReasons"] = cancellation_reasons


class InMemoryDynamoDBClient:
    """低レベル boto3 DynamoDB クライアントの主要操作を再現するインメモリフェイク。"""

    def __init__(self, table_name: str = "agent-hub-items", page_size: int = 100) -> None:
        self.tables: dict[str, dict[tuple[str, str], dict[str, Any]]] = {table_name: {}}
        self.page_size = page_size

    def _table(self, table_name: str) -> dict[tuple[str, str], dict[str, Any]]:
        return self.tables.setdefault(table_name, {})

    def _check_condition(
        self,
        existing: dict[str, Any] | None,
        condition: str | None,
        expr_values: dict[str, Any] | None,
        expr_names: dict[str, str] | None = None,
    ) -> bool:
        if not condition:
            return True
        values = expr_values or {}
        names = expr_names or {}
        if condition in ("attribute_not_exists(PK)", "attribute_not_exists(SK)"):
            return existing is None
        if condition == "attribute_exists(PK)":
            return existing is not None
        if condition.startswith("attribute_exists(PK) AND version = "):
            if existing is None:
                return False
            placeholder = condition.split("version = ", 1)[1].strip()
            expected_attr = values.get(placeholder)
            return existing.get("version") == expected_attr
        if condition == "attribute_exists(PK) AND attribute_not_exists(version)":
            return existing is not None and "version" not in existing
        if (
            condition
            == "attribute_exists(PK) AND (artifact_kind = :doc OR attribute_not_exists(artifact_kind))"
        ):
            if existing is None:
                return False
            return (
                "artifact_kind" not in existing
                or existing.get("artifact_kind") == values.get(":doc")
            )
        if condition.startswith("attribute_exists(PK) AND ") and " = " in condition:
            if existing is None:
                return False
            rhs = condition.split("attribute_exists(PK) AND ", 1)[1]
            attr_token, val_token = [part.strip() for part in rhs.split(" = ", 1)]
            attr_name = names.get(attr_token, attr_token)
            return existing.get(attr_name) == values.get(val_token)
        raise ValueError(f"未対応の ConditionExpression: {condition}")

    def get_item(self, TableName: str, Key: dict[str, Any]) -> dict[str, Any]:
        pk = Key["PK"]["S"]
        sk = Key["SK"]["S"]
        item = self._table(TableName).get((pk, sk))
        if item is None:
            return {}
        return {"Item": copy.deepcopy(item)}

    def put_item(
        self,
        TableName: str,
        Item: dict[str, Any],
        ConditionExpression: str | None = None,
        ExpressionAttributeNames: dict[str, str] | None = None,
        ExpressionAttributeValues: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        table = self._table(TableName)
        pk = Item["PK"]["S"]
        sk = Item["SK"]["S"]
        existing = table.get((pk, sk))
        if not self._check_condition(
            existing, ConditionExpression, ExpressionAttributeValues, ExpressionAttributeNames
        ):
            raise FakeClientError("ConditionalCheckFailedException")
        table[(pk, sk)] = copy.deepcopy(Item)
        return {}

    def delete_item(
        self,
        TableName: str,
        Key: dict[str, Any],
        ConditionExpression: str | None = None,
        ExpressionAttributeValues: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        table = self._table(TableName)
        pk = Key["PK"]["S"]
        sk = Key["SK"]["S"]
        existing = table.get((pk, sk))
        if not self._check_condition(existing, ConditionExpression, ExpressionAttributeValues):
            raise FakeClientError("ConditionalCheckFailedException")
        table.pop((pk, sk), None)
        return {}

    def update_item(
        self,
        TableName: str,
        Key: dict[str, Any],
        UpdateExpression: str,
        ConditionExpression: str | None = None,
        ExpressionAttributeNames: dict[str, str] | None = None,
        ExpressionAttributeValues: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """SET / REMOVE を含む基本的な UpdateExpression をインメモリで再現する。"""
        table = self._table(TableName)
        pk = Key["PK"]["S"]
        sk = Key["SK"]["S"]
        existing = table.get((pk, sk))
        if not self._check_condition(
            existing, ConditionExpression, ExpressionAttributeValues, ExpressionAttributeNames
        ):
            raise FakeClientError("ConditionalCheckFailedException")
        if existing is None:
            existing = {"PK": copy.deepcopy(Key["PK"]), "SK": copy.deepcopy(Key["SK"])}
            table[(pk, sk)] = existing

        names = ExpressionAttributeNames or {}
        values = ExpressionAttributeValues or {}
        expr = UpdateExpression.strip()

        # SET 句と REMOVE 句を順に分離して適用する
        clauses: list[tuple[str, str]] = []
        tokens = expr.split()
        current_op: str | None = None
        current_buf: list[str] = []
        for tok in tokens:
            if tok in ("SET", "REMOVE"):
                if current_op is not None:
                    clauses.append((current_op, " ".join(current_buf)))
                current_op = tok
                current_buf = []
            else:
                current_buf.append(tok)
        if current_op is not None:
            clauses.append((current_op, " ".join(current_buf)))

        for op, body in clauses:
            if op == "SET":
                for assign in body.split(","):
                    lhs, rhs = [p.strip() for p in assign.split("=", 1)]
                    attr = names.get(lhs, lhs)
                    existing[attr] = copy.deepcopy(values[rhs])
            elif op == "REMOVE":
                for raw_attr in body.split(","):
                    attr = names.get(raw_attr.strip(), raw_attr.strip())
                    existing.pop(attr, None)
        return {}

    def transact_write_items(self, TransactItems: list[dict[str, Any]]) -> dict[str, Any]:
        reasons: list[dict[str, str]] = []
        failed = False

        for entry in TransactItems:
            if "Put" not in entry:
                raise ValueError("フェイクは Put トランザクションのみ対応しています")
            put_spec = entry["Put"]
            table = self._table(put_spec["TableName"])
            item = put_spec["Item"]
            pk = item["PK"]["S"]
            sk = item["SK"]["S"]
            existing = table.get((pk, sk))
            ok = self._check_condition(
                existing,
                put_spec.get("ConditionExpression"),
                put_spec.get("ExpressionAttributeValues"),
            )
            if ok:
                reasons.append({"Code": "None"})
            else:
                failed = True
                reasons.append({"Code": "ConditionalCheckFailed"})

        if failed:
            raise FakeClientError(
                "TransactionCanceledException",
                "Transaction cancelled",
                cancellation_reasons=reasons,
            )

        for entry in TransactItems:
            put_spec = entry["Put"]
            table = self._table(put_spec["TableName"])
            item = put_spec["Item"]
            table[(item["PK"]["S"], item["SK"]["S"])] = copy.deepcopy(item)
        return {}

    def query(
        self,
        TableName: str,
        KeyConditionExpression: str,
        ExpressionAttributeValues: dict[str, Any],
        IndexName: str | None = None,
        ScanIndexForward: bool = True,
        ExclusiveStartKey: dict[str, Any] | None = None,
        Limit: int | None = None,
    ) -> dict[str, Any]:
        table = self._table(TableName)
        matched: list[dict[str, Any]] = []

        if IndexName == "GSI1":
            target_gsi1pk = ExpressionAttributeValues[":pk"]["S"]
            for item in table.values():
                if "GSI1PK" in item and "GSI1SK" in item:
                    if item["GSI1PK"]["S"] == target_gsi1pk:
                        matched.append(copy.deepcopy(item))
            matched.sort(
                key=lambda x: x["GSI1SK"]["S"], reverse=not ScanIndexForward
            )
        else:
            target_pk = ExpressionAttributeValues[":pk"]["S"]
            sk_prefix = ExpressionAttributeValues[":sk_prefix"]["S"]
            for item in table.values():
                if item["PK"]["S"] == target_pk and item["SK"]["S"].startswith(sk_prefix):
                    matched.append(copy.deepcopy(item))
            matched.sort(key=lambda x: x["SK"]["S"], reverse=not ScanIndexForward)

        # 実 DynamoDB と同様に、ExclusiveStartKey は直前に読んだアイテムのキーとして扱う
        start = 0
        if ExclusiveStartKey:
            start_pk = ExclusiveStartKey["PK"]["S"]
            start_sk = ExclusiveStartKey["SK"]["S"]
            for idx, item in enumerate(matched):
                if item["PK"]["S"] == start_pk and item["SK"]["S"] == start_sk:
                    start = idx + 1
                    break
            else:
                raise ValueError("ExclusiveStartKey に一致するアイテムがありません")
        size = self.page_size if Limit is None else min(self.page_size, Limit)
        end = start + size
        page = matched[start:end]
        result: dict[str, Any] = {"Items": page}
        if end < len(matched):
            key_names = ("PK", "SK", "GSI1PK", "GSI1SK") if IndexName == "GSI1" else ("PK", "SK")
            result["LastEvaluatedKey"] = {k: copy.deepcopy(page[-1][k]) for k in key_names}
        return result


class InMemorySSMClient:
    """SSM Parameter Store の get_parameter / put_parameter を模倣するフェイク。"""

    def __init__(self, params: dict[str, str] | None = None) -> None:
        self.params = dict(params or {})
        self.call_count = 0
        self.put_calls: list[dict[str, Any]] = []

    def get_parameter(self, Name: str, WithDecryption: bool = False) -> dict[str, Any]:
        self.call_count += 1
        if Name not in self.params:
            raise FakeClientError("ParameterNotFound", f"Parameter {Name} not found")
        return {"Parameter": {"Name": Name, "Value": self.params[Name]}}

    def put_parameter(
        self,
        Name: str,
        Value: str,
        Type: str = "SecureString",
        Overwrite: bool = False,
    ) -> dict[str, Any]:
        if Name in self.params and not Overwrite:
            raise FakeClientError("ParameterAlreadyExists", f"Parameter {Name} already exists")
        self.params[Name] = Value
        self.put_calls.append({"Name": Name, "Value": Value, "Type": Type, "Overwrite": Overwrite})
        return {"Version": len(self.put_calls) + 1}


class _BytesBody:
    """boto3 S3 get_object の StreamingBody 互換ラッパー。"""

    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self, amt: int | None = None) -> bytes:
        if amt is None:
            return self._data
        return self._data[:amt]


class InMemoryS3Client:
    """S3 の主要操作を再現するインメモリフェイク。"""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], dict[str, Any]] = {}

    def put_object(
        self,
        Bucket: str,
        Key: str,
        Body: bytes,
        ContentType: str = "application/octet-stream",
        CacheControl: str = "",
    ) -> dict[str, Any]:
        self.objects[(Bucket, Key)] = {
            "Body": bytes(Body),
            "ContentType": ContentType,
            "CacheControl": CacheControl,
        }
        return {}

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        entry = self.objects.get((Bucket, Key))
        if entry is None:
            raise FakeClientError("NoSuchKey", f"Key {Key} not found")
        return {
            "Body": _BytesBody(entry["Body"]),
            "ContentType": entry["ContentType"],
            "CacheControl": entry["CacheControl"],
        }

    def delete_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        self.objects.pop((Bucket, Key), None)
        return {}

    def list_objects_v2(
        self,
        Bucket: str,
        Prefix: str = "",
        ContinuationToken: str | None = None,
    ) -> dict[str, Any]:
        matched = [
            {
                "Key": k,
                "Size": len(v["Body"]),
            }
            for (b, k), v in sorted(self.objects.items())
            if b == Bucket and k.startswith(Prefix)
        ]
        return {
            "Contents": matched,
            "IsTruncated": False,
        }


class InMemoryCloudFrontClient:
    """CloudFront create_invalidation を記録するインメモリフェイク。"""

    def __init__(self) -> None:
        self.invalidations: list[dict[str, Any]] = []

    def create_invalidation(
        self,
        DistributionId: str,
        InvalidationBatch: dict[str, Any],
    ) -> dict[str, Any]:
        inv_id = f"INV-{len(self.invalidations) + 1:04d}"
        self.invalidations.append(
            {
                "DistributionId": DistributionId,
                "InvalidationBatch": InvalidationBatch,
                "Id": inv_id,
            }
        )
        return {"Invalidation": {"Id": inv_id, "Status": "InProgress"}}


def make_web_event(
    method: str,
    path: str,
    body: dict[str, Any] | str | None = None,
    query: dict[str, str] | None = None,
    sub: str | None = "user-sub-001",
) -> dict[str, Any]:
    """Cognito JWT Authorizer 経由の HTTP API v2.0 イベントを生成する。"""
    event: dict[str, Any] = {
        "rawPath": path,
        "queryStringParameters": query,
        "requestContext": {
            "http": {"method": method},
            "authorizer": {"jwt": {"claims": {"sub": sub}}} if sub else {},
        },
    }
    if body is not None:
        event["body"] = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    return event


def make_agent_event(
    method: str,
    path: str,
    body: dict[str, Any] | str | None = None,
    query: dict[str, str] | None = None,
    agent_name: str = "antigravity",
    allowed_roles: list[str] | None = None,
    allowed_apps: list[str] | None = None,
    deployable_apps: list[str] | None = None,
    headers: dict[str, str] | None = None,
    is_base64_encoded: bool = False,
) -> dict[str, Any]:
    """Lambda Authorizer 経由の HTTP API v2.0 イベントを生成する。"""
    roles = ["shared"] if allowed_roles is None else allowed_roles
    apps = ["ideas"] if allowed_apps is None else allowed_apps
    lambda_ctx: dict[str, Any] = {
        "agent_name": agent_name,
        "allowed_roles": json.dumps(roles),
        "allowed_apps": json.dumps(apps),
    }
    if deployable_apps is not None:
        lambda_ctx["deployable_apps"] = json.dumps(deployable_apps)

    event: dict[str, Any] = {
        "rawPath": path,
        "queryStringParameters": query,
        "headers": headers or {},
        "isBase64Encoded": is_base64_encoded,
        "requestContext": {
            "http": {"method": method},
            "authorizer": {"lambda": lambda_ctx},
        },
    }
    if body is not None:
        event["body"] = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    return event
