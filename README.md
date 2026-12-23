# TailorBooking

**Cloud-Based Tailoring Appointment, Order Management, and Delivery Scheduling System Using Flask and AWS.**

TailorBooking is a modern, responsive SaaS-style tailoring platform built with **Flask Blueprints**, **Bootstrap 5**, **Boto3**, **Amazon DynamoDB** (with a zero-AWS local development adapter), and **Amazon SNS** notification readiness.

---

## Key Features

### Customer Portal
- Registration & secure login (`scrypt` password hashing via Werkzeug)
- Profile management & default pickup address
- Digital body measurements (13 fields in inches or cm, plus fit notes)
- Interactive booking for stitching and alteration services with live price/turnaround preview
- Appointment date/slot, pickup date, and delivery date scheduling
- Order history filtering & real-time visual progress timeline with measurement snapshot
- Feedback submission (1–5 stars) & complaint/escalation tracking

### Tailor Workbench
- Secure login gated by administrator approval status
- KPI overview (active, in progress, ready for delivery, total completed)
- View assigned orders & full customer body measurements
- Update stitching progress percentage with milestone presets & status notes
- Dedicated pickup and delivery schedule views

### Administrator Console
- System overview KPIs (customers, approved/pending tailors, bookings, estimated revenue, escalations, average rating)
- Customer directory with measurement readiness and order volume
- Approve/reject tailor registrations and edit tailor profiles
- View/filter bookings and assign orders to approved tailors
- Manage customer feedback with official atelier responses
- Manage complaints/escalations (status, priority, resolution notes)

---

## Project Structure

```text
TailorBooking/
├── app.py                     # Flask application factory & WSGI entry point
├── config.py                  # Development, Testing, and Production configs
├── requirements.txt           # Compatible pinned dependencies
├── .env.example               # Environment template (no secrets committed)
├── models/
│   ├── constants.py           # Roles, statuses, service catalog, measurement fields
│   └── entities.py            # Dataclasses & DynamoDB serialization helpers
├── services/
│   ├── auth_service.py        # Password hashing, RBAC decorators, validation
│   ├── repository_base.py     # Abstract persistence contract
│   ├── local_repository.py    # Thread-safe local adapter (in-memory / JSON file)
│   ├── dynamodb_repository.py # Boto3 DynamoDB adapter for 5 tables + GSIs
│   ├── data_service.py        # Repository factory
│   ├── notification_service.py# Amazon SNS service with local mock mode
│   └── seed_data.py           # Development sample data seeder
├── routes/
│   ├── main.py                # Landing page & /health endpoint
│   ├── auth.py                # Login, customer/tailor registration, logout
│   ├── customer.py            # Customer blueprint
│   ├── tailor.py              # Tailor blueprint
│   └── admin.py               # Admin blueprint
├── templates/                 # Responsive Bootstrap 5 Jinja2 templates
├── static/                    # Custom navy/white/gold CSS, JS, and SVG logo
├── tests/
│   └── test_app.py            # Pytest suite (auth, RBAC, CSRF, workflows, AWS mocks)
└── docs/
    └── architecture.md        # System architecture, DynamoDB schema & AWS deployment guide
```

---

## Local Setup & Execution (No AWS Required)

### 1. Activate the virtual environment
```bash
cd ~/TailorBooking
source .venv/bin/activate
```

### 2. Install dependencies
```bash
pip install -r requirements.txt
```

### 3. Configure environment variables
Copy `.env.example` to `.env` and set your local secret key and demo passwords:
```bash
cp .env.example .env
```
Example local `.env` values (never commit `.env` to Git):
```env
FLASK_ENV=development
SECRET_KEY=replace-with-a-random-hex-secret
DATA_BACKEND=local
ENABLE_SEED_DATA=true
SNS_ENABLED=false
ADMIN_EMAIL=admin@tailorbooking.local
SEED_ADMIN_PASSWORD=your-local-admin-password
SEED_TAILOR_PASSWORD=your-local-tailor-password
SEED_CUSTOMER_PASSWORD=your-local-customer-password
```

> If `SEED_*_PASSWORD` variables are omitted in development mode, random ephemeral passwords are generated at startup. Setting them in `.env` allows convenient repeatable local logins.

### 4. Seeded Development Accounts
When `ENABLE_SEED_DATA=true` in local mode, the following sample accounts are created using your `.env` passwords:
- **Customer**: `aarav.mehta@example.com` (and `priya.nair@example.com`)
- **Approved Tailor**: `vikram.tailor@example.com` (and `meera.tailor@example.com`)
- **Pending Tailor** (awaiting admin approval): `rohan.tailor@example.com`
- **Administrator**: value of `ADMIN_EMAIL` (default `admin@tailorbooking.local`)

### 5. Run the application locally
```bash
source .venv/bin/activate
python app.py
```
Open **http://127.0.0.1:5000** in your browser.

For WSGI production-style execution with Gunicorn:
```bash
gunicorn -w 2 -b 127.0.0.1:5000 "app:app"
```

---

## Running Tests

```bash
source .venv/bin/activate
pytest -v
```

---

## Enabling AWS Services (Phase 2 Deployment)

1. Provision the five DynamoDB tables defined in `services/dynamodb_repository.py`:
   - `Customers` (`customer_id`)
   - `Tailors` (`tailor_id`)
   - `Orders` (`order_id`)
   - `Feedback` (`feedback_id`)
   - `Escalations` (`escalation_id`)
2. Create an Amazon SNS topic with email subscriptions.
3. Attach a least-privilege IAM role to your EC2 instance (no hardcoded AWS keys).
4. Set `FLASK_ENV=production`, `DATA_BACKEND=dynamodb`, `SNS_ENABLED=true`, `SNS_TOPIC_ARN=...`, and a strong `SECRET_KEY`.

See [docs/architecture.md](docs/architecture.md) for full schema and deployment details.
