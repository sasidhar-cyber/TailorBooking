"""Amazon SNS notification service with safe local development mode."""

from __future__ import annotations

from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from flask import Flask, current_app

from models.entities import utc_now_iso

_SNS_BOTO_CONFIG = Config(
    retries={"total_max_attempts": 3, "mode": "adaptive"},
    connect_timeout=5,
    read_timeout=10,
)


class NotificationService:
    """Publishes booking confirmation emails via Amazon SNS.

    When SNS_ENABLED is False (default locally), notifications are captured
    in memory and logged cleanly without requiring AWS credentials.
    """

    def __init__(
        self,
        *,
        enabled: bool = False,
        topic_arn: str | None = None,
        region_name: str = "ap-south-1",
        sns_client: Any | None = None,
        logger: Any | None = None,
    ) -> None:
        self.enabled = enabled
        self.topic_arn = topic_arn
        self.region_name = region_name
        self._logger = logger
        self._sns_client = sns_client
        self.sent_log: list[dict[str, Any]] = []

    def _get_client(self) -> Any:
        if self._sns_client is None:
            # Uses the default credential chain (EC2 IAM instance role on AWS)
            self._sns_client = boto3.client(
                "sns",
                region_name=self.region_name,
                config=_SNS_BOTO_CONFIG,
            )
        return self._sns_client

    def build_booking_message(self, order: dict[str, Any]) -> tuple[str, str]:
        """Compose subject and plain-text body for a booking confirmation."""
        subject = f"TailorBooking Confirmation - Order {order['order_id']}"
        body = (
            f"Hello {order.get('customer_name', 'Valued Customer')},\n\n"
            "Thank you for booking with TailorBooking. Your tailoring appointment "
            "has been registered successfully.\n\n"
            f"Order ID:         {order['order_id']}\n"
            f"Service Type:     {order.get('service_type', 'Custom Tailoring')}\n"
            f"Category:         {order.get('service_category', 'Stitching')}\n"
            f"Fabric Source:    {order.get('fabric_source', 'Customer Provided')}\n"
            f"Fabric Type:      {order.get('fabric_type', 'Not specified')}\n"
            f"Fabric Colour:    {order.get('fabric_color') or 'Not specified'}\n"
            f"Garment Quantity: {order.get('garment_quantity', 1)}\n"
            f"Design Notes:     {order.get('design_preferences') or 'None'}\n"
            f"Appointment Date: {order.get('appointment_date', 'TBD')} "
            f"({order.get('appointment_slot', 'Standard Slot')})\n"
            f"Pickup Date:      {order.get('pickup_date', 'TBD')}\n"
            f"Delivery Date:    {order.get('delivery_date', 'TBD')}\n"
            f"Pickup Address:   {order.get('pickup_address', 'On file')}\n"
            f"Estimated Price:  INR {order.get('estimated_price', 0):,.2f}\n"
            f"Current Status:   {order.get('status', 'Pending')}\n\n"
            "You can track stitching progress anytime inside your customer dashboard.\n\n"
            "Warm regards,\n"
            "The TailorBooking Atelier Team"
        )
        return subject, body

    def send_booking_confirmation(self, order: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a booking confirmation through SNS or local simulated log."""
        subject, message = self.build_booking_message(order)
        record: dict[str, Any] = {
            "order_id": order["order_id"],
            "recipient": order.get("customer_email", ""),
            "subject": subject,
            "message": message,
            "timestamp": utc_now_iso(),
            "channel": "local_mock",
            "status": "simulated",
        }

        if not self.enabled or not self.topic_arn:
            self.sent_log.append(record)
            if self._logger:
                self._logger.info(
                    "[SNS MOCK] Booking confirmation queued for order=%s recipient=%s",
                    order["order_id"],
                    record["recipient"],
                )
            return record

        try:
            response = self._get_client().publish(
                TopicArn=self.topic_arn,
                Subject=subject[:100],
                Message=message,
                MessageAttributes={
                    "order_id": {"DataType": "String", "StringValue": order["order_id"]},
                    "event_type": {"DataType": "String", "StringValue": "BOOKING_CONFIRMED"},
                },
            )
            record["channel"] = "aws_sns"
            record["status"] = "sent"
            record["message_id"] = response.get("MessageId", "")
            self.sent_log.append(record)
            if self._logger:
                self._logger.info(
                    "[SNS] Published booking confirmation order=%s message_id=%s",
                    order["order_id"],
                    record["message_id"],
                )
        except (BotoCoreError, ClientError) as exc:
            record["channel"] = "aws_sns"
            record["status"] = "failed"
            record["error"] = str(exc)
            self.sent_log.append(record)
            if self._logger:
                self._logger.error(
                    "[SNS ERROR] Failed to publish confirmation for order=%s: %s",
                    order["order_id"],
                    exc,
                )
        return record


def init_notification_service(app: Flask) -> NotificationService:
    service = NotificationService(
        enabled=bool(app.config.get("SNS_ENABLED", False)),
        topic_arn=app.config.get("SNS_TOPIC_ARN"),
        region_name=app.config.get("AWS_REGION", "ap-south-1"),
        logger=app.logger,
    )
    app.extensions["notifications"] = service
    return service


def get_notification_service() -> NotificationService:
    return current_app.extensions["notifications"]
