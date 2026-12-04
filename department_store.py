"""Encrypted clinical prescription storage and department-volume analytics for RxDesk.

Clinical records are stored only in a dedicated PostgreSQL database. There is
intentionally no temporary SQLite fallback for identifiable clinical data.
"""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from cryptography.fernet import Fernet
import psycopg

DEPARTMENTS = (
    "Medicine",
    "Surgery",
    "ENT",
    "Ophthalmology",
    "Orthopaedics",
    "Paediatrics",
    "Obstetrics & Gynaecology",
    "Radiology",
    "Anaesthesia",
    "Pathology",
    "Microbiology",
)
_SCHEMA_LOCK = threading.Lock()
_SCHEMA_READY = False

ALIASES = {
    "medicine": "Medicine", "general medicine": "Medicine", "internal medicine": "Medicine",
    "surgery": "Surgery", "general surgery": "Surgery",
    "ent": "ENT", "otorhinolaryngology": "ENT", "ear nose throat": "ENT",
    "optha": "Ophthalmology", "ophtha": "Ophthalmology", "ophthalmology": "Ophthalmology", "ophthalmic": "Ophthalmology",
    "ortho": "Orthopaedics", "orthopaedics": "Orthopaedics", "orthopedics": "Orthopaedics",
    "pedia": "Paediatrics", "pediatrics": "Paediatrics", "paediatrics": "Paediatrics",
    "obg": "Obstetrics & Gynaecology", "obgyn": "Obstetrics & Gynaecology",
    "obstetrics & gynaecology": "Obstetrics & Gynaecology", "obstetrics and gynaecology": "Obstetrics & Gynaecology",
    "obstetrics": "Obstetrics & Gynaecology", "gynaecology": "Obstetrics & Gynaecology",
    "gynecology": "Obstetrics & Gynaecology",
    "radio": "Radiology", "radiology": "Radiology", "radiodiagnosis": "Radiology",
    "anaesthesia": "Anaesthesia", "anesthesia": "Anaesthesia",
    "pathology": "Pathology", "microbiology": "Microbiology",
}

# Conservative keyword routing. Ambiguous cases remain Unclassified for review.
RULES = (
    ("Obstetrics & Gynaecology", r"\b(obstetric|gynaec|gynecol|antenatal|prenatal|postnatal|labou?r|delivery|menstrual|uterine|ovarian|pregnan)\b"),
    ("Paediatrics", r"\b(paediatric|pediatric|neonate|neonatal|newborn|infant|child|children)\b"),
    ("Ophthalmology", r"\b(ophthalm|eye|ocular|cataract|glaucoma|conjunctiv|retina|vision loss)\b"),
    ("ENT", r"\b(otitis|ear|nose|throat|tonsil|sinusitis|rhinitis|hearing|laryn|pharyn)\b"),
    ("Orthopaedics", r"\b(orthop|fracture|bone|joint|sprain|dislocation|arthritis|back pain|spine|limb injury)\b"),
    ("Radiology", r"\b(radiolog|radiodiagnos|x[ -]?ray|ultrasound|sonograph|ct scan|mri|mammograph|imaging)\b"),
    ("Microbiology", r"\b(microbiolog|culture and sensitivity|blood culture|urine culture|sputum culture|organism identification)\b"),
    ("Pathology", r"\b(patholog|histopath|biopsy|cytolog|haematolog|hematolog|blood smear|tissue diagnosis)\b"),
    ("Anaesthesia", r"\b(anaesthe|anesthe|pre[ -]?anaesthetic|pre[ -]?anesthetic|perioperative|airway management)\b"),
    ("Surgery", r"\b(surg|appendic|hernia|cholecyst|laparotom|wound closure|operative)\b"),
    ("Medicine", r"\b(internal medicine|general medicine|diabetes|hypertension|pneumonia|asthma|copd|heart failure|gastritis|fever)\b"),
)


