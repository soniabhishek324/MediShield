from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .security import hash_password


def _now() -> str:
    return datetime.now(UTC).isoformat()


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(exist_ok=True)
        self.path = path
        with self._db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, username TEXT UNIQUE, password_hash TEXT, display_name TEXT, role TEXT, member_id TEXT, policy_number TEXT);
            CREATE TABLE IF NOT EXISTS documents (id TEXT PRIMARY KEY, owner_id TEXT, file_name TEXT, document_type TEXT, status TEXT, decision TEXT, confidence REAL, reason TEXT, fraud_risk TEXT, created_at TEXT, updated_at TEXT);
            CREATE TABLE IF NOT EXISTS claims (claim_number TEXT PRIMARY KEY, policy_number TEXT, service_start_date TEXT, service_end_date TEXT, status TEXT, created_at TEXT, updated_at TEXT);
            CREATE TABLE IF NOT EXISTS audit_events (id TEXT PRIMARY KEY, timestamp TEXT, actor_id TEXT, action TEXT, target_id TEXT, detail TEXT);
            CREATE TABLE IF NOT EXISTS case_messages (id TEXT PRIMARY KEY, document_id TEXT, sender_id TEXT, recipient_id TEXT, body TEXT, created_at TEXT);
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(documents)")}
            if "trace" not in columns:
                db.execute("ALTER TABLE documents ADD COLUMN trace TEXT NOT NULL DEFAULT '[]'")
            if "content_hash" not in columns:
                db.execute("ALTER TABLE documents ADD COLUMN content_hash TEXT")
            if "assigned_to" not in columns:
                db.execute("ALTER TABLE documents ADD COLUMN assigned_to TEXT")
            if "policy_number" not in columns:
                db.execute("ALTER TABLE documents ADD COLUMN policy_number TEXT")
            if "claim_number" not in columns:
                db.execute("ALTER TABLE documents ADD COLUMN claim_number TEXT")
            if "service_start_date" not in columns:
                db.execute("ALTER TABLE documents ADD COLUMN service_start_date TEXT")
            if "service_end_date" not in columns:
                db.execute("ALTER TABLE documents ADD COLUMN service_end_date TEXT")
            if "patient_name" not in columns:
                db.execute("ALTER TABLE documents ADD COLUMN patient_name TEXT")
            user_columns = {row[1] for row in db.execute("PRAGMA table_info(users)")}
            if "policy_number" not in user_columns:
                db.execute("ALTER TABLE users ADD COLUMN policy_number TEXT")
            claim_columns = {row[1] for row in db.execute("PRAGMA table_info(claims)")}
            if "reason" not in claim_columns:
                db.execute("ALTER TABLE claims ADD COLUMN reason TEXT")
            if not db.execute("SELECT 1 FROM users").fetchone():
                self._seed(db)
            self._ensure_demo_users(db)
            self._ensure_policy_claims(db)
            self._backfill_legacy_document_links(db)

    def _db(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _seed(db: sqlite3.Connection) -> None:
        users = [
            ("member", "member@medishield.demo", "Member123!", "Jordan Taylor", "normal_user", "MS-100045", "POL-100045"),
            ("officer", "officer@medishield.demo", "Officer123!", "Avery Patel", "claim_officer", None, "POL-200001"),
            ("supervisor", "supervisor@medishield.demo", "Supervisor123!", "Morgan Lee", "claim_supervisor", None, "POL-200002"),
            ("admin", "admin@medishield.demo", "Admin123!", "Casey Rivera", "system_admin", None, "POL-300001"),
        ]
        db.executemany(
            "INSERT INTO users (id, username, password_hash, display_name, role, member_id, policy_number) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(a, b, hash_password(c), d, e, f, g) for a, b, c, d, e, f, g in users],
        )

    @staticmethod
    def _ensure_demo_users(db: sqlite3.Connection) -> None:
        users = [
            ("abhishek", "abhishek.soni@medishield.demo", "Abhishek123!", "Abhishek Soni", "normal_user", "MS-100046", "POL-100046"),
            ("swati", "swati.soni@medishield.demo", "Swati123!", "Swati Soni", "normal_user", "MS-100047", "POL-100047"),
            ("avani", "avani.soni@medishield.demo", "Avani123!", "Avani Soni", "normal_user", "MS-100048", "POL-100048"),
            ("atharv", "atharv.soni@medishield.demo", "Atharv123!", "Atharv Soni", "normal_user", "MS-100049", "POL-100049"),
        ]
        for user_id, username, password, display_name, role, member_id, policy_number in users:
            if not db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
                db.execute(
                    "INSERT INTO users (id, username, password_hash, display_name, role, member_id, policy_number) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (user_id, username, hash_password(password), display_name, role, member_id, policy_number),
                )

    @staticmethod
    def _ensure_policy_claims(db: sqlite3.Connection) -> None:
        users = [dict(row) for row in db.execute("SELECT id, policy_number FROM users")]
        policy_defaults = {
            "member": ("POL-100045", ("CLM-100045-01", "2026-01-01", "2026-12-31")),
            "abhishek": ("POL-100046", ("CLM-100046-01", "2026-02-01", "2026-11-30")),
            "swati": ("POL-100047", ("CLM-100047-01", "2026-03-01", "2026-10-31")),
            "avani": ("POL-100048", ("CLM-100048-01", "2026-04-01", "2026-09-30")),
            "atharv": ("POL-100049", ("CLM-100049-01", "2026-05-01", "2026-12-15")),
            "officer": ("POL-200001", ("CLM-200001-01", "2026-01-01", "2026-12-31")),
            "supervisor": ("POL-200002", ("CLM-200002-01", "2026-01-01", "2026-12-31")),
            "admin": ("POL-300001", ("CLM-300001-01", "2026-01-01", "2026-12-31")),
        }
        for user in users:
            policy_number, _claim_seed = policy_defaults.get(user["id"], (f"POL-{user['id'].upper()[:8]}", (f"CLM-{user['id'].upper()[:8]}-01", "2026-01-01", "2026-12-31")))
            db.execute("UPDATE users SET policy_number=? WHERE id=? AND (policy_number IS NULL OR policy_number='')", (policy_number, user["id"]))

    @staticmethod
    def _backfill_legacy_document_links(db: sqlite3.Connection) -> None:
        """Associate pre-migration demo documents with their owner's single policy claim."""
        db.execute(
            """
            UPDATE documents
            SET policy_number = (
                SELECT users.policy_number FROM users WHERE users.id = documents.owner_id
            )
            WHERE policy_number IS NULL OR policy_number = ''
            """
        )
        db.execute(
            """
            UPDATE documents
            SET claim_number = (
                    SELECT claims.claim_number FROM claims
                    WHERE claims.policy_number = documents.policy_number
                    ORDER BY claims.service_start_date DESC LIMIT 1
                ),
                service_start_date = COALESCE(service_start_date, (
                    SELECT claims.service_start_date FROM claims
                    WHERE claims.policy_number = documents.policy_number
                    ORDER BY claims.service_start_date DESC LIMIT 1
                )),
                service_end_date = COALESCE(service_end_date, (
                    SELECT claims.service_end_date FROM claims
                    WHERE claims.policy_number = documents.policy_number
                    ORDER BY claims.service_start_date DESC LIMIT 1
                ))
            WHERE claim_number IS NULL OR claim_number = ''
            """
        )

    def one(self, query: str, params: tuple = ()) -> dict[str, Any] | None:
        with self._db() as db:
            row = db.execute(query, params).fetchone()
            return dict(row) if row else None

    def all(self, query: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self._db() as db:
            return [dict(row) for row in db.execute(query, params)]

    def create_document(self, owner: str, filename: str, item: dict[str, Any], content_hash: str) -> dict[str, Any]:
        document_id = f"DOC-{uuid.uuid4().hex[:8].upper()}"
        timestamp = _now()
        status = "Needs review" if item["decision"] == "ESCALATED" else "Completed"
        with self._db() as db:
            db.execute(
                "INSERT INTO documents (id, owner_id, file_name, document_type, status, decision, confidence, reason, fraud_risk, created_at, updated_at, trace, content_hash, policy_number, claim_number, service_start_date, service_end_date, patient_name) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    document_id,
                    owner,
                    filename,
                    item["type"],
                    status,
                    item["decision"],
                    item["confidence"],
                    item["reason"],
                    item["fraud"],
                    timestamp,
                    timestamp,
                    json.dumps(item["trace"]),
                    content_hash,
                    item.get("policy_number"),
                    item.get("claim_number"),
                    item.get("service_start_date"),
                    item.get("service_end_date"),
                    item.get("patient_name"),
                ),
            )
        return self.one("SELECT * FROM documents WHERE id=?", (document_id,))  # type: ignore[return-value]

    def document_by_hash(self, content_hash: str) -> dict[str, Any] | None:
        return self.one("SELECT * FROM documents WHERE content_hash=?", (content_hash,))

    def claim_for_service(self, owner_id: str, service_start_date: str | None, service_end_date: str | None) -> dict[str, Any] | None:
        if not service_start_date or not service_end_date:
            return None
        return self.one(
            """
            SELECT claims.*, users.id AS owner_id
            FROM claims
            JOIN users ON users.policy_number = claims.policy_number
            WHERE users.id = ? AND claims.service_start_date <= ? AND claims.service_end_date >= ?
            ORDER BY (julianday(claims.service_end_date) - julianday(claims.service_start_date)) ASC,
                     claims.service_start_date DESC
            LIMIT 1
            """,
            (owner_id, service_start_date, service_end_date),
        )

    def claim_for_owner(self, owner_id: str, claim_number: str) -> dict[str, Any] | None:
        return self.one(
            """
            SELECT claims.*, users.id AS owner_id
            FROM claims JOIN users ON users.policy_number = claims.policy_number
            WHERE users.id=? AND claims.claim_number=?
            """,
            (owner_id, claim_number),
        )

    def create_claim(self, owner_id: str, service_start_date: str, service_end_date: str, reason: str) -> dict[str, Any]:
        user = self.one("SELECT policy_number FROM users WHERE id=?", (owner_id,))
        if not user or not user.get("policy_number"):
            raise ValueError("A policy is required before a claim can be created")
        policy_number = user["policy_number"]
        claim_number = f"CLM-{policy_number.removeprefix('POL-')}-{uuid.uuid4().hex[:6].upper()}"
        timestamp = _now()
        with self._db() as db:
            db.execute(
                "INSERT INTO claims (claim_number, policy_number, service_start_date, service_end_date, status, created_at, updated_at, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (claim_number, policy_number, service_start_date, service_end_date, "submitted", timestamp, timestamp, reason),
            )
        return self.one("SELECT * FROM claims WHERE claim_number=?", (claim_number,))  # type: ignore[return-value]

    def claims_for_user(self, user: dict[str, Any], include_all: bool = False) -> list[dict[str, Any]]:
        if include_all:
            return self.all(
                "SELECT claims.*, users.display_name AS owner_name FROM claims JOIN users ON users.policy_number=claims.policy_number ORDER BY claims.service_start_date DESC"
            )
        return self.all(
            "SELECT claims.*, users.display_name AS owner_name FROM claims JOIN users ON users.policy_number=claims.policy_number WHERE users.id=? ORDER BY claims.service_start_date DESC",
            (user["id"],),
        )

    def assign_to(self, document_id: str, officer_id: str) -> dict[str, Any] | None:
        with self._db() as db:
            db.execute("UPDATE documents SET assigned_to=?, updated_at=? WHERE id=?", (officer_id, _now(), document_id))
        return self.one("SELECT * FROM documents WHERE id=?", (document_id,))

    def update_case(self, document_id: str, decision: str, reason: str) -> dict[str, Any] | None:
        with self._db() as db:
            db.execute("UPDATE documents SET decision=?, status='Completed', reason=?, updated_at=? WHERE id=?", (decision, reason, _now(), document_id))
        return self.one("SELECT * FROM documents WHERE id=?", (document_id,))

    def audit(self, actor: str, action: str, target: str, detail: dict[str, Any]) -> None:
        with self._db() as db:
            db.execute("INSERT INTO audit_events VALUES (?, ?, ?, ?, ?, ?)", (str(uuid.uuid4()), _now(), actor, action, target, json.dumps(detail)))

    def messages(self, document_id: str) -> list[dict[str, Any]]:
        return self.all(
            "SELECT case_messages.*, users.display_name AS sender_name, users.role AS sender_role FROM case_messages JOIN users ON users.id = case_messages.sender_id WHERE document_id=? ORDER BY created_at ASC",
            (document_id,),
        )

    def add_message(self, document_id: str, sender_id: str, recipient_id: str, body: str) -> dict[str, Any]:
        message_id = str(uuid.uuid4())
        with self._db() as db:
            db.execute("INSERT INTO case_messages VALUES (?, ?, ?, ?, ?, ?)", (message_id, document_id, sender_id, recipient_id, body, _now()))
        return self.one(
            "SELECT case_messages.*, users.display_name AS sender_name, users.role AS sender_role FROM case_messages JOIN users ON users.id = case_messages.sender_id WHERE case_messages.id=?",
            (message_id,),
        )  # type: ignore[return-value]
