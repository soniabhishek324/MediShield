# MediShield Document Intake MVP

MediShield is a local, runnable demo of an insurance-document intake workflow. It lets policyholders create claims and submit documents, then automatically extracts patient identity and service dates to link a document to the appropriate claim. Claim staff can view the policy-to-claim hierarchy, search cases, inspect the agent/tool trace, and communicate with policyholders.

This project is a development MVP. It is not approved for production use or for real protected health information (PHI).

## What the application does

- Authenticates normal users, claim officers, supervisors, and system administrators.
- Creates unique claims under a user's policy with service dates and a claim reason.
- Accepts PDF, PNG, JPG, JPEG, and TXT documents up to 10 MB.
- Reads embedded PDF text with PyMuPDF and reads scanned PDFs/images with local EasyOCR.
- Extracts service dates and patient name before automatic claim matching.
- Rejects exact duplicate files using a SHA-256 hash.
- Rejects automatic uploads when the detected patient does not match the logged-in policyholder.
- Links a matching document to the narrowest claim window containing the detected service dates.
- Offers a no-match workflow: create a new claim or explicitly attach the document to an existing claim number.
- Shows a blocking analysis loader while OCR and matching run, plus in-app popup errors.
- Records documents, claims, messages, assignments, and audit events in SQLite.

## Project layout

```text
medishield_app/
  main.py          FastAPI routes, authentication, authorization, upload logic
  store.py         SQLite schema and persistence helpers
  workflow.py      Classification, patient/date extraction, workflow trace
  extraction.py    PyMuPDF and EasyOCR extraction adapters
  security.py      Password hashing and signed bearer tokens
  web/
    index.html     UI markup, styles, and base application behavior
    claims_ui.js   Claim intake, attachment, loading, and popup behavior
.medishield/
  medishield.db    Local SQLite database, created at runtime
```

## Prerequisites

- Windows, macOS, or Linux
- Python 3.11+ (the current workspace uses Python 3.13)
- Internet access on the first scanned-document upload so EasyOCR can download its local model files

OCR runs locally after the model is cached. The application does not send the uploaded document to an external OCR service.

## Install and run

From the project folder:

```powershell
python -m pip install -r requirements.txt
python -m uvicorn medishield_app.main:app --host 127.0.0.1 --port 8000
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in a browser.

For development auto-reload, use:

```powershell
python -m uvicorn medishield_app.main:app --host 127.0.0.1 --port 8000 --reload
```

## Demo accounts

These local identities are seeded when the database is first created. They are development-only accounts.

| User | Role | Email | Password |
| --- | --- | --- | --- |
| Jordan Taylor | Normal user | `member@medishield.demo` | `Member123!` |
| Abhishek Soni | Normal user | `abhishek.soni@medishield.demo` | `Abhishek123!` |
| Swati Soni | Normal user | `swati.soni@medishield.demo` | `Swati123!` |
| Avani Soni | Normal user | `avani.soni@medishield.demo` | `Avani123!` |
| Atharv Soni | Normal user | `atharv.soni@medishield.demo` | `Atharv123!` |
| Avery Patel | Claim officer | `officer@medishield.demo` | `Officer123!` |
| Morgan Lee | Claim supervisor | `supervisor@medishield.demo` | `Supervisor123!` |
| Casey Rivera | System admin | `admin@medishield.demo` | `Admin123!` |

## Normal-user workflow

1. Sign in as a normal user.
2. Create a claim with a service start date, service end date, and claim reason. Documents are optional at this point.
3. Upload a document. For automatic matching, the document should contain the policyholder's name and service dates.
4. The system checks duplicate content, extracts text, validates patient identity, and links the document to an in-range claim.
5. If no claim window matches, choose one of the options shown on screen:
   - **Raise a new claim:** creates a claim using the detected dates, then attaches the pending document.
   - **Attach document:** enter an existing claim number. This explicit attachment verifies ownership but intentionally skips patient-name and service-date validation.

For scanned images or PDFs, the first OCR request may take longer while the local model initializes. The UI blocks duplicate actions and shows a centered analysis loader.

## Staff workflow

- **Claim Officer:** review the authorized queue, inspect agent/tool traces, claim assignments, resolve cases, search policyholders, and send case messages.
- **Claim Supervisor:** all Claim Officer capabilities plus claim-case assignment.
- **System Admin:** audit-log access and user-management permissions in the API model.

Staff see documents organized as **Policy -> Claim -> Document**. Policy groups are separated visually to make multi-policy queues easier to scan.

## Data and reset behavior

The local database is `.medishield/medishield.db`. It stores users, roles, policy numbers, claims, documents, messages, and audit events.

To reset only transactional test data while preserving users, roles, passwords, member IDs, and policy numbers, stop the server and run:

```powershell
@'
import sqlite3
with sqlite3.connect('.medishield/medishield.db') as db:
    for table in ('case_messages', 'documents', 'claims', 'audit_events'):
        db.execute(f'DELETE FROM {table}')
    db.commit()
'@ | python -
```

This operation permanently deletes local claims, documents, messages, and audit history. It does not delete users or roles.

## Useful API endpoints

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `POST` | `/api/login` | Authenticate and receive bearer token |
| `GET` | `/api/documents` | List authorized documents; staff can search with `?q=` |
| `POST` | `/api/documents` | Upload a document; accepts optional `claim_number` for explicit attachment |
| `GET` | `/api/claims` | List claims visible to the signed-in user |
| `POST` | `/api/claims` | Raise a claim with service dates and reason |
| `POST` | `/api/cases/{id}/resolve` | Resolve a review case (authorized staff) |
| `POST` | `/api/cases/{id}/assign` | Claim/assign a case (authorized staff) |
| `GET/POST` | `/api/documents/{id}/messages` | Read/send secure case messages |
| `GET` | `/api/audit` | Read audit events (system admin) |

## Production notes

Do not deploy this repository with demo credentials, SQLite, local bearer tokens, or local file handling for real policyholder information. Before production use, implement enterprise SSO/MFA, encrypted object storage, PostgreSQL, malware scanning, asynchronous workers, managed secrets, immutable audit retention, PHI redaction, authorization scope controls, monitoring, and the LangGraph/RAG architecture described in [MEDISHIELD_DOCUMENT_INTAKE_TECHNICAL_DESIGN.md](MEDISHIELD_DOCUMENT_INTAKE_TECHNICAL_DESIGN.md).

## Screens
https://github.com/soniabhishek324/MediShield/wiki/MediShield-User-and-Staff-Flow