def _database_url() -> str:
    # Supabase PostgreSQL is preferred when explicitly configured; the legacy
    # dedicated PostgreSQL variable remains supported for existing deployments.
    value = (os.getenv("SUPABASE_DB_URL") or os.getenv("RXDESK_CLINICAL_DATABASE_URL") or "").strip()
    if not value:
        raise RuntimeError("SUPABASE_DB_URL (or RXDESK_CLINICAL_DATABASE_URL) is not configured. Clinical records were not stored.")
    return value


def _cipher() -> Fernet:
    key = os.getenv("RXDESK_PRESCRIPTION_ENCRYPTION_KEY", "").strip()
    if not key:
        raise RuntimeError("RXDESK_PRESCRIPTION_ENCRYPTION_KEY is not configured. Clinical records were not stored.")
    try:
        return Fernet(key.encode("ascii"))
    except Exception as exc:
        raise RuntimeError("RXDESK_PRESCRIPTION_ENCRYPTION_KEY is invalid; use a Fernet-generated key.") from exc


def _connection():
    return psycopg.connect(_database_url(), connect_timeout=8, sslmode="require", prepare_threshold=None)


def ensure_schema() -> None:
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    with _SCHEMA_LOCK:
        if _SCHEMA_READY:
            return
        with _connection() as conn:
            conn.execute("CREATE SCHEMA IF NOT EXISTS rxdesk_clinical")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS rxdesk_clinical.analysis_cases (
                    case_id UUID PRIMARY KEY,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    run_count INTEGER NOT NULL DEFAULT 0,
                    payload_ciphertext BYTEA NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS rxdesk_analysis_cases_updated_idx
                ON rxdesk_clinical.analysis_cases (updated_at DESC)
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS rxdesk_clinical.prescriptions (
                    prescription_id UUID PRIMARY KEY,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    department TEXT NOT NULL,
                    analysis_case_id UUID,
                    payload_ciphertext BYTEA NOT NULL
                )
            """)
            conn.execute("""
                ALTER TABLE rxdesk_clinical.prescriptions
                ADD COLUMN IF NOT EXISTS analysis_case_id UUID
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS rxdesk_prescriptions_department_created_idx
                ON rxdesk_clinical.prescriptions (department, created_at DESC)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS rxdesk_prescriptions_analysis_case_idx
                ON rxdesk_clinical.prescriptions (analysis_case_id)
            """)
        _SCHEMA_READY = True


def _field_text(payload: dict[str, Any]) -> str:
    parts: list[str] = []
    fields = payload.get("fields") if isinstance(payload.get("fields"), list) else []
    for item in fields:
        if isinstance(item, dict):
            label = str(item.get("label") or item.get("id") or item.get("name") or "")
            value = str(item.get("value") or "")
            if value:
                parts.extend((label, value))
    for key in ("analysis", "presentation", "diagnosis", "department_hint"):
        value = payload.get(key)
        if isinstance(value, str):
            parts.append(value[:18000])
    for row in payload.get("medicationRows", []) if isinstance(payload.get("medicationRows"), list) else []:
        if isinstance(row, dict):
            parts.extend(str(row.get(k) or "") for k in ("medicine", "drug", "name"))
    return " ".join(parts).lower()


def classify_department(payload: dict[str, Any]) -> tuple[str, str]:
    """Return (department, classification_source). Explicit clinician selection wins."""
    explicit = str(payload.get("department") or "").strip().lower()
    if explicit:
        canonical = ALIASES.get(explicit)
        if canonical:
            return canonical, "clinician_selected"
    text = _field_text(payload)
    for department, pattern in RULES:
        if re.search(pattern, text, flags=re.IGNORECASE):
            return department, "keyword_suggestion"
    return "Unclassified", "needs_clinician_review"


def save_prescription(payload: dict[str, Any]) -> dict[str, Any]:
    """Encrypt and upsert a full prescription; the ID makes retries idempotent."""
    if not isinstance(payload, dict):
        raise ValueError("Prescription payload must be a JSON object.")
    cipher = _cipher()
    ensure_schema()
    department, source = classify_department(payload)
    raw_id = str(payload.get("prescriptionId") or uuid.uuid4())
    try:
        prescription_id = str(uuid.UUID(raw_id))
    except ValueError as exc:
        raise ValueError("prescriptionId must be a valid UUID.") from exc
    raw_case_id = str(payload.get("analysisCaseId") or "").strip()
    analysis_case_id = None
    if raw_case_id:
        try:
            analysis_case_id = str(uuid.UUID(raw_case_id))
        except ValueError as exc:
            raise ValueError("analysisCaseId must be a valid UUID.") from exc
    safe_payload = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    encrypted = cipher.encrypt(safe_payload)
    with _connection() as conn:
        conn.execute("""
            INSERT INTO rxdesk_clinical.prescriptions
                (prescription_id, department, analysis_case_id, payload_ciphertext)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (prescription_id) DO UPDATE SET
                department = EXCLUDED.department,
                analysis_case_id = EXCLUDED.analysis_case_id,
                payload_ciphertext = EXCLUDED.payload_ciphertext,
                updated_at = NOW()
        """, (prescription_id, department, analysis_case_id, encrypted))
    return {
        "prescription_id": prescription_id,
        "department": department,
        "classification_source": source,
        "stored": True,
    }



def save_analysis_case(payload: dict[str, Any]) -> dict[str, Any]:
    """Encrypt and append one complete analysis run to its clinical case record."""
    if not isinstance(payload, dict):
        raise ValueError("Analysis case payload must be a JSON object.")
    cipher = _cipher()
    ensure_schema()

    raw_case_id = str(payload.get("analysis_case_id") or uuid.uuid4())
    raw_run_id = str(payload.get("analysis_run_id") or uuid.uuid4())
    try:
        case_id = str(uuid.UUID(raw_case_id))
        run_id = str(uuid.UUID(raw_run_id))
    except ValueError as exc:
        raise ValueError("Analysis case and run IDs must be valid UUIDs.") from exc

    run = {
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "input": payload.get("input") if isinstance(payload.get("input"), dict) else {},
        "generated": payload.get("generated") if isinstance(payload.get("generated"), dict) else {},
    }
    initial = {
        "schema_version": 1,
        "case_id": case_id,
        "analysis_runs": [],
    }
    initial_encrypted = cipher.encrypt(
        json.dumps(initial, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )

    # Lock the case row so two near-simultaneous analysis clicks do not overwrite
    # each other's encrypted run history.
    with _connection() as conn:
        conn.execute("""
            INSERT INTO rxdesk_clinical.analysis_cases
                (case_id, run_count, payload_ciphertext)
            VALUES (%s, 0, %s)
            ON CONFLICT (case_id) DO NOTHING
        """, (case_id, initial_encrypted))
        row = conn.execute("""
            SELECT payload_ciphertext
            FROM rxdesk_clinical.analysis_cases
            WHERE case_id = %s
            FOR UPDATE
        """, (case_id,)).fetchone()
        if not row:
            raise RuntimeError("The analysis case could not be initialised.")
        current = json.loads(cipher.decrypt(bytes(row[0])).decode("utf-8"))
        runs = current.get("analysis_runs")
        if not isinstance(runs, list):
            runs = []
        if not any(isinstance(item, dict) and item.get("run_id") == run_id for item in runs):
            runs.append(run)
        current.update({
            "schema_version": 1,
            "case_id": case_id,
            "analysis_runs": runs,
            "latest_run_id": run_id,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
        encrypted = cipher.encrypt(
            json.dumps(current, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        )
        conn.execute("""
            UPDATE rxdesk_clinical.analysis_cases
            SET run_count = %s, payload_ciphertext = %s, updated_at = NOW()
            WHERE case_id = %s
        """, (len(runs), encrypted, case_id))

    return {
        "analysis_case_id": case_id,
        "analysis_run_count": len(runs),
        "stored": True,
    }


def list_analysis_cases(limit: int = 100) -> list[dict[str, Any]]:
    """Return non-identifying case metadata for the protected admin list."""
    ensure_schema()
    safe_limit = max(1, min(int(limit or 100), 500))
    with _connection() as conn:
        rows = conn.execute("""
            SELECT case_id, created_at, updated_at, run_count
            FROM rxdesk_clinical.analysis_cases
            ORDER BY updated_at DESC
            LIMIT %s
        """, (safe_limit,)).fetchall()
    return [{
        "analysis_case_id": str(row[0]),
        "created_at": row[1].isoformat(),
        "updated_at": row[2].isoformat(),
        "analysis_run_count": int(row[3] or 0),
    } for row in rows]


def get_analysis_case(case_id: str) -> dict[str, Any]:
    """Decrypt one complete case and its analysis history for an authenticated admin."""
    cipher = _cipher()
    ensure_schema()
    try:
        key = str(uuid.UUID(case_id))
    except ValueError as exc:
        raise ValueError("Invalid analysis case ID.") from exc
    with _connection() as conn:
        row = conn.execute("""
            SELECT case_id, created_at, updated_at, run_count, payload_ciphertext
            FROM rxdesk_clinical.analysis_cases
            WHERE case_id = %s
        """, (key,)).fetchone()
    if not row:
        raise LookupError("Analysis case not found.")
    payload = json.loads(cipher.decrypt(bytes(row[4])).decode("utf-8"))
    return {
        "analysis_case_id": str(row[0]),
        "created_at": row[1].isoformat(),
        "updated_at": row[2].isoformat(),
        "analysis_run_count": int(row[3] or 0),
        "case": payload,
    }


def department_counts() -> dict[str, Any]:
    ensure_schema()
    with _connection() as conn:
        rows = conn.execute("""
            SELECT department, COUNT(*)::BIGINT
            FROM rxdesk_clinical.prescriptions
            GROUP BY department
        """).fetchall()
        total = conn.execute("SELECT COUNT(*)::BIGINT FROM rxdesk_clinical.prescriptions").fetchone()[0]
        recent = conn.execute("""
            SELECT COUNT(*)::BIGINT FROM rxdesk_clinical.prescriptions
            WHERE created_at >= NOW() - INTERVAL '30 days'
        """).fetchone()[0]
    counts = {str(name): int(count) for name, count in rows}
    ranked = [{"rank": index + 1, "department": name, "prescriptions": counts.get(name, 0)}
              for index, name in enumerate(sorted(DEPARTMENTS, key=lambda item: (-counts.get(item, 0), item)))]
    if counts.get("Unclassified", 0):
        ranked.append({"rank": len(ranked) + 1, "department": "Unclassified",
                       "prescriptions": counts["Unclassified"]})
    return {
        "total_prescriptions": int(total),
        "prescriptions_last_30_days": int(recent),
        "departments": ranked,
        "storage": "Dedicated PostgreSQL with application-level Fernet encryption",
        "ranking": "All-time prescription count, descending; ties sorted alphabetically",
    }


def get_prescription(prescription_id: str) -> dict[str, Any]:
    cipher = _cipher()
    ensure_schema()
    try:
        key = str(uuid.UUID(prescription_id))
    except ValueError as exc:
        raise ValueError("Invalid prescription ID.") from exc
    with _connection() as conn:
        row = conn.execute("""
            SELECT prescription_id, created_at, updated_at, department, payload_ciphertext
            FROM rxdesk_clinical.prescriptions WHERE prescription_id = %s
        """, (key,)).fetchone()
    if not row:
        raise LookupError("Prescription not found.")
    payload = json.loads(cipher.decrypt(bytes(row[4])).decode("utf-8"))
    return {
        "prescription_id": str(row[0]),
        "created_at": row[1].isoformat(),
        "updated_at": row[2].isoformat(),
        "department": row[3],
        "prescription": payload,
    }
