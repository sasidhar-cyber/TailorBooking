"""Amazon DynamoDB repository adapter (Boto3) for the 5 TailorBooking tables.

Tables:
  1. Customers    (PK: customer_id)    GSI: email-index
  2. Tailors      (PK: tailor_id)      GSI: email-index, approval_status-index
  3. Orders       (PK: order_id)       GSI: customer_id-created_at-index,
                                            tailor_id-pickup_date-index,
                                            status-appointment_date-index
  4. Feedback     (PK: feedback_id)    GSI: order_id-index, customer_id-created_at-index
  5. Escalations  (PK: escalation_id)  GSI: customer_id-created_at-index, status-created_at-index

No AWS calls happen during import; connections are established only when
DATA_BACKEND=dynamodb is explicitly configured.
"""

from __future__ import annotations

import logging
from typing import Any

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.config import Config
from botocore.exceptions import ClientError

from models.entities import from_dynamo_item, to_dynamo_item, utc_now_iso
from services.repository_base import BaseRepository

logger = logging.getLogger(__name__)

_DEFAULT_BOTO_CONFIG = Config(
    retries={"total_max_attempts": 3, "mode": "adaptive"},
    connect_timeout=5,
    read_timeout=10,
)


def get_dynamodb_table_schemas(table_names: dict[str, str]) -> list[dict[str, Any]]:
    """Return CreateTable parameter definitions for provisioning all 5 tables later."""
    return [
        {
            "TableName": table_names["customers"],
            "BillingMode": "PAY_PER_REQUEST",
            "AttributeDefinitions": [
                {"AttributeName": "customer_id", "AttributeType": "S"},
                {"AttributeName": "email", "AttributeType": "S"},
            ],
            "KeySchema": [{"AttributeName": "customer_id", "KeyType": "HASH"}],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "email-index",
                    "KeySchema": [{"AttributeName": "email", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
        },
        {
            "TableName": table_names["tailors"],
            "BillingMode": "PAY_PER_REQUEST",
            "AttributeDefinitions": [
                {"AttributeName": "tailor_id", "AttributeType": "S"},
                {"AttributeName": "email", "AttributeType": "S"},
                {"AttributeName": "approval_status", "AttributeType": "S"},
            ],
            "KeySchema": [{"AttributeName": "tailor_id", "KeyType": "HASH"}],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "email-index",
                    "KeySchema": [{"AttributeName": "email", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                },
                {
                    "IndexName": "approval_status-index",
                    "KeySchema": [{"AttributeName": "approval_status", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                },
            ],
        },
        {
            "TableName": table_names["orders"],
            "BillingMode": "PAY_PER_REQUEST",
            "AttributeDefinitions": [
                {"AttributeName": "order_id", "AttributeType": "S"},
                {"AttributeName": "customer_id", "AttributeType": "S"},
                {"AttributeName": "tailor_id", "AttributeType": "S"},
                {"AttributeName": "status", "AttributeType": "S"},
                {"AttributeName": "created_at", "AttributeType": "S"},
                {"AttributeName": "pickup_date", "AttributeType": "S"},
                {"AttributeName": "appointment_date", "AttributeType": "S"},
            ],
            "KeySchema": [{"AttributeName": "order_id", "KeyType": "HASH"}],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "customer_id-created_at-index",
                    "KeySchema": [
                        {"AttributeName": "customer_id", "KeyType": "HASH"},
                        {"AttributeName": "created_at", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
                {
                    "IndexName": "tailor_id-pickup_date-index",
                    "KeySchema": [
                        {"AttributeName": "tailor_id", "KeyType": "HASH"},
                        {"AttributeName": "pickup_date", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
                {
                    "IndexName": "status-appointment_date-index",
                    "KeySchema": [
                        {"AttributeName": "status", "KeyType": "HASH"},
                        {"AttributeName": "appointment_date", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
            ],
        },
        {
            "TableName": table_names["feedback"],
            "BillingMode": "PAY_PER_REQUEST",
            "AttributeDefinitions": [
                {"AttributeName": "feedback_id", "AttributeType": "S"},
                {"AttributeName": "order_id", "AttributeType": "S"},
                {"AttributeName": "customer_id", "AttributeType": "S"},
                {"AttributeName": "created_at", "AttributeType": "S"},
            ],
            "KeySchema": [{"AttributeName": "feedback_id", "KeyType": "HASH"}],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "order_id-index",
                    "KeySchema": [{"AttributeName": "order_id", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                },
                {
                    "IndexName": "customer_id-created_at-index",
                    "KeySchema": [
                        {"AttributeName": "customer_id", "KeyType": "HASH"},
                        {"AttributeName": "created_at", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
            ],
        },
        {
            "TableName": table_names["escalations"],
            "BillingMode": "PAY_PER_REQUEST",
            "AttributeDefinitions": [
                {"AttributeName": "escalation_id", "AttributeType": "S"},
                {"AttributeName": "customer_id", "AttributeType": "S"},
                {"AttributeName": "status", "AttributeType": "S"},
                {"AttributeName": "created_at", "AttributeType": "S"},
            ],
            "KeySchema": [{"AttributeName": "escalation_id", "KeyType": "HASH"}],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "customer_id-created_at-index",
                    "KeySchema": [
                        {"AttributeName": "customer_id", "KeyType": "HASH"},
                        {"AttributeName": "created_at", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
                {
                    "IndexName": "status-created_at-index",
                    "KeySchema": [
                        {"AttributeName": "status", "KeyType": "HASH"},
                        {"AttributeName": "created_at", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
            ],
        },
    ]


class DynamoDBRepository(BaseRepository):
    """Production repository adapter backed by Amazon DynamoDB via Boto3."""

    backend_name = "dynamodb"

    def __init__(
        self,
        *,
        region_name: str,
        table_names: dict[str, str],
        endpoint_url: str | None = None,
        dynamodb_resource: Any | None = None,
    ) -> None:
        self.table_names = table_names
        if dynamodb_resource is not None:
            self._resource = dynamodb_resource
        else:
            # Uses the default credential chain (EC2 IAM instance role on AWS)
            kwargs: dict[str, Any] = {
                "region_name": region_name,
                "config": _DEFAULT_BOTO_CONFIG,
            }
            if endpoint_url:
                kwargs["endpoint_url"] = endpoint_url
            self._resource = boto3.resource("dynamodb", **kwargs)

        self._missing_indexes: set[tuple[str, str]] = set()
        self.customers = self._resource.Table(table_names["customers"])
        self.tailors = self._resource.Table(table_names["tailors"])
        self.orders = self._resource.Table(table_names["orders"])
        self.feedback = self._resource.Table(table_names["feedback"])
        self.escalations = self._resource.Table(table_names["escalations"])

    # ---------------- Shared Helpers ----------------
    @staticmethod
    def _scan_all(table: Any, filter_expression: Any | None = None) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        kwargs: dict[str, Any] = {}
        if filter_expression is not None:
            kwargs["FilterExpression"] = filter_expression
        resp = table.scan(**kwargs)
        items.extend(from_dynamo_item(i) for i in resp.get("Items", []) if i)
        while "LastEvaluatedKey" in resp:
            resp = table.scan(ExclusiveStartKey=resp["LastEvaluatedKey"], **kwargs)
            items.extend(from_dynamo_item(i) for i in resp.get("Items", []) if i)
        return items

    @staticmethod
    def _query_all(table: Any, **kwargs: Any) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        resp = table.query(**kwargs)
        items.extend(from_dynamo_item(i) for i in resp.get("Items", []) if i)
        while "LastEvaluatedKey" in resp:
            resp = table.query(ExclusiveStartKey=resp["LastEvaluatedKey"], **kwargs)
            items.extend(from_dynamo_item(i) for i in resp.get("Items", []) if i)
        return items

    def _query_gsi_or_scan(
        self,
        table: Any,
        *,
        table_key: str,
        index_name: str,
        key_condition: Any,
        filter_expression: Any,
        scan_index_forward: bool | None = None,
        limit: int | None = None,
        sort_key: str | None = None,
        sort_reverse: bool = False,
    ) -> list[dict[str, Any]]:
        """Query a GSI when present; fall back to paginated filtered scan if absent.

        Existing AWS tables may have been provisioned with only their partition key
        and without GSIs. Catching missing-index ValidationException avoids needing
        to recreate or alter existing tables, while preserving fast GSI queries when
        indexes exist. All other DynamoDB errors propagate normally.
        """
        cache_key = (table_key, index_name)
        if cache_key not in self._missing_indexes:
            query_kwargs: dict[str, Any] = {
                "IndexName": index_name,
                "KeyConditionExpression": key_condition,
            }
            if scan_index_forward is not None:
                query_kwargs["ScanIndexForward"] = scan_index_forward
            if limit is not None:
                query_kwargs["Limit"] = limit
            try:
                return self._query_all(table, **query_kwargs)
            except ClientError as exc:
                error = exc.response.get("Error", {})
                if (
                    error.get("Code") == "ValidationException"
                    and "index" in error.get("Message", "").lower()
                ):
                    logger.warning(
                        "DynamoDB table '%s' has no GSI '%s'; falling back to filtered scan.",
                        self.table_names.get(table_key, table_key),
                        index_name,
                    )
                    self._missing_indexes.add(cache_key)
                else:
                    raise

        items = self._scan_all(table, filter_expression=filter_expression)
        if sort_key:
            items.sort(key=lambda x: x.get(sort_key, ""), reverse=sort_reverse)
        if limit is not None:
            return items[:limit]
        return items

    @staticmethod
    def _update_item(
        table: Any,
        key: dict[str, str],
        updates: dict[str, Any],
        *,
        touch_updated_at: bool = True,
    ) -> dict[str, Any] | None:
        payload = dict(updates)
        if touch_updated_at:
            payload["updated_at"] = utc_now_iso()

        set_parts: list[str] = []
        remove_parts: list[str] = []
        names: dict[str, str] = {}
        values: dict[str, Any] = {}

        for idx, (attr, val) in enumerate(payload.items()):
            name_token = f"#k{idx}"
            names[name_token] = attr
            if val is None or (isinstance(val, str) and val == "" and attr in {"tailor_id"}):
                remove_parts.append(name_token)
            else:
                val_token = f":v{idx}"
                values[val_token] = to_dynamo_item({attr: val})[attr]
                set_parts.append(f"{name_token} = {val_token}")

        expressions: list[str] = []
        if set_parts:
            expressions.append("SET " + ", ".join(set_parts))
        if remove_parts:
            expressions.append("REMOVE " + ", ".join(remove_parts))
        if not expressions:
            resp = table.get_item(Key=key)
            return from_dynamo_item(resp.get("Item"))

        kwargs: dict[str, Any] = {
            "Key": key,
            "UpdateExpression": " ".join(expressions),
            "ExpressionAttributeNames": names,
            "ReturnValues": "ALL_NEW",
        }
        if values:
            kwargs["ExpressionAttributeValues"] = values

        resp = table.update_item(**kwargs)
        return from_dynamo_item(resp.get("Attributes"))

    # ---------------- Customers ----------------
    def get_customer_by_id(self, customer_id: str) -> dict[str, Any] | None:
        resp = self.customers.get_item(Key={"customer_id": customer_id})
        return from_dynamo_item(resp.get("Item"))

    def get_customer_by_email(self, email: str) -> dict[str, Any] | None:
        normalized = email.strip().lower()
        items = self._query_gsi_or_scan(
            self.customers,
            table_key="customers",
            index_name="email-index",
            key_condition=Key("email").eq(normalized),
            filter_expression=Attr("email").eq(normalized),
            limit=1,
        )
        return items[0] if items else None

    def list_customers(self) -> list[dict[str, Any]]:
        items = self._scan_all(self.customers)
        return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)

    def save_customer(self, customer: dict[str, Any]) -> dict[str, Any]:
        payload = dict(customer)
        payload["email"] = payload["email"].strip().lower()
        self.customers.put_item(Item=to_dynamo_item(payload))
        return payload

    def update_customer(self, customer_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        if "email" in updates and updates["email"]:
            updates = dict(updates)
            updates["email"] = updates["email"].strip().lower()
        return self._update_item(self.customers, {"customer_id": customer_id}, updates)

    # ---------------- Tailors ----------------
    def get_tailor_by_id(self, tailor_id: str) -> dict[str, Any] | None:
        resp = self.tailors.get_item(Key={"tailor_id": tailor_id})
        return from_dynamo_item(resp.get("Item"))

    def get_tailor_by_email(self, email: str) -> dict[str, Any] | None:
        normalized = email.strip().lower()
        items = self._query_gsi_or_scan(
            self.tailors,
            table_key="tailors",
            index_name="email-index",
            key_condition=Key("email").eq(normalized),
            filter_expression=Attr("email").eq(normalized),
            limit=1,
        )
        return items[0] if items else None

    def list_tailors(self, approval_status: str | None = None) -> list[dict[str, Any]]:
        if approval_status:
            items = self._query_gsi_or_scan(
                self.tailors,
                table_key="tailors",
                index_name="approval_status-index",
                key_condition=Key("approval_status").eq(approval_status),
                filter_expression=Attr("approval_status").eq(approval_status),
            )
        else:
            items = self._scan_all(self.tailors)
        return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)

    def save_tailor(self, tailor: dict[str, Any]) -> dict[str, Any]:
        payload = dict(tailor)
        payload["email"] = payload["email"].strip().lower()
        self.tailors.put_item(Item=to_dynamo_item(payload))
        return payload

    def update_tailor(self, tailor_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        return self._update_item(self.tailors, {"tailor_id": tailor_id}, updates)

    # ---------------- Orders ----------------
    def get_order_by_id(self, order_id: str) -> dict[str, Any] | None:
        resp = self.orders.get_item(Key={"order_id": order_id})
        return from_dynamo_item(resp.get("Item"))

    def list_orders(self, status: str | None = None) -> list[dict[str, Any]]:
        if status:
            items = self._query_gsi_or_scan(
                self.orders,
                table_key="orders",
                index_name="status-appointment_date-index",
                key_condition=Key("status").eq(status),
                filter_expression=Attr("status").eq(status),
            )
        else:
            items = self._scan_all(self.orders)
        return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)

    def list_orders_by_customer(self, customer_id: str) -> list[dict[str, Any]]:
        return self._query_gsi_or_scan(
            self.orders,
            table_key="orders",
            index_name="customer_id-created_at-index",
            key_condition=Key("customer_id").eq(customer_id),
            filter_expression=Attr("customer_id").eq(customer_id),
            scan_index_forward=False,
            sort_key="created_at",
            sort_reverse=True,
        )

    def list_orders_by_tailor(self, tailor_id: str) -> list[dict[str, Any]]:
        return self._query_gsi_or_scan(
            self.orders,
            table_key="orders",
            index_name="tailor_id-pickup_date-index",
            key_condition=Key("tailor_id").eq(tailor_id),
            filter_expression=Attr("tailor_id").eq(tailor_id),
            scan_index_forward=True,
            sort_key="pickup_date",
            sort_reverse=False,
        )

    def save_order(self, order: dict[str, Any]) -> dict[str, Any]:
        payload = dict(order)
        # DynamoDB forbids empty string GSI key values; drop unassigned tailor_id
        if payload.get("tailor_id") == "":
            payload.pop("tailor_id", None)
        self.orders.put_item(Item=to_dynamo_item(payload))
        return order

    def update_order(self, order_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        return self._update_item(self.orders, {"order_id": order_id}, updates)

    # ---------------- Feedback ----------------
    def get_feedback_by_id(self, feedback_id: str) -> dict[str, Any] | None:
        resp = self.feedback.get_item(Key={"feedback_id": feedback_id})
        return from_dynamo_item(resp.get("Item"))

    def list_feedback(self) -> list[dict[str, Any]]:
        items = self._scan_all(self.feedback)
        return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)

    def list_feedback_by_customer(self, customer_id: str) -> list[dict[str, Any]]:
        return self._query_gsi_or_scan(
            self.feedback,
            table_key="feedback",
            index_name="customer_id-created_at-index",
            key_condition=Key("customer_id").eq(customer_id),
            filter_expression=Attr("customer_id").eq(customer_id),
            scan_index_forward=False,
            sort_key="created_at",
            sort_reverse=True,
        )

    def list_feedback_by_order(self, order_id: str) -> list[dict[str, Any]]:
        return self._query_gsi_or_scan(
            self.feedback,
            table_key="feedback",
            index_name="order_id-index",
            key_condition=Key("order_id").eq(order_id),
            filter_expression=Attr("order_id").eq(order_id),
            sort_key="created_at",
            sort_reverse=True,
        )

    def save_feedback(self, feedback: dict[str, Any]) -> dict[str, Any]:
        self.feedback.put_item(Item=to_dynamo_item(feedback))
        return feedback

    def update_feedback(self, feedback_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        return self._update_item(
            self.feedback,
            {"feedback_id": feedback_id},
            updates,
            touch_updated_at=False,
        )

    # ---------------- Escalations ----------------
    def get_escalation_by_id(self, escalation_id: str) -> dict[str, Any] | None:
        resp = self.escalations.get_item(Key={"escalation_id": escalation_id})
        return from_dynamo_item(resp.get("Item"))

    def list_escalations(self, status: str | None = None) -> list[dict[str, Any]]:
        if status:
            items = self._query_gsi_or_scan(
                self.escalations,
                table_key="escalations",
                index_name="status-created_at-index",
                key_condition=Key("status").eq(status),
                filter_expression=Attr("status").eq(status),
                scan_index_forward=False,
            )
        else:
            items = self._scan_all(self.escalations)
        return sorted(items, key=lambda x: x.get("created_at", ""), reverse=True)

    def list_escalations_by_customer(self, customer_id: str) -> list[dict[str, Any]]:
        return self._query_gsi_or_scan(
            self.escalations,
            table_key="escalations",
            index_name="customer_id-created_at-index",
            key_condition=Key("customer_id").eq(customer_id),
            filter_expression=Attr("customer_id").eq(customer_id),
            scan_index_forward=False,
            sort_key="created_at",
            sort_reverse=True,
        )

    def save_escalation(self, escalation: dict[str, Any]) -> dict[str, Any]:
        self.escalations.put_item(Item=to_dynamo_item(escalation))
        return escalation

    def update_escalation(
        self, escalation_id: str, updates: dict[str, Any]
    ) -> dict[str, Any] | None:
        return self._update_item(self.escalations, {"escalation_id": escalation_id}, updates)

    # ---------------- Admins ----------------
    # Note: In production AWS deployments, admin records can share the Customers
    # table with a role="admin" attribute or be managed via a dedicated IAM/Cognito
    # identity store. Here we store admin identities inside Customers with role="admin".
    def get_admin_by_email(self, email: str) -> dict[str, Any] | None:
        record = self.get_customer_by_email(email)
        if record and record.get("role") == "admin":
            return record
        return None

    def save_admin(self, admin: dict[str, Any]) -> dict[str, Any]:
        payload = dict(admin)
        payload.setdefault("customer_id", payload.get("admin_id", "ADMIN-001"))
        payload["role"] = "admin"
        return self.save_customer(payload)
