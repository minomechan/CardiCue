# CardiCue Clinic Management System

Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.

This source code is for educational and portfolio use only. Commercial use is strictly prohibited without written permission from the author.

Multi-tenant clinic management platform built with Reflex, SQLModel, and PostgreSQL/SQLite. Handles patient records, appointments, SOAP consultations, vitals, allergies, medication orders, pharmacy inventory, billing, insurance claims, and an on-premise AI assistant — with role-based access control, row-level doctor scoping, tamper-evident audit logging, and GDPR data subject tools.

## Features

- **Patients & Charts:** Demographics, insurance, balance, allergies, consultation history, and audit trail per patient.
- **Appointments:** Physician calendar board, drag-to-reschedule, double-booking prevention, shift-hour enforcement, auto-created draft consultations on check-in.
- **Clinical:** SOAP note templates, vitals entry with BMI calculation and critical-flagging, allergy tracking.
- **Pharmacy & Inventory:** Medication orders with allergy conflict checks, stock deduction on dispense, restock request/receive workflows.
- **Billing:** Service catalog charges, payment recording, patient balances, insurance claim coverage estimation.
- **AI Assistant:** Local Ollama-powered chatbot for live queries (appointments, balances, stock) with role-based data filtering.
- **Administration:** Staff invite codes, password reset, role management (admin/doctor/nurse), dashboard layout customization.
- **Audit & Compliance:** SHA-256 hash-chained audit logs, immutable entries, chain verification, GDPR export/anonymization.
- **Documents:** PDF generation for prescriptions, receipts, patient statements, and medical certificates.
- **Multi-tenancy:** Clinic isolation at the database level; each tenant's data is strictly separated.
- **API:** FastAPI REST endpoints with bearer token authentication for external integrations.

## Tech Stack

- **Framework:** Reflex (Python → React)
- **Database:** SQLModel / SQLAlchemy, SQLite (dev) or PostgreSQL (prod)
- **Migrations:** Alembic
- **AI:** Local Ollama (qwen2.5:3b)
- **PDF:** ReportLab
- **Deploy:** Docker, Docker Compose, Nginx reverse proxy

## Installation

### Development (SQLite)

```bash
# Clone the repository
git clone <your-repo-url>
cd clinic

# Create a virtual environment
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Initialize the database and seed demo data
python -m clinic_app.seed

# Run the development server
reflex run
```

Access the app at `http://localhost:3000`.

### Production (Docker + PostgreSQL)

```bash
# Copy the example production config
cp deploy/rxconfig.example.py rxconfig.py
# Edit rxconfig.py and set DATABASE_URL to your PostgreSQL instance

# Build and start with Docker Compose
docker compose -f docker-compose.yml -f deploy/docker-compose.postgres.yml up -d

# Set required environment variables in a .env file:
# DATABASE_URL, POSTGRES_PASSWORD, SECRET_KEY, SENTRY_DSN (optional)
```

Run database migrations:

```bash
alembic upgrade head
```

Create a new clinic tenant:

```bash
python -m scripts.create_clinic --code northside --name "Northside Clinic" --admin ns_admin
```

## Usage

### First Login
Use the default admin credentials (`admin` / `admin123`) after seeding. Change the password immediately.

### Onboard Staff
1. Generate a one-time invite code from the Users page (admin only).
2. Share the code with the new staff member.
3. They sign up at `/signup?code=<invite-code>` and their role is pre-assigned.

### AI Assistant
Click the chat icon in the bottom-right. Ask questions like:
- "appointments today"
- "balance of P001"
- "open medications for P001"

The assistant respects role permissions and runs entirely on-premise.

### Backup & Restore
```bash
# One-time backup
python -m scripts.backup --once

# Restore (target should be empty or scratch DB)
python -m scripts.restore backups/clinic-XXXX.sqlite --target sqlite:///restored.db

# Verify audit chain integrity
python -m scripts.verify_audit
```

## Project Structure

```
clinic/
├── clinic_app/          # Main application package
│   ├── clinic_app.py    # App entry, routing, middleware
│   ├── models.py        # SQLModel database schema
│   ├── tenancy.py       # Multi-tenant clinic isolation
│   ├── scope.py         # Row-level doctor scoping
│   ├── spec.py          # Declarative CRUD module config
│   ├── lookups.py       # Cached reference data
│   ├── states/          # Reflex state classes (auth, billing, clinical, etc.)
│   ├── components/      # UI components (layout, chatbot, crud views)
│   ├── pages/           # Route pages (dashboard, auth, signup)
│   ├── api.py           # FastAPI REST endpoints
│   ├── documents.py     # PDF generation (ReportLab)
│   ├── assistant.py     # AI assistant rules engine
│   ├── audit_integrity.py # Tamper-evident audit hash chain
│   ├── seed.py          # Database bootstrap & demo data
│   ├── rollover.py      # Auto No-Show background task
│   ├── privacy.py       # GDPR export/anonymization
│   ├── utils.py         # Validation, formatting, password hashing
│   └── ...
├── scripts/             # Admin operations (backup, restore, DSAR, etc.)
├── deploy/              # Docker Compose, Nginx, requirements
├── migrations/          # Alembic migration versions
├── tests/               # Automated test suite
├── rxconfig.py          # Reflex configuration
├── alembic.ini          # Alembic configuration
└── Dockerfile           # Container image definition
```

## Testing

```bash
# Install test dependencies
pip install pytest pytest-asyncio

# Run the test suite
pytest tests/
```

## Contributing

This is a portfolio project and is not accepting external contributions. Forking or redistributing this code for any purpose requires written permission from the author.

## License

All rights reserved. This project is for educational and portfolio use only. Commercial use is strictly prohibited without written permission from the author.

Do not fork, modify, or redistribute this code for commercial purposes.

## Support

For issues or feature requests, contact the repository owner directly.

---
© 2026 Frances Angelica V. Tomales. All rights reserved.