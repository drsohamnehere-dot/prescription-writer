-- DoctorDesk hospital portal schema.
-- Run this migration with the Supabase SQL editor or migration runner.
-- The application uses a private backend PostgreSQL connection; do not expose
-- rxdesk_hospital in the Supabase Data API's exposed schemas.

CREATE SCHEMA IF NOT EXISTS rxdesk_hospital;

CREATE TABLE IF NOT EXISTS rxdesk_hospital.prescription_index (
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
);
CREATE INDEX IF NOT EXISTS rxdesk_hospital_patient_lookup_idx
    ON rxdesk_hospital.prescription_index (facility_id, registration_hash, phone_hash, created_at DESC);
CREATE INDEX IF NOT EXISTS rxdesk_hospital_admin_filter_idx
    ON rxdesk_hospital.prescription_index (facility_id, department, opd, doctor_name, created_at DESC);
CREATE INDEX IF NOT EXISTS rxdesk_hospital_patient_key_idx
    ON rxdesk_hospital.prescription_index (patient_key, created_at DESC);

CREATE TABLE IF NOT EXISTS rxdesk_hospital.prescription_drugs (
    prescription_id UUID NOT NULL REFERENCES rxdesk_hospital.prescription_index(prescription_id) ON DELETE CASCADE,
    drug_index SMALLINT NOT NULL,
    generic_name TEXT NOT NULL,
    display_name TEXT,
    strength TEXT,
    dose_text TEXT,
    indication TEXT NOT NULL DEFAULT '',
    route_frequency TEXT,
    duration_text TEXT,
    PRIMARY KEY (prescription_id, drug_index)
);
CREATE INDEX IF NOT EXISTS rxdesk_hospital_drug_idx
    ON rxdesk_hospital.prescription_drugs (generic_name, indication, prescription_id);

CREATE TABLE IF NOT EXISTS rxdesk_hospital.feedback (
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
      REFERENCES rxdesk_hospital.prescription_drugs(prescription_id, drug_index) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS rxdesk_hospital_feedback_analysis_idx
    ON rxdesk_hospital.feedback (prescription_id, drug_index, research_consent, created_at DESC);

CREATE TABLE IF NOT EXISTS rxdesk_hospital.patient_consents (
    consent_id UUID PRIMARY KEY,
    patient_key BYTEA NOT NULL,
    prescription_id UUID NOT NULL,
    purpose TEXT NOT NULL,
    notice_version TEXT NOT NULL,
    granted BOOLEAN NOT NULL,
    method TEXT NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS rxdesk_hospital.safety_alerts (
    alert_id UUID PRIMARY KEY,
    feedback_id UUID NOT NULL,
    prescription_id UUID NOT NULL,
    patient_key BYTEA NOT NULL,
    severity TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    payload_ciphertext BYTEA NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    reviewed_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS rxdesk_hospital_safety_alerts_idx
    ON rxdesk_hospital.safety_alerts (status, created_at DESC);

CREATE TABLE IF NOT EXISTS rxdesk_hospital.otp_rate_limits (
    key_hash BYTEA PRIMARY KEY,
    window_started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    attempts INTEGER NOT NULL DEFAULT 1
);

-- Keep portal records out of direct browser access. The Flask backend uses the
-- dedicated server-side database connection and performs access checks itself.
ALTER TABLE rxdesk_hospital.prescription_index ENABLE ROW LEVEL SECURITY;
ALTER TABLE rxdesk_hospital.prescription_drugs ENABLE ROW LEVEL SECURITY;
ALTER TABLE rxdesk_hospital.feedback ENABLE ROW LEVEL SECURITY;
ALTER TABLE rxdesk_hospital.patient_consents ENABLE ROW LEVEL SECURITY;
ALTER TABLE rxdesk_hospital.safety_alerts ENABLE ROW LEVEL SECURITY;
ALTER TABLE rxdesk_hospital.otp_rate_limits ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON SCHEMA rxdesk_hospital FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA rxdesk_hospital FROM PUBLIC;
