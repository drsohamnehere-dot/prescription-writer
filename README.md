# RxDesk — Prescription Writer AI

A clinician-supervised prescription workspace with multilingual voice capture, editable transcription, clinical reference search, and printable prescriptions.

## Safety
This is a prototype, not a validated diagnostic or prescribing system. Voice transcripts and catalogue matches are prompts for clinician review only. It must not autonomously diagnose or prescribe medicines, doses, or durations. Verify the transcript, allergies, vitals, examination, diagnosis, interactions, contraindications, and current local guidance before signing.

## Deployment
Python Flask app. Build: `pip install -r requirements.txt`. Start: `gunicorn app:app`. Health check: `/health`.

## Voice input
Microphone transcription uses the browser Web Speech API where supported. Browser and language support vary. Review all names, numbers, negations, allergies, and medication details. Do not enter real patient data until privacy, security, consent, and institutional governance reviews are complete.

## Department-wise prescription storage

RxDesk can save a clinician-reviewed prescription before generating its PDF, then rank the 11 configured departments by total prescription volume:

- Medicine
- Surgery
- ENT
- Ophthalmology
- Orthopaedics
- Paediatrics
- Obstetrics & Gynaecology
- Radiology
- Anaesthesia
- Pathology
- Microbiology

The department selector is clinician-controlled. If left on auto-suggest, conservative keyword rules suggest a department; ambiguous cases are marked **Unclassified** and require review. Department counts are sorted by all-time prescription volume (highest first); ties are alphabetical.

### Required Render environment configuration

Configure these values before enabling clinical record storage:

1. `RXDESK_CLINICAL_DATABASE_URL` — connection URL for a **dedicated PostgreSQL database** used only for RxDesk clinical records. Do not reuse the analytics database or another project's database.
2. `RXDESK_PRESCRIPTION_ENCRYPTION_KEY` — a Fernet key used for application-level encryption of the complete prescription JSON payload. Generate one locally after installing requirements:
   ```bash
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```
   Store the generated key securely in Render. Do not commit it to GitHub. Losing or changing this key without a planned key-rotation process makes existing encrypted records unreadable.
3. `RXDESK_CLINICAL_WRITE_TOKEN` — a long, random secret shared only with authorised clinical users. The save endpoint requires it in the `X-RxDesk-Clinical-Token` header.
4. `RXDESK_ADMIN_PASSWORD` — a strong password for the protected admin dashboards and prescription retrieval endpoint.

The clinical database uses TLS and stores the complete JSON record as Fernet-encrypted bytes. Department, record UUID and timestamps remain queryable for aggregate counts. The clinical store intentionally has **no temporary SQLite fallback**: if PostgreSQL or the encryption key is unavailable, saving fails closed and the PDF workflow does not proceed.

### Endpoints

- `POST /api/prescriptions` — encrypt and save/upsert a prescription. Supply the clinical access token in `X-RxDesk-Clinical-Token`.
- `GET /admin/departments` — protected department ranking dashboard.
- `GET /admin/departments/data` — protected aggregate counts.
- `GET /admin/prescriptions/<prescription_id>` — protected retrieval/decryption of one complete record.
- `GET /admin/analytics` — existing usage analytics dashboard.

### Privacy and deployment requirements

This is a prototype implementation, not a substitute for a production hospital information system. Before entering real patient information, complete institutional approval, patient notice/consent, a privacy impact assessment, role-based clinician accounts, audit logging, backup and disaster-recovery testing, key rotation, retention/deletion rules, and applicable Indian health-data/legal reviews. The shared clinical write token is a deployment gate, not individual clinician identity or a full role-based access-control system. Do not expose it publicly or embed it in source code. Use HTTPS, restrict database network access, and use a dedicated managed database with encrypted backups.
