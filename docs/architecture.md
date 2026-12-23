# TailorBooking — System Architecture (Phase 1)

## 1. Overview

TailorBooking is a modular, cloud-ready Flask web application designed for seamless local development (without AWS credentials) and clean transition to AWS infrastructure (**Amazon EC2**, **Gunicorn**, **Amazon DynamoDB**, **Amazon SNS**, and **AWS IAM**).

```mermaid
flowchart LR
    Browser["Customer / Tailor / Admin Browser"] --> Nginx["Nginx / Reverse Proxy (EC2)"]
    Nginx --> Gunicorn["Gunicorn WSGI Server"]
    Gunicorn --> Flask["Flask App Factory (app.py)"]
    Flask --> BP["Blueprints: main, auth, customer, tailor, admin"]
    BP --> Repo["Repository Adapter Layer (data_service.py)"]
    BP --> Notify["Notification Service (notification_service.py)"]
    Repo -- "DATA_BACKEND=local" --> Local["LocalRepository (Memory / JSON)"]
    Repo -- "DATA_BACKEND=dynamodb" --> DDB["Amazon DynamoDB (5 Tables + GSIs)"]
    Notify -- "SNS_ENABLED=false" --> MockSNS["Local Notification Log"]
    Notify -- "SNS_ENABLED=true" --> SNS["Amazon SNS Topic (Email)"]
```

---

## 2. Layered Application Design

| Layer | Directory / File | Responsibility |
| --- | --- | --- |
| Presentation | `templates/`, `static/` | Responsive Bootstrap 5 UI (Navy/White/Gold), Jinja2 templates, custom CSS/JS |
| Routing | `routes/` | Flask Blueprints for `main`, `auth`, `customer`, `tailor`, and `admin` |
| Security & Auth | `services/auth_service.py`, `app.py` | Werkzeug `scrypt` hashing, CSRF protection (`Flask-WTF`), RBAC decorators, HTTP security headers |
| Domain Models | `models/constants.py`, `models/entities.py` | Enums, service catalog, measurement schema, dataclasses, DynamoDB `Decimal` conversion |
| Persistence | `services/repository_base.py`, `local_repository.py`, `dynamodb_repository.py` | Repository pattern allowing zero-change swap between local dev and DynamoDB |
| Messaging | `services/notification_service.py` | Booking confirmation emails via Amazon SNS with safe local capture |
| Configuration | `config.py`, `.env.example` | Environment-driven secrets, cookie hardening, backend selection |

---

## 3. DynamoDB Schema & Access Patterns

All five tables use `PAY_PER_REQUEST` (on-demand) billing for cost efficiency in academic and variable-traffic cloud deployments. Schema definitions are provided in `services/dynamodb_repository.get_dynamodb_table_schemas()`.

### 3.1 `Customers`
- **Primary Key**: `customer_id` (String, HASH)
- **GSI**: `email-index` — PK: `email` (S)
- **Access Patterns**:
  - Lookup customer profile by ID (`GetItem`)
  - Login & duplicate registration check by email (`Query` on `email-index`)
  - Admin customer listing (`Scan`)

### 3.2 `Tailors`
- **Primary Key**: `tailor_id` (String, HASH)
- **GSIs**:
  - `email-index` — PK: `email` (S)
  - `approval_status-index` — PK: `approval_status` (S)
- **Access Patterns**:
  - Authenticate tailor by email (`Query` on `email-index`)
  - Filter pending/approved/rejected tailors for admin approval queue (`Query` on `approval_status-index`)
  - Retrieve tailor details & increment completed order count (`GetItem` / `UpdateItem`)

### 3.3 `Orders`
- **Primary Key**: `order_id` (String, HASH)
- **GSIs**:
  - `customer_id-created_at-index` — PK: `customer_id` (S), SK: `created_at` (S)
  - `tailor_id-pickup_date-index` — PK: `tailor_id` (S), SK: `pickup_date` (S)
  - `status-appointment_date-index` — PK: `status` (S), SK: `appointment_date` (S)
- **Access Patterns**:
  - Customer order history sorted newest-first (`Query` on `customer_id-created_at-index`, `ScanIndexForward=False`)
  - Tailor assigned orders & pickup schedule (`Query` on `tailor_id-pickup_date-index`)
  - Admin queue filtered by booking status & appointment date (`Query` on `status-appointment_date-index`)
  - Single-order tracking view (`GetItem`)

