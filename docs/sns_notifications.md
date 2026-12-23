# TailorBooking — Amazon SNS Booking Notification Architecture

## 1. Overview & Privacy Design

TailorBooking uses **Amazon SNS** in region **`ap-south-1`** via the EC2 IAM instance role (zero static AWS credentials in code or `.env`).

### Why a Shared Customer Topic Is Unsafe
A single standard SNS topic broadcasts every published message to **all** confirmed subscribers. Subscribing multiple customers or tailors to the same topic would expose private booking details (addresses, order IDs, garments, emails) across accounts.

### Dual-Topic Recipient-Isolated Architecture
1. **Required Admin Standard Topic — `TailorBookingConfirmations`** (`SNS_TOPIC_ARN`):
   - Strictly **admin-only** (operations, new bookings, cancellations, feedback, escalations, HTTP 500 alerts).
   - Never subscribe customer or tailor email addresses to this shared topic.
2. **Recipient-Isolated Private Topics** (enabled when `SNS_RECIPIENT_ISOLATION_ENABLED=true`):
   - Each customer or tailor gets a dedicated standard SNS topic with a **non-PII SHA-256 hashed name**:
     - Customer: `TailorBooking_customer_<16-hex-digest>`
     - Tailor: `TailorBooking_tailor_<16-hex-digest>`
   - Email addresses are **never** embedded in topic names or ARNs.
   - Before every publish, `NotificationService.ensure_recipient_subscription()`:
     1. Calls `sns.create_topic(...)` (idempotent in AWS SNS).
     2. Verifies the topic ARN is **not** the shared `TailorBookingConfirmations` ARN.
     3. Lists all active subscriptions via paginated `sns.list_subscriptions_by_topic(...)`.
     4. **Fails closed** (`status="blocked_privacy_violation"`) if any unexpected email or non-email subscriber exists.
     5. If unsubscribed, calls `sns.subscribe(Protocol="email", Endpoint=<recipient>)` once and returns `status="pending_confirmation"`.
     6. Publishes **only** when the single matching email subscription is `Confirmed`.

```mermaid
flowchart TD
    Event["Booking / Tailor / Admin Event"] --> Router["NotificationService"]
    Router -- "role = admin" --> AdminTopic["SNS Topic: TailorBookingConfirmations (Admin Only)"]
    Router -- "role = customer / tailor (isolation enabled)" --> IsoCheck["Verify Single Confirmed Subscriber"]
    IsoCheck -- "Pending / Unsubscribed" --> Sub["sns.subscribe(Protocol=email) -> AWS Double Opt-In"]
    IsoCheck -- "Unexpected Subscriber" --> Block["FAIL CLOSED: blocked_privacy_violation"]
    IsoCheck -- "Single Confirmed Match" --> PrivTopic["Private Topic: TailorBooking_<role>_<hash16>"]
```

---

## 2. Notification Events & Email Content

### Customer Notifications
- Booking created (`BOOKING_CONFIRMED`): Order ID, service type, category, appointment date & time slot, pickup/delivery dates, fabric & fabric source, pickup address, estimated price, status, and progress.
- Order status / progress / combined schedule changes (`ORDER_CONFIRMED`, `ORDER_ASSIGNED`, `ORDER_REASSIGNED`, `ORDER_STITCHING_STARTED`, `ORDER_PROGRESS_UPDATED`, `ORDER_READY_FOR_FITTING`, `ORDER_READY_FOR_DELIVERY`, `ORDER_COMPLETED`, `ORDER_CANCELLED`, `ORDER_DETAILS_UPDATED`).
- Registration, measurements update, feedback response, and escalation updates.

### Tailor Notifications
- Order assigned (`TAILOR_ORDER_ASSIGNED`), reassigned (`TAILOR_ORDER_REASSIGNED`), unassigned (`TAILOR_ORDER_UNASSIGNED`).
- Booking schedule/fabric/detail updates by customer or admin (`TAILOR_BOOKING_UPDATED`).
- Order cancellation (`TAILOR_ORDER_CANCELLED`) and major admin updates (`TAILOR_ORDER_UPDATED`).
- Customer measurements updated for active assigned orders (`TAILOR_MEASUREMENTS_UPDATED`).
- Application approval/rejection (`TAILOR_APPROVED`, `TAILOR_REJECTED`).
- Acting tailors are never self-notified about their own updates.

### Admin Notifications (`TailorBookingConfirmations`)
- New customer registration, new tailor application, new booking, status/progress changes, cancellations, booking updates, new feedback, new escalations, and sanitized HTTP 500 alerts (`request.endpoint` only — never raw arbitrary paths).

### HTML & Plain-Text Email Templates
`services/email_templates.py` produces both:
- **Plain-text body** (cleanly formatted table + bullet notes) — delivered by standard Amazon SNS `Protocol="email"`.
- **TailorBooking-branded HTML body** (Navy/Ivory/Bronze atelier styling, every dynamic value escaped via `html.escape`) — generated and tested alongside plain text so styled HTML delivery works immediately if Amazon SES is enabled later.

> **Important SNS Protocol Note**: Standard Amazon SNS `email` subscriptions render **plain text only** (not HTML). Branded HTML rendering requires a direct email transport such as Amazon SES.

