"""Hospital patient, feedback and research portals for RxDesk.

The patient-facing app never accesses PostgreSQL directly. Phone OTP is verified
through Supabase Auth; the server uses short-lived HttpOnly sessions and HMAC
indexes. Clinical payloads and free-text feedback remain Fernet encrypted.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import uuid
from datetime import datetime, timezone
from functools import wraps
from typing import Any
from urllib.parse import urlsplit

import psycopg
import requests
from cryptography.fernet import Fernet
from flask import Response, jsonify, render_template, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from department_store import ensure_schema as ensure_clinical_schema
from department_store import get_prescription


SCHEMA = "rxdesk_hospital"
SESSION_COOKIE = "rxdesk_patient_session"
SESSION_TTL_SECONDS = 1800
ALLOWED_OUTCOMES = {"much_better", "better", "same", "worse", "much_worse", "uncertain"}
ALLOWED_ADHERENCE = {"all", "most", "half", "few", "none", "not_started"}
ALLOWED_SEVERITY = {"none", "mild", "moderate", "severe"}


def _db():
    """Use the dedicated RxDesk PostgreSQL database; Supabase Postgres is supported."""
    url = (os.getenv("SUPABASE_DB_URL") or os.getenv("RXDESK_CLINICAL_DATABASE_URL") or "").strip()
    if not url:
        raise RuntimeError("Set SUPABASE_DB_URL to the Supabase PostgreSQL connection string.")
    # prepare_threshold=None is compatible with Supabase transaction poolers.
    return psycopg.connect(url, connect_timeout=10, sslmode="require", prepare_threshold=None)


def _hmac_key() -> bytes:
    value = os.getenv("RXDESK_PATIENT_LOOKUP_HMAC_KEY", "").strip()
    if len(value) < 32:
        raise RuntimeError("Set RXDESK_PATIENT_LOOKUP_HMAC_KEY to a separate random secret of at least 32 characters.")
    return value.encode("utf-8")


def _hash(namespace: str, value: str) -> bytes:
    message = (namespace + ":" + value).encode("utf-8")
    return hmac.new(_hmac_key(), message, hashlib.sha256).digest()


def _cipher() -> Fernet:
    key = os.getenv("RXDESK_PRESCRIPTION_ENCRYPTION_KEY", "").strip()
    if not key:
        raise RuntimeError("Clinical encryption is not configured.")
    return Fernet(key.encode("ascii"))


def _serializer() -> URLSafeTimedSerializer:
    secret = os.getenv("RXDESK_PATIENT_SESSION_SECRET", "").strip()
    if len(secret) < 32:
        raise RuntimeError("Patient session signing secret is not configured.")
    return URLSafeTimedSerializer(secret, salt="doctordesk-patient-session-v1")


def _clean(value: Any, limit: int = 500) -> str:
    return str(value or "").strip()[:limit]


def _normal_registration(value: Any) -> str:
    result = re.sub(r"[^A-Z0-9/-]", "", _clean(value, 80).upper())
    if not 3 <= len(result) <= 80:
        raise ValueError("Enter a valid hospital registration number.")
    return result


def _normal_phone(value: Any) -> str:
    raw = _clean(value, 32)
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 10:
        return "+91" + digits
    if len(digits) == 12 and digits.startswith("91"):
        return "+" + digits
    if raw.startswith("+") and 8 <= len(digits) <= 15:
        return "+" + digits
    raise ValueError("Enter a valid mobile number with country code, or a 10-digit Indian mobile number.")


def _age_band(value: Any) -> str | None:
    try:
        age = int(value)
    except (TypeError, ValueError):
        return None
    if age < 0 or age > 120:
        return None
    if age < 18:
        return "0-17"
    if age < 45:
        return "18-44"
    if age < 65:
        return "45-64"
    return "65+"


def _ensure_hospital_schema() -> None:
    ensure_clinical_schema()
    with _db() as conn:
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {SCHEMA}.prescription_index (
                prescription_id UUID PRIMARY KEY,
                facility_id TEXT NOT NULL DEFAULT 'default',
                patient_key BYTEA NOT NULL,
                registration_hash BYTEA NOT NULL,
                phone_hash BYTEA NOT NULL,
                department TEXT NOT NULL,
                opd TEXT NOT NULL,
                doctor_name TEXT NOT NULL,
                patient_age_band TEXT,
                patient_sex TEXT,
                follow_up_due_at DATE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        conn.execute(f"""
            CREATE INDEX IF NOT EXISTS rxdesk_hospital_patient_lookup_idx
            ON {SCHEMA}.prescription_index (registration_hash, phone_hash, created_at DESC)
        """)
        conn.execute(f"""
            CREATE INDEX IF NOT EXISTS rxdesk_hospital_admin_filter_idx
            ON {SCHEMA}.prescription_index (department, opd, doctor_name, created_at DESC)
        """)
        conn.execute(f"""
            CREATE INDEX IF NOT EXISTS rxdesk_hospital_patient_key_idx
            ON {SCHEMA}.prescription_index (patient_key, created_at DESC)
        """)
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {SCHEMA}.prescription_drugs (
                prescription_id UUID NOT NULL REFERENCES {SCHEMA}.prescription_index(prescription_id) ON DELETE CASCADE,
                drug_index SMALLINT NOT NULL,
                generic_name TEXT NOT NULL,
                display_name TEXT,
                strength TEXT,
                dose_text TEXT,
                indication TEXT NOT NULL DEFAULT '',
                route_frequency TEXT,
                duration_text TEXT,
                PRIMARY KEY (prescription_id, drug_index)
            )
        """)
        conn.execute(f"""ALTER TABLE {SCHEMA}.prescription_drugs ADD COLUMN IF NOT EXISTS indication TEXT NOT NULL DEFAULT ''""")
        conn.execute(f"""
            CREATE INDEX IF NOT EXISTS rxdesk_hospital_drug_idx
            ON {SCHEMA}.prescription_drugs (generic_name, prescription_id)
        """)
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {SCHEMA}.feedback (
                feedback_id UUID PRIMARY KEY,
                client_submission_id UUID UNIQUE,
                prescription_id UUID NOT NULL,
                drug_index SMALLINT NOT NULL,
                patient_key BYTEA NOT NULL,
                overall_outcome TEXT NOT NULL,
                symptom_score_before SMALLINT,
                symptom_score_now SMALLINT,
                adherence TEXT NOT NULL,
                side_effects BOOLEAN NOT NULL DEFAULT FALSE,
                side_effect_severity TEXT NOT NULL DEFAULT 'none',
                stopped_medicine BOOLEAN NOT NULL DEFAULT FALSE,
                urgent_care BOOLEAN NOT NULL DEFAULT FALSE,
                research_consent BOOLEAN NOT NULL DEFAULT FALSE,
                payload_ciphertext BYTEA NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                FOREIGN KEY (prescription_id, drug_index)
                    REFERENCES {SCHEMA}.prescription_drugs(prescription_id, drug_index)
                    ON DELETE CASCADE
            )
        """)
        conn.execute(f"""
            CREATE INDEX IF NOT EXISTS rxdesk_hospital_feedback_analysis_idx
            ON {SCHEMA}.feedback (prescription_id, drug_index, research_consent, created_at DESC)
        """)
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {SCHEMA}.patient_consents (
                consent_id UUID PRIMARY KEY,
                patient_key BYTEA NOT NULL,
                prescription_id UUID NOT NULL,
                purpose TEXT NOT NULL,
                notice_version TEXT NOT NULL,
                granted BOOLEAN NOT NULL,
                method TEXT NOT NULL,
                recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {SCHEMA}.safety_alerts (
                alert_id UUID PRIMARY KEY,
                feedback_id UUID NOT NULL,
                prescription_id UUID NOT NULL,
                patient_key BYTEA NOT NULL,
                severity TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                payload_ciphertext BYTEA NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                reviewed_at TIMESTAMPTZ
            )
        """)
        conn.execute(f"""
            CREATE INDEX IF NOT EXISTS rxdesk_hospital_safety_alerts_idx
            ON {SCHEMA}.safety_alerts (status, created_at DESC)
        """)
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {SCHEMA}.otp_rate_limits (
                key_hash BYTEA PRIMARY KEY,
                window_started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                attempts INTEGER NOT NULL DEFAULT 1
            )
        """)
        # Hospital tables are server-side only. RLS is enabled even though the
        # application uses a private server database connection.
        for table in ("prescription_index", "prescription_drugs", "feedback",
                      "patient_consents", "safety_alerts", "otp_rate_limits"):
            conn.execute(f"ALTER TABLE {SCHEMA}.{table} ENABLE ROW LEVEL SECURITY")
        conn.execute(f"REVOKE ALL ON SCHEMA {SCHEMA} FROM PUBLIC")
        conn.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA {SCHEMA} FROM PUBLIC")


def index_prescription_for_hospital(payload: dict[str, Any], prescription_id: str) -> dict[str, Any]:
    """Create a pseudonymous patient lookup and reporting index after encrypted save."""
    patient = payload.get("patient") if isinstance(payload.get("patient"), dict) else {}
    hospital = payload.get("hospital") if isinstance(payload.get("hospital"), dict) else {}
    registration = patient.get("registration_number") or payload.get("registration_number") or payload.get("registrationNumber")
    mobile = patient.get("mobile") or payload.get("mobile") or payload.get("patient_mobile")
    department = _clean(hospital.get("department") or payload.get("department"), 120)
    opd = _clean(hospital.get("opd") or payload.get("opd"), 120)
    doctor = _clean(hospital.get("doctor_name") or hospital.get("doctor") or payload.get("doctor_name"), 160)

    if not all([registration, mobile, department, opd, doctor]):
        return {"patient_portal_ready": False, "index_reason": "Registration number, mobile, department, OPD and doctor are required for patient portal indexing."}

    registration = _normal_registration(registration)
    phone = _normal_phone(mobile)
    registration_hash = _hash("registration", registration)
    phone_hash = _hash("phone", phone)
    facility_id = _clean(os.getenv("RXDESK_FACILITY_ID"), 100) or "default"
    patient_key = _hash("patient", facility_id + "|" + registration)
    patient_id = str(uuid.UUID(str(prescription_id)))

    try:
        followup = hospital.get("follow_up_date") or payload.get("follow_up_date") or None
        age = patient.get("age") or payload.get("age")
        sex = _clean(patient.get("sex") or payload.get("sex"), 30) or None
        drugs = payload.get("medications") or payload.get("medicationRows") or []
        if not isinstance(drugs, list):
            drugs = []
        _ensure_hospital_schema()
        with _db() as conn:
            conn.execute(f"""
                INSERT INTO {SCHEMA}.prescription_index
                    (prescription_id, facility_id, patient_key, registration_hash, phone_hash,
                     department, opd, doctor_name, patient_age_band, patient_sex, follow_up_due_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (prescription_id) DO UPDATE SET
                    patient_key=EXCLUDED.patient_key,
                    registration_hash=EXCLUDED.registration_hash,
                    phone_hash=EXCLUDED.phone_hash,
                    department=EXCLUDED.department,
                    opd=EXCLUDED.opd,
                    doctor_name=EXCLUDED.doctor_name,
                    patient_age_band=EXCLUDED.patient_age_band,
                    patient_sex=EXCLUDED.patient_sex,
                    follow_up_due_at=EXCLUDED.follow_up_due_at
            """, (
                patient_id, _clean(os.getenv("RXDESK_FACILITY_ID"), 100) or "default",
                patient_key, registration_hash, phone_hash, department, opd, doctor,
                _age_band(age), sex, followup
            ))
            conn.execute(f"DELETE FROM {SCHEMA}.prescription_drugs WHERE prescription_id=%s", (patient_id,))
            for index, item in enumerate(drugs[:40]):
                if not isinstance(item, dict):
                    continue
                display = _clean(item.get("medicine") or item.get("name") or item.get("drug"), 200)
                if not display:
                    continue
                generic = _clean(item.get("generic_name") or display, 200).lower()
                conn.execute(f"""
                    INSERT INTO {SCHEMA}.prescription_drugs
                        (prescription_id, drug_index, generic_name, display_name, strength,
                         dose_text, indication, route_frequency, duration_text)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (
                    patient_id, index, generic, display,
                    _clean(item.get("strength"), 100),
                    _clean(item.get("dose") or item.get("dose_text"), 120),
                    _clean(item.get("indication") or payload.get("diagnosis") or (payload.get("clinical") or {}).get("diagnosis"), 500),
                    _clean(item.get("route_frequency") or item.get("route") or item.get("frequency"), 160),
                    _clean(item.get("duration"), 100)
                ))
        return {"patient_portal_ready": True, "patient_reference": patient_key.hex()}
    except Exception:
        raise