> **DynamoDB Sparse Index Note**: Unassigned orders omit `tailor_id` before `put_item` / remove it on `update_item` because DynamoDB rejects empty strings in indexed key attributes.

### 3.4 `Feedback`
- **Primary Key**: `feedback_id` (String, HASH)
- **GSIs**:
  - `order_id-index` — PK: `order_id` (S)
  - `customer_id-created_at-index` — PK: `customer_id` (S), SK: `created_at` (S)
- **Access Patterns**:
  - Reviews attached to an order detail page (`Query` on `order_id-index`)
  - Customer review history (`Query` on `customer_id-created_at-index`)
  - Admin review moderation & responses (`Scan` / `UpdateItem`)

### 3.5 `Escalations`
- **Primary Key**: `escalation_id` (String, HASH)
- **GSIs**:
  - `customer_id-created_at-index` — PK: `customer_id` (S), SK: `created_at` (S)
  - `status-created_at-index` — PK: `status` (S), SK: `created_at` (S)
- **Access Patterns**:
  - Customer ticket history (`Query` on `customer_id-created_at-index`)
  - Admin escalation queue filtered by ticket status (`Query` on `status-created_at-index`)

---

## 4. Amazon SNS Notification Flow

1. Customer submits the booking form (`/customer/book`).
2. Server validates service, dates (appointment >= today, delivery >= pickup), and address.
3. Order record is persisted via the active repository adapter.
4. `NotificationService.send_booking_confirmation(order)` composes a structured message containing:
   - Order ID
   - Service type & category
   - Appointment date & time slot
   - Pickup date, delivery date, and pickup address
   - Estimated price and status
5. When `SNS_ENABLED=true` and `SNS_TOPIC_ARN` is configured, Boto3 calls `sns.publish(...)` with `order_id` and `event_type=BOOKING_CONFIRMED` message attributes.
6. When `SNS_ENABLED=false` (local mode), the notification is recorded in `app.extensions["notifications"].sent_log` and logged via Flask's logger so booking creation always works offline.

> See [sns_notifications.md](sns_notifications.md) for the full `TailorBookingConfirmations` + recipient-isolated private SNS topic architecture, subscription confirmation flow, least-privilege IAM policy, and sandbox/production requirements.

---

## 5. Security Controls

- **Password Storage**: Werkzeug `scrypt` salted hashes (`services/auth_service.py`).
- **CSRF Protection**: Enabled globally via `Flask-WTF` (`CSRFProtect`) across all state-changing `POST` forms.
- **Role-Based Access Control**: `@role_required(...)` enforces strict separation between `customer`, `tailor`, and `admin` blueprints; unauthorized role access returns HTTP `403`.
- **Tailor Approval Gate**: Newly registered tailors start with `approval_status="pending"` and receive HTTP `403` on login until explicitly approved by an administrator.
- **Session & Cookie Security**: `HttpOnly` enabled, `SameSite=Lax` (dev) / `Strict` (prod), `SESSION_COOKIE_SECURE=true` in production, session cleared on login/logout.
- **Secrets Hygiene**: `SECRET_KEY`, admin email, and seed passwords come exclusively from environment variables; production refuses to boot without `SECRET_KEY`.
- **Security Headers**: `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, and `Referrer-Policy: strict-origin-when-cross-origin`.
- **Redirect Safety**: Login `next` redirects are validated with `is_safe_url()` to prevent open redirects.

---

## 6. Future AWS Deployment Plan (Phase 2)

- **Compute**: EC2 (Amazon Linux / Ubuntu) running Gunicorn behind Nginx with TLS.
- **Health Check**: Configure load balancer / monitor target on `GET /health`.
- **IAM Role**: Attach an instance profile granting only:
  - `dynamodb:GetItem`, `PutItem`, `UpdateItem`, `Query`, `Scan` on `TailorBooking_*` tables and their `/index/*` ARNs.
  - `sns:Publish` on the specific `TailorBookingAlerts` topic ARN.
- **Zero Static Credentials**: Use EC2 IAM Role metadata rather than storing AWS access keys on disk or in `.env`.