---

## 3. Customer & Tailor Subscription Confirmation Flow

1. When `SNS_RECIPIENT_ISOLATION_ENABLED=true`, the first notification for an unsubscribed recipient creates their isolated topic and requests `sns.subscribe(Protocol="email", Endpoint=<email>)`.
2. AWS sends a **"Confirm subscription"** email to that recipient.
3. While unconfirmed, TailorBooking returns `status="pending_confirmation"` — it does **not** falsely claim the booking email was sent, does **not** send duplicate confirmation requests, and does **not** suppress retries in the dedupe cache.
4. Once the recipient clicks the AWS confirmation link, all subsequent notifications deliver directly to their private topic.

---

## 4. Environment Configuration

Copy values from `.env.example` (never commit real `.env` files, emails, or production ARNs):

```env
AWS_REGION=ap-south-1
SNS_ENABLED=true
SNS_CONFIRMATIONS_TOPIC_NAME=TailorBookingConfirmations
SNS_TOPIC_ARN=arn:aws:sns:ap-south-1:<AWS_ACCOUNT_ID>:TailorBookingConfirmations
SNS_RECIPIENT_ISOLATION_ENABLED=false
SNS_RECIPIENT_TOPIC_PREFIX=TailorBooking_
```

Keep `SNS_RECIPIENT_ISOLATION_ENABLED=false` until the EC2 IAM role has the additional permissions below.

---

## 5. Least-Privilege IAM Policy (EC2 Instance Role)

Attach to `TailorBookingEC2Role` (zero static access keys):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AdminConfirmationsTopicPublish",
      "Effect": "Allow",
      "Action": "sns:Publish",
      "Resource": "arn:aws:sns:ap-south-1:<AWS_ACCOUNT_ID>:TailorBookingConfirmations"
    },
    {
      "Sid": "RecipientIsolatedTopics",
      "Effect": "Allow",
      "Action": [
        "sns:CreateTopic",
        "sns:TagResource",
        "sns:ListSubscriptionsByTopic",
        "sns:Subscribe",
        "sns:Publish"
      ],
      "Resource": "arn:aws:sns:ap-south-1:<AWS_ACCOUNT_ID>:TailorBooking_*"
    }
  ]
}
```

### Manual AWS CLI Setup (Reference Only — Not Executed Automatically)

```bash
# 1. Create the required standard topic (if not already created)
aws sns create-topic --region ap-south-1 --name TailorBookingConfirmations

# 2. Subscribe ONLY the admin email to the shared confirmations topic
aws sns subscribe --region ap-south-1 \
  --topic-arn arn:aws:sns:ap-south-1:<AWS_ACCOUNT_ID>:TailorBookingConfirmations \
  --protocol email \
  --notification-endpoint <ADMIN_EMAIL>
```

---

## 6. Sandbox Restrictions & Production Access Requirements

- **Amazon SNS**:
  - SNS does **not** have an email sandbox like Amazon SES, **but**:
    - Every recipient must explicitly click the AWS **double opt-in** confirmation link before any email is delivered.
    - SNS `email` protocol sends **plain text only** (HTML requires SES/SMTP).
    - Default AWS account limits apply (100,000 topics/region, monthly email spend & publish rate quotas). Monitor via Amazon CloudWatch / Service Quotas.
- **Recommended Production Upgrade — Amazon SES**:
  - For transactional HTML emails without per-user SNS subscription clicks:
    1. Verify a sender domain/email in Amazon SES (`ap-south-1`).
    2. Request **SES Production Access** to exit the **SES Sandbox** (sandbox only sends to pre-verified email addresses).
    3. Grant `ses:SendEmail` / `ses:SendRawEmail` to `TailorBookingEC2Role`.

---

## 7. Failure Handling, Deduplication & Privacy Controls

- **Post-DB dispatch**: Notifications run strictly **after** successful repository writes; failed bookings never trigger emails.
- **Failure isolation**: `ClientError` / `BotoCoreError` / unexpected exceptions never break customer bookings or order updates.
- **Retry-safe deduplication**: SHA-256 hashed dedupe keys are marked **only** after successful send (`sent` or `simulated`), so failed publishes and `pending_confirmation` events remain retryable.
- **Bounded memory**: `sent_log` uses `collections.deque(maxlen=500)`.
- **Safe logging**: Logs record event type, role, delivery scope, order ID, and exception type — never credentials or raw stack traces.

---

## 8. Testing & Deployment Checklist

Run locally before deploying:

```bash
.venv/bin/python -m compileall -q app.py config.py models routes services tests
.venv/bin/pytest -v tests
git diff --check
```

Deployment steps (manual approval required):
1. Create/confirm the `TailorBookingConfirmations` topic and admin email subscription.
2. Update `TailorBookingEC2Role` with the least-privilege IAM policy above if enabling `SNS_RECIPIENT_ISOLATION_ENABLED=true`.
3. Deploy the approved Git commit to `/home/ubuntu/TailorBooking` without overwriting `.env` or DynamoDB.
4. Set `SNS_RECIPIENT_ISOLATION_ENABLED=true` only after IAM verification, restart `tailorbooking.service`, and verify real confirmation emails using test accounts you own.