def _rate_limit_otp(phone_hash: bytes) -> bool:
    """Allow at most 5 OTP sends per mobile and 20 per source IP in 15 minutes."""
    _ensure_hospital_schema()
    ip = _clean(request.remote_addr, 80) or "unknown"
    ip_hash = _hash("otp-ip", ip)
    now_query = f"""
        INSERT INTO {SCHEMA}.otp_rate_limits (key_hash, window_started_at, attempts)
        VALUES (%s, NOW(), 1)
        ON CONFLICT (key_hash) DO UPDATE SET
            attempts = CASE
                WHEN {SCHEMA}.otp_rate_limits.window_started_at < NOW() - INTERVAL '15 minutes' THEN 1
                ELSE {SCHEMA}.otp_rate_limits.attempts + 1
            END,
            window_started_at = CASE
                WHEN {SCHEMA}.otp_rate_limits.window_started_at < NOW() - INTERVAL '15 minutes' THEN NOW()
                ELSE {SCHEMA}.otp_rate_limits.window_started_at
            END
        RETURNING attempts
    """
    with _db() as conn:
        phone_attempts = conn.execute(now_query, (phone_hash,)).fetchone()[0]
        ip_attempts = conn.execute(now_query, (ip_hash,)).fetchone()[0]
    return int(phone_attempts) <= 5 and int(ip_attempts) <= 20


def _supabase_auth_request(path: str, body: dict[str, Any]):
    base = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    anon = os.getenv("SUPABASE_ANON_KEY", "").strip()
    if not base or not anon:
        raise RuntimeError("Configure SUPABASE_URL and SUPABASE_ANON_KEY and enable phone OTP in Supabase Auth.")
    response = requests.post(
        base + "/auth/v1/" + path.lstrip("/"),
        headers={"apikey": anon, "Content-Type": "application/json"},
        json=body, timeout=15
    )
    if response.status_code >= 400:
        raise ValueError("Phone verification could not be completed. Check the number or try again later.")
    return response.json() if response.content else {}


def _patient_session_phone_hash() -> bytes | None:
    token = request.cookies.get(SESSION_COOKIE, "")
    if not token:
        return None
    try:
        data = _serializer().loads(token, max_age=SESSION_TTL_SECONDS)
        value = data.get("phone_hash", "")
        raw = bytes.fromhex(value)
        return raw if len(raw) == 32 else None
    except (BadSignature, SignatureExpired, ValueError, TypeError, RuntimeError):
        return None


def _set_patient_session(response: Response, phone_hash: bytes) -> Response:
    token = _serializer().dumps({"phone_hash": phone_hash.hex(), "issued_at": datetime.now(timezone.utc).isoformat()})
    response.set_cookie(
        SESSION_COOKIE, token, max_age=SESSION_TTL_SECONDS,
        httponly=True, secure=True, samesite="Lax", path="/"
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def _same_origin_request() -> bool:
    origin = request.headers.get("Origin")
    if not origin:
        return True
    try:
        parsed = urlsplit(origin)
        return bool(parsed.netloc) and parsed.netloc.lower() == request.host.lower()
    except ValueError:
        return False


def _admin_error():
    password = os.getenv("RXDESK_ADMIN_PASSWORD", "").strip()
    if not password:
        return Response("Admin access is not configured.", status=503, mimetype="text/plain")
    auth = request.authorization
    username_ok = bool(auth and auth.username == "admin")
    supplied = auth.password if auth and auth.password else ""
    if not (username_ok and hmac.compare_digest(supplied, password)):
        return Response(
            "Admin login required.", status=401,
            headers={"WWW-Authenticate": 'Basic realm="DoctorDesk Hospital Admin"'},
            mimetype="text/plain"
        )
    return None


def _patient_safe_record(prescription_id: str, index_row: tuple) -> dict[str, Any] | None:
    try:
        record = get_prescription(prescription_id)
        payload = record.get("prescription") or {}
    except Exception:
        return None
    patient = payload.get("patient") if isinstance(payload.get("patient"), dict) else {}
    hospital = payload.get("hospital") if isinstance(payload.get("hospital"), dict) else {}
    clinical = payload.get("clinical") if isinstance(payload.get("clinical"), dict) else {}
    medications = payload.get("medications") or payload.get("medicationRows") or []
    if not isinstance(medications, list):
        medications = []
    safe_meds = []
    for drug_index, med in enumerate(medications[:40]):
        if isinstance(med, dict):
            safe_meds.append({
                "drug_index": drug_index,
                "medicine": _clean(med.get("medicine") or med.get("name") or med.get("drug"), 200),
                "strength": _clean(med.get("strength"), 100),
                "dose": _clean(med.get("dose") or med.get("dose_text"), 120),
                "route_frequency": _clean(med.get("route_frequency") or med.get("route") or med.get("frequency"), 160),
                "duration": _clean(med.get("duration"), 100),
            })
    return {
        "prescription_id": prescription_id,
        "date": index_row[0].isoformat() if index_row[0] else "",
        "department": index_row[1],
        "opd": index_row[2],
        "doctor": index_row[3],
        "patient_name": _clean(patient.get("name") or payload.get("patient_name") or payload.get("pname"), 120),
        "age": _clean(patient.get("age") or payload.get("age"), 5),
        "sex": _clean(patient.get("sex") or payload.get("sex"), 20),
        "diagnosis": _clean(clinical.get("diagnosis") or payload.get("diagnosis"), 1000),
        "medications": safe_meds,
        "advice": _clean(clinical.get("advice") or payload.get("advice"), 3000),
        "follow_up_date": _clean(hospital.get("follow_up_date") or payload.get("follow_up_date"), 30),
    }


def register_routes(app):
    @app.get("/patient")
    def patient_portal():
        return render_template("patient_portal.html")

    @app.post("/api/patient/send-otp")
    def patient_send_otp():
        if not _same_origin_request():
            return jsonify(error="Invalid request origin."), 403
        try:
            phone = _normal_phone((request.get_json(silent=True) or {}).get("phone_number"))
            phone_hash = _hash("phone", phone)
            if not _rate_limit_otp(phone_hash):
                return jsonify(error="Too many OTP requests. Try again after 15 minutes."), 429
            _supabase_auth_request("otp", {"phone": phone, "create_user": True})
            return jsonify(message="If the mobile number can receive SMS, an OTP has been sent."), 200
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except Exception:
            app.logger.exception("Patient OTP request failed")
            return jsonify(error="Phone verification is temporarily unavailable. Please contact the hospital help desk."), 503

    @app.post("/api/patient/verify-otp")
    def patient_verify_otp():
        if not _same_origin_request():
            return jsonify(error="Invalid request origin."), 403
        body = request.get_json(silent=True) or {}
        try:
            phone = _normal_phone(body.get("phone_number"))
            code = _clean(body.get("otp"), 12)
            if not re.fullmatch(r"\d{4,8}", code):
                raise ValueError("Enter the OTP sent to your mobile number.")
            result = _supabase_auth_request("verify", {"phone": phone, "token": code, "type": "sms"})
            user = result.get("user") or {}
            verified_phone = user.get("phone")
            if verified_phone and _normal_phone(verified_phone) != phone:
                return jsonify(error="The verified mobile number did not match."), 401
            response = jsonify(message="Mobile number verified. Enter your hospital registration number to view records.")
            return _set_patient_session(response, _hash("phone", phone))
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except Exception:
            app.logger.exception("Patient OTP verification failed")
            return jsonify(error="OTP verification failed. Please request a new OTP."), 401

    @app.post("/api/patient/records")
    def patient_records():
        if not _same_origin_request():
            return jsonify(error="Invalid request origin."), 403
        phone_hash = _patient_session_phone_hash()
        if not phone_hash:
            return jsonify(error="Verify your mobile number first."), 401
        try:
            body = request.get_json(silent=True) or {}
            registration_hash = _hash("registration", _normal_registration(body.get("registration_number")))
            _ensure_hospital_schema()
            with _db() as conn:
                rows = conn.execute(f"""
                    SELECT prescription_id, created_at, department, opd, doctor_name
                    FROM {SCHEMA}.prescription_index
                    WHERE facility_id=%s AND registration_hash=%s AND phone_hash=%s
                    ORDER BY created_at DESC LIMIT 50
                """, (_clean(os.getenv("RXDESK_FACILITY_ID"), 100) or "default", registration_hash, phone_hash)).fetchall()
            records = []
            for row in rows:
                safe = _patient_safe_record(str(row[0]), row[1:])
                if safe:
                    records.append(safe)
            response = jsonify(records=records, message="No records were found for those details." if not records else "")
            response.headers["Cache-Control"] = "no-store"
            return response
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except Exception:
            app.logger.exception("Patient prescription lookup failed")
            return jsonify(error="Records are temporarily unavailable. Please contact the hospital help desk."), 503

    @app.post("/api/patient/logout")
    def patient_logout():
        response = jsonify(message="You have been signed out.")
        response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="Lax")
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/patient/feedback")
    def patient_feedback():
        if not _same_origin_request():
            return jsonify(error="Invalid request origin."), 403
        phone_hash = _patient_session_phone_hash()
        if not phone_hash:
            return jsonify(error="Verify your mobile number first."), 401
        body = request.get_json(silent=True) or {}
        try:
            registration_hash = _hash("registration", _normal_registration(body.get("registration_number")))
            prescription_id = str(uuid.UUID(_clean(body.get("prescription_id"), 40)))
            drug_index = int(body.get("drug_index"))
            outcome = _clean(body.get("overall_outcome"), 30)
            adherence = _clean(body.get("adherence"), 30)
            severity = _clean(body.get("side_effect_severity") or "none", 20)
            if outcome not in ALLOWED_OUTCOMES or adherence not in ALLOWED_ADHERENCE or severity not in ALLOWED_SEVERITY:
                raise ValueError("Choose a valid treatment outcome, adherence level and side-effect severity.")
            before = body.get("symptom_score_before")
            now = body.get("symptom_score_now")
            before = None if before in (None, "") else int(before)
            now = None if now in (None, "") else int(now)
            if before is not None and not 0 <= before <= 10:
                raise ValueError("Baseline symptom score must be between 0 and 10.")
            if now is not None and not 0 <= now <= 10:
                raise ValueError("Current symptom score must be between 0 and 10.")
            if before is None or now is None:
                raise ValueError("Please enter both baseline and current symptom scores.")
            _ensure_hospital_schema()
            with _db() as conn:
                row = conn.execute(f"""
                    SELECT patient_key FROM {SCHEMA}.prescription_index
                    WHERE facility_id=%s AND prescription_id=%s AND registration_hash=%s AND phone_hash=%s
                """, (_clean(os.getenv("RXDESK_FACILITY_ID"), 100) or "default", prescription_id, registration_hash, phone_hash)).fetchone()
                if not row:
                    return jsonify(error="This prescription could not be verified for the signed-in mobile number."), 404
                patient_key = bytes(row[0])
                drug = conn.execute(f"""
                    SELECT 1 FROM {SCHEMA}.prescription_drugs
                    WHERE prescription_id=%s AND drug_index=%s
                """, (prescription_id, drug_index)).fetchone()
                if not drug:
                    return jsonify(error="The selected medicine was not found on this prescription."), 404

                feedback_id = str(uuid.uuid4())
                raw_submission = _clean(body.get("submission_id"), 40)
                try:
                    submission_id = str(uuid.UUID(raw_submission)) if raw_submission else str(uuid.uuid4())
                except ValueError:
                    submission_id = str(uuid.uuid4())
                payload = {
                    "overall_outcome": outcome,
                    "symptom_score_before": before,
                    "symptom_score_now": now,
                    "adherence": adherence,
                    "side_effects": bool(body.get("side_effects")),
                    "side_effect_severity": severity,
                    "side_effect_details": _clean(body.get("side_effect_details"), 1500),
                    "stopped_medicine": bool(body.get("stopped_medicine")),
                    "urgent_care": bool(body.get("urgent_care")),
                    "research_consent": bool(body.get("research_consent")),
                    "consent_notice_version": "2026-12-v1"
                }
                encrypted = _cipher().encrypt(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
                conn.execute(f"""
                    INSERT INTO {SCHEMA}.feedback
                        (feedback_id, client_submission_id, prescription_id, drug_index, patient_key,
                         overall_outcome, symptom_score_before, symptom_score_now, adherence,
                         side_effects, side_effect_severity, stopped_medicine, urgent_care,
                         research_consent, payload_ciphertext)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (client_submission_id) DO NOTHING
                """, (
                    feedback_id, submission_id, prescription_id, drug_index, patient_key,
                    outcome, before, now, adherence, bool(body.get("side_effects")), severity,
                    bool(body.get("stopped_medicine")), bool(body.get("urgent_care")),
                    bool(body.get("research_consent")), encrypted
                ))
                conn.execute(f"""
                    INSERT INTO {SCHEMA}.patient_consents
                        (consent_id, patient_key, prescription_id, purpose, notice_version, granted, method)
                    VALUES (%s,%s,%s,'deidentified_research_analytics','2026-12-v1',%s,'patient_portal')
                """, (str(uuid.uuid4()), patient_key, prescription_id, bool(body.get("research_consent"))))
                if severity == "severe" or bool(body.get("urgent_care")):
                    alert_payload = _cipher().encrypt(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
                    conn.execute(f"""
                        INSERT INTO {SCHEMA}.safety_alerts
                            (alert_id, feedback_id, prescription_id, patient_key, severity, payload_ciphertext)
                        VALUES (%s,%s,%s,%s,%s,%s)
                    """, (
                        str(uuid.uuid4()), feedback_id, prescription_id, patient_key,
                        "urgent" if bool(body.get("urgent_care")) else "review_required", alert_payload
                    ))
            return jsonify(
                saved=True,
                message="Feedback received. A severe reaction or urgent-care report is flagged for hospital review.",
                emergency_note="Do not wait for this portal if you need urgent medical help. Go to the emergency department or call 112."
            ), 201
        except (ValueError, TypeError) as exc:
            return jsonify(error=str(exc) or "Check the feedback form and try again."), 400
        except Exception:
            app.logger.exception("Patient treatment feedback could not be saved")
            return jsonify(error="Feedback could not be saved. Please try again or contact the hospital help desk."), 503

    @app.get("/hospital-admin")
    def hospital_admin_portal():
        error = _admin_error()
        if error:
            return error
        return render_template("admin_hospital.html")

    @app.get("/api/hospital-admin/departments")
    def hospital_admin_departments():
        error = _admin_error()
        if error:
            return error
        try:
            _ensure_hospital_schema()
            with _db() as conn:
                rows = conn.execute(f"SELECT DISTINCT department FROM {SCHEMA}.prescription_index WHERE facility_id=%s ORDER BY department", (_clean(os.getenv("RXDESK_FACILITY_ID"), 100) or "default",)).fetchall()
            return jsonify(items=[row[0] for row in rows])
        except Exception:
            app.logger.exception("Hospital department list unavailable")
            return jsonify(error="Hospital data is not configured."), 503

    @app.get("/api/hospital-admin/opds")
    def hospital_admin_opds():
        error = _admin_error()
        if error:
            return error
        department = _clean(request.args.get("department"), 120)
        _ensure_hospital_schema()
        if not department:
            return jsonify(items=[])
        with _db() as conn:
            rows = conn.execute(f"SELECT DISTINCT opd FROM {SCHEMA}.prescription_index WHERE facility_id=%s AND department=%s ORDER BY opd", (_clean(os.getenv("RXDESK_FACILITY_ID"), 100) or "default", department)).fetchall()
        return jsonify(items=[row[0] for row in rows])

    @app.get("/api/hospital-admin/doctors")
    def hospital_admin_doctors():
        error = _admin_error()
        if error:
            return error
        department = _clean(request.args.get("department"), 120)
        opd = _clean(request.args.get("opd"), 120)
        _ensure_hospital_schema()
        if not department or not opd:
            return jsonify(items=[])
        with _db() as conn:
            rows = conn.execute(f"""
                SELECT DISTINCT doctor_name FROM {SCHEMA}.prescription_index
                WHERE facility_id=%s AND department=%s AND opd=%s ORDER BY doctor_name
            """, (_clean(os.getenv("RXDESK_FACILITY_ID"), 100) or "default", department, opd)).fetchall()
        return jsonify(items=[row[0] for row in rows])

    @app.get("/api/hospital-admin/patients")
    def hospital_admin_patients():
        error = _admin_error()
        if error:
            return error
        department = _clean(request.args.get("department"), 120)
        opd = _clean(request.args.get("opd"), 120)
        doctor = _clean(request.args.get("doctor"), 160)
        _ensure_hospital_schema()
        if not department:
            return jsonify(error="Select a department first."), 400
        clauses = ["facility_id=%s", "department=%s"]
        params: list[Any] = [_clean(os.getenv("RXDESK_FACILITY_ID"), 100) or "default", department]
        if opd:
            clauses.append("opd=%s"); params.append(opd)
        if doctor:
            clauses.append("doctor_name=%s"); params.append(doctor)
        where = " AND ".join(clauses)
        with _db() as conn:
            rows = conn.execute(f"""
                SELECT patient_key, COUNT(*) AS prescription_count, MAX(created_at) AS last_visit,
                       MIN(created_at) AS first_visit
                FROM {SCHEMA}.prescription_index
                WHERE {where}
                GROUP BY patient_key
                ORDER BY last_visit DESC LIMIT 500
            """, params).fetchall()
        return jsonify(items=[{
            "patient_ref": bytes(row[0]).hex(),
            "label": "Patient " + bytes(row[0]).hex()[:8].upper(),
            "prescription_count": int(row[1]),
            "last_visit": row[2].isoformat(),
            "first_visit": row[3].isoformat()
        } for row in rows])

    @app.get("/api/hospital-admin/patient/<patient_ref>")
    def hospital_admin_patient_detail(patient_ref):
        error = _admin_error()
        if error:
            return error
        try:
            patient_key = bytes.fromhex(patient_ref)
            if len(patient_key) != 32:
                raise ValueError()
            _ensure_hospital_schema()
            with _db() as conn:
                rx_rows = conn.execute(f"""
                    SELECT prescription_id, created_at, department, opd, doctor_name
                    FROM {SCHEMA}.prescription_index
                    WHERE patient_key=%s ORDER BY created_at DESC LIMIT 100
                """, (patient_key,)).fetchall()
                feedback_rows = conn.execute(f"""
                    SELECT feedback_id, prescription_id, drug_index, payload_ciphertext, created_at
                    FROM {SCHEMA}.feedback WHERE patient_key=%s ORDER BY created_at DESC LIMIT 200
                """, (patient_key,)).fetchall()
            prescriptions = []
            for row in rx_rows:
                try:
                    detail = get_prescription(str(row[0]))
                    prescriptions.append({
                        "prescription_id": str(row[0]),
                        "created_at": row[1].isoformat(),
                        "department": row[2], "opd": row[3], "doctor": row[4],
                        "record": detail.get("prescription") or {}
                    })
                except Exception:
                    continue
            feedback = []
            for row in feedback_rows:
                try:
                    details = json.loads(_cipher().decrypt(bytes(row[3])).decode("utf-8"))
                    feedback.append({
                        "feedback_id": str(row[0]), "prescription_id": str(row[1]),
                        "drug_index": int(row[2]), "created_at": row[4].isoformat(),
                        "details": details
                    })
                except Exception:
                    continue
            return jsonify(patient_ref=patient_ref, prescriptions=prescriptions, feedback=feedback)
        except ValueError:
            return jsonify(error="Invalid patient reference."), 400
        except Exception:
            app.logger.exception("Hospital patient record could not be loaded")
            return jsonify(error="Patient record is temporarily unavailable."), 503

    @app.get("/api/hospital-admin/safety-alerts")
    def hospital_admin_safety_alerts():
        error = _admin_error()
        if error:
            return error
        try:
            _ensure_hospital_schema()
            with _db() as conn:
                rows = conn.execute(f"""
                    SELECT a.alert_id, a.feedback_id, a.prescription_id, a.patient_key, a.severity, a.status, a.created_at
                    FROM {SCHEMA}.safety_alerts a
                    JOIN {SCHEMA}.prescription_index i ON i.prescription_id=a.prescription_id
                    WHERE i.facility_id=%s ORDER BY a.created_at DESC LIMIT 200
                """, (_clean(os.getenv("RXDESK_FACILITY_ID"), 100) or "default",)).fetchall()
            return jsonify(items=[{
                "alert_id": str(row[0]), "feedback_id": str(row[1]),
                "prescription_id": str(row[2]), "patient_ref": bytes(row[3]).hex(),
                "severity": row[4], "status": row[5], "created_at": row[6].isoformat()
            } for row in rows])
        except Exception:
            app.logger.exception("Hospital safety alert queue unavailable")
            return jsonify(error="Safety alert queue is temporarily unavailable."), 503

    @app.post("/api/hospital-admin/safety-alerts/<uuid:alert_id>/acknowledge")
    def hospital_admin_acknowledge_alert(alert_id):
        if not _same_origin_request():
            return jsonify(error="Invalid request origin."), 403
        error = _admin_error()
        if error:
            return error
        try:
            _ensure_hospital_schema()
            with _db() as conn:
                result = conn.execute(f"""
                    UPDATE {SCHEMA}.safety_alerts
                    SET status='reviewed', reviewed_at=NOW()
                    WHERE alert_id=%s AND status='open'
                """, (str(alert_id),))
                if result.rowcount == 0:
                    return jsonify(message="Alert was already reviewed or does not exist."), 200
            return jsonify(updated=True)
        except Exception:
            app.logger.exception("Hospital safety alert status could not be updated")
            return jsonify(error="Could not update alert status."), 503

    @app.get("/api/hospital-admin/analytics")
    def hospital_admin_analytics():
        error = _admin_error()
        if error:
            return error
        department = _clean(request.args.get("department"), 120)
        from_date = _clean(request.args.get("from"), 10)
        to_date = _clean(request.args.get("to"), 10)
        clauses = ["f.research_consent IS TRUE"]
        params: list[Any] = []
        if department:
            clauses.append("i.department=%s"); params.append(department)
        if from_date:
            clauses.append("i.created_at >= %s::date"); params.append(from_date)
        if to_date:
            clauses.append("i.created_at < (%s::date + INTERVAL '1 day')"); params.append(to_date)
        where = " AND ".join(clauses)
        try:
            _ensure_hospital_schema()
            with _db() as conn:
                rows = conn.execute(f"""
                    SELECT i.department, d.generic_name, d.indication,
                           COUNT(DISTINCT f.patient_key) AS respondents,
                           COUNT(f.feedback_id) AS feedback_count,
                           COUNT(f.feedback_id) FILTER (WHERE f.overall_outcome IN ('much_better','better')) AS improved,
                           COUNT(f.feedback_id) FILTER (WHERE f.overall_outcome IN ('worse','much_worse')) AS worsened,
                           COUNT(f.feedback_id) FILTER (WHERE f.side_effects IS TRUE) AS side_effect_reports,
                           COUNT(f.feedback_id) FILTER (WHERE f.side_effect_severity='severe' OR f.urgent_care IS TRUE) AS serious_reports,
                           AVG((f.symptom_score_before - f.symptom_score_now)::NUMERIC) AS mean_score_change,
                           AVG(CASE WHEN f.adherence='all' THEN 1.0 ELSE 0.0 END) AS full_adherence_rate,
                           COUNT(f.feedback_id) FILTER (WHERE f.stopped_medicine IS TRUE) AS stopped_count
                    FROM {SCHEMA}.prescription_drugs d
                    JOIN {SCHEMA}.prescription_index i ON i.prescription_id=d.prescription_id
                    JOIN {SCHEMA}.feedback f
                      ON f.prescription_id=d.prescription_id AND f.drug_index=d.drug_index
                    WHERE {where}
                    GROUP BY i.department, d.generic_name, d.indication
                    ORDER BY respondents DESC, d.generic_name
                    LIMIT 300
                """, params).fetchall()
            items = []
            for row in rows:
                n = int(row[3] or 0)
                improved = int(row[4] or 0)
                p = improved / n if n else 0
                # Wilson 95% interval for the observed improved proportion.
                z = 1.96
                denominator = 1 + (z*z/n) if n else 1
                centre = (p + z*z/(2*n)) / denominator if n else 0
                margin = (z * ((p*(1-p)/n + z*z/(4*n*n)) ** 0.5)) / denominator if n else 0
                items.append({
                    "department": row[0], "drug": row[1], "indication": row[2] or "", "research_respondents": int(row[3] or 0),
                    "feedback_count": n, "improved": improved,
                    "improved_percent": round(p*100, 1) if n else None,
                    "improved_ci95_low": round(max(0, centre-margin)*100, 1) if n else None,
                    "improved_ci95_high": round(min(1, centre+margin)*100, 1) if n else None,
                    "worsened": int(row[5] or 0),
                    "side_effect_reports": int(row[6] or 0),
                    "serious_reports": int(row[7] or 0),
                    "mean_symptom_score_change": round(float(row[8]), 2) if row[8] is not None else None,
                    "full_adherence_percent": round(float(row[9]) * 100, 1) if row[9] is not None else None,
                    "stopped_count": int(row[10] or 0),
                    "stopped_percent": round(int(row[10] or 0) / n * 100, 1) if n else None
                })
            return jsonify(
                items=items,
                basis="Only feedback explicitly opted into de-identified research analytics is included.",
                interpretation="Exploratory observational, patient-reported outcomes. These results do not establish that a drug caused improvement. Compare like indications and adjust for baseline severity, comorbidity, concomitant treatment, adherence and follow-up."
            )
        except Exception:
            app.logger.exception("Hospital drug outcome analytics unavailable")
            return jsonify(error="Outcome analytics are temporarily unavailable."), 503


def register_hospital_portal(app):
    register_routes(app)
