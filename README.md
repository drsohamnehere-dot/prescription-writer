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

- `POST /api/analyze` — requires the clinical access token; runs analysis and saves the complete submitted case plus generated result in the encrypted clinical database.
- `POST /api/prescriptions` — encrypt and save/upsert a clinician-reviewed prescription, optionally linked to its analysis case. Supply the clinical access token in `X-RxDesk-Clinical-Token`.
- `GET /admin/analysis-cases` — protected list of saved analysis cases (metadata only).
- `GET /admin/analysis-cases/<case_id>` — protected retrieval/decryption of the complete form snapshot and analysis history.
- `GET /admin/departments` — protected department ranking dashboard.
- `GET /admin/departments/data` — protected aggregate prescription counts.
- `GET /admin/prescriptions/<prescription_id>` — protected retrieval/decryption of one complete prescription.
- `GET /admin/analytics` — aggregate usage analytics dashboard.

## Complete case capture when the clinician analyses

- Before analysis, the clinician must enter the clinical storage access key and confirm they are authorised to store the information and have provided any patient notice/consent required by their institution.
- On each successful `Analyse` action, RxDesk stores the form snapshot (patient-entered fields, typed or transcribed presentation, vitals, examination, history, medicines and clinician notes) and the generated output (AI draft, workbook matches, triage flags and reference status) in `rxdesk_clinical.analysis_cases`.
- The case payload is encrypted with the same application-level Fernet key as prescription records. Repeated analyses within the same encounter append another run to that case record. The final prescription payload stores the related analysis case ID.
- The original audio recording and uploaded clinical image file are not stored. The transcript and any generated image-assessment text are included in the encrypted case record.
- Patient identifiers remain inside the encrypted clinical record; they are not sent to the AI model as part of the form snapshot and are not written to aggregate analytics tables.
- The protected admin case list shows only case references and timestamps. Opening an individual case requires admin authentication. Do not enter real patient data until the institution has approved the deployment, consent/notice, access controls, audit process and backup/retention arrangements.

## Aggregate symptom and search trends

- RxDesk records counts of AI-analysis requests, medicine-catalogue searches, voice-transcription requests, and broad clinical-domain categories (for example respiratory, gastrointestinal, neurological, and musculoskeletal).
- Analytics stores only event type, HTTP outcome, and broad domain tags. It does **not** store exact search phrases, patient narratives, names, contact details, audio, transcripts, or AI-generated answers in the analytics tables.
- Analytics prefers `RXDESK_ANALYTICS_DATABASE_URL`. As a guarded fallback, it can use the separate `rxdesk_analytics` schema inside the RxDesk clinical PostgreSQL database **only when** `RXDESK_ANALYTICS_USE_CLINICAL_DATABASE=true` is set after verifying that database is dedicated to RxDesk and is not shared with NeuroTrade or another project. On Render, if neither approved persistent PostgreSQL connection works, analytics reports an error rather than silently writing to temporary `/tmp` storage.
- These reports show aggregate usage and symptom-category trends, not a patient-by-patient history and not medicine effectiveness. To study treatment response, a clinician must separately record consented follow-up outcomes (such as improved / unchanged / worse, adherence, adverse effects, and follow-up interval). Observed outcomes are not proof that a medicine caused the improvement; proper study design and clinical review are required.

### Privacy and deployment requirements

This is a prototype implementation, not a substitute for a production hospital information system. Before entering real patient information, complete institutional approval, patient notice/consent, a privacy impact assessment, role-based clinician accounts, audit logging, backup and disaster-recovery testing, key rotation, retention/deletion rules, and applicable Indian health-data/legal reviews. The shared clinical write token is a deployment gate, not individual clinician identity or a full role-based access-control system. Do not expose it publicly or embed it in source code. Use HTTPS, restrict database network access, and use a dedicated managed database with encrypted backups.


## WhatsApp patient + doctor integration (feature branch)

The WhatsApp integration is an optional module in the existing Flask application; it does not require a second repository or a separate Render service.

### Routes
- `GET /webhooks/whatsapp` — Meta webhook verification.
- `POST /webhooks/whatsapp` — signed inbound WhatsApp text/audio webhook.
- `GET /admin/whatsapp` — Basic-auth protected configuration status page.

### Render environment variables
Add these to the existing `prescription-writer` Render service after reviewing and merging the feature branch. Never put real values in GitHub.

- `RXDESK_WHATSAPP_ACCESS_TOKEN` — Meta WhatsApp Cloud API access token.
- `RXDESK_WHATSAPP_PHONE_NUMBER_ID` — phone number ID from the Meta WhatsApp API setup.
- `RXDESK_WHATSAPP_VERIFY_TOKEN` — random webhook verification string you choose.
- `RXDESK_WHATSAPP_APP_SECRET` — Meta app secret used to verify webhook signatures.
- `RXDESK_WHATSAPP_DOCTOR_NUMBERS` — comma-separated authorised doctor WhatsApp numbers in international format (digits only is accepted).
- `RXDESK_WHATSAPP_CONSENT_HASH_KEY` — independent long random secret used to HMAC-hash patient phone numbers for consent records.
- `RXDESK_WHATSAPP_GRAPH_VERSION` — optional; defaults to `v26.0`.
- `RXDESK_WHATSAPP_DOCTOR_TEMPLATE_NAME` — required Meta-approved Utility message template for notifying doctors about a new draft.
- `RXDESK_WHATSAPP_DOCTOR_TEMPLATE_LANGUAGE` — optional; defaults to `en` and must match the approved template language.
- `RXDESK_PUBLIC_BASE_URL` — optional; defaults to `https://prescription-writer.onrender.com`.
- `RXDESK_WHATSAPP_TRANSCRIPTION_MODEL` — optional; defaults to `gpt-4o-mini-transcribe`.

The integration reuses the existing `OPENAI_API_KEY`, `RXDESK_CLINICAL_DATABASE_URL`, `RXDESK_PRESCRIPTION_ENCRYPTION_KEY`, and `RXDESK_ADMIN_PASSWORD`. It creates two small tables in the existing dedicated RxDesk clinical PostgreSQL schema: consent records store only an HMAC hash of the WhatsApp sender number, and webhook idempotency records store the WhatsApp message ID and processing status. Full presentation and analysis drafts continue to use the existing encrypted prescription store.

### Meta webhook setup
Set the Meta callback URL to `https://prescription-writer.onrender.com/webhooks/whatsapp`, use the exact same value as `RXDESK_WHATSAPP_VERIFY_TOKEN` in Meta's verify-token field, and subscribe to the `messages` webhook field. Configure the Meta app secret and access token in Render. Use the phone number ID, not the visible phone number.

### Workflows
1. A patient first receives an AI-processing notice. The patient must reply `YES` before text is analysed or a voice note is downloaded/transcribed. `STOP` revokes consent.
2. Consented patient text or voice notes are passed through the existing `/api/analyze` engine and stored through the encrypted clinical store.
3. The allow-listed doctor number(s) receive the analysis draft and record reference on WhatsApp.
4. Before a doctor-submitted case, the allow-listed doctor must send `CONSENT YES`. This records a one-use attestation for 15 minutes that the patient has been informed and consented to the applicable AI processing and sharing. The doctor then sends `DRAFT: <presentation>` or one voice note. Use de-identified presentation text where possible. The attestation is consumed once.
5. The full draft is reviewed in RxDesk. The integration never signs a prescription or automatically sends a prescription or medication instructions to a patient.
6. Phrase-based emergency red flags bypass AI generation and trigger immediate emergency guidance plus an urgent clinician notification. This limited phrase screen is not validated triage and cannot rule out an emergency.

### Important pilot limitations
- This feature must be reviewed and tested on a Meta test number before production.
- Patient WhatsApp messages and voice notes are processed by Meta and, after consent, the configured OpenAI API. Confirm hospital approval, patient notice/consent, contractual safeguards and applicable Indian privacy/health-data requirements before a live pilot.
- Only authorised clinician numbers may use the doctor workflow. The allow-list is a deployment safeguard, not full clinician identity verification. The doctor-submitted workflow also requires a one-use `CONSENT YES` attestation, which expires after 15 minutes. The doctor must use this only after the patient has actually been informed and has consented.
- The current MVP creates clinician-review drafts. It does not provide an approval command in WhatsApp, a patient-facing prescription delivery flow, or appointment booking.
- Create an approved Utility template with exactly this body (three parameters): `RxDesk: A clinician-review draft is ready. Reference: {{1}}. Priority: {{2}}. Review securely: {{3}}. This is an AI draft and requires clinician verification.` Set its template name in `RXDESK_WHATSAPP_DOCTOR_TEMPLATE_NAME` and set the matching language code. The template must be approved by Meta before live use.
- Ensure the existing clinical PostgreSQL database and Fernet encryption key are configured; WhatsApp draft storage fails closed if encrypted storage is unavailable.


## DoctorDesk hospital pilot — doctor, patient and admin portals

This feature branch adds three connected interfaces to the existing Flask project:

- Doctor portal: `/` — records hospital registration number, registered mobile, department, OPD/unit, treating doctor, follow-up date, clinical assessment and medicines. `Analyse presentation` sends the clinical storage token and complete structured form snapshot; `Save prescription to hospital record` stores the clinician-reviewed prescription.
- Patient portal: `/patient` — verifies the mobile number through Supabase phone OTP before looking up prescriptions by hospital registration number. A registration number or phone number alone cannot retrieve a record. Patients can send medicine-specific treatment-response and safety feedback.
- Hospital admin: `/hospital-admin` — department → OPD → doctor → pseudonymous patient list → full authorised patient record and feedback history. The separate outcome analysis tab filters by department/date and groups results by generic drug plus indication. The safety-alert tab shows severe-side-effect / urgent-care reports for hospital review.

### Supabase setup

Create a dedicated Supabase project for this hospital deployment. Do not share its database with NeuroTrade or unrelated applications.

1. In Supabase, enable Phone authentication and configure an approved SMS provider and delivery template as required by your project.
2. Apply `supabase/migrations/202612040001_rxdesk_hospital_portal.sql` in the Supabase SQL Editor or your migration runner. Keep `rxdesk_hospital` private and do not add it to the Supabase Data API's exposed schemas.
3. Configure these values in the server environment (Render), never in browser JavaScript or GitHub:
   - `SUPABASE_URL` — project URL used by Supabase Auth.
   - `SUPABASE_ANON_KEY` — Supabase publishable/anon key used server-side to request and verify phone OTP. It is not the service-role key.
   - `SUPABASE_DB_URL` — dedicated Supabase PostgreSQL connection string. Use a connection method suitable for the app's long-running server and confirm the pooler's transaction/session mode. The app requires TLS.
   - `RXDESK_PRESCRIPTION_ENCRYPTION_KEY` — Fernet key used to encrypt clinical prescription and feedback payloads.
   - `RXDESK_PATIENT_LOOKUP_HMAC_KEY` — a separate random secret (at least 32 characters) used to HMAC registration/mobile lookup values and pseudonymous patient references.
   - `RXDESK_PATIENT_SESSION_SECRET` — a different random secret (at least 32 characters) used to sign short-lived patient sessions.
   - `RXDESK_CLINICAL_WRITE_TOKEN` — temporary shared key for the existing doctor write endpoints.
   - `RXDESK_ADMIN_PASSWORD` — temporary password for the existing and new HTTP Basic-auth admin pages.
   - `RXDESK_FACILITY_ID` — stable identifier for this hospital/facility; defaults to `default`. Keep it unchanged for existing records.
4. Generate the two random session/HMAC secrets independently, for example with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Do not reuse the Fernet key, WhatsApp secrets, or one secret for both purposes.
5. Keep the database connection string and all secrets in Render Environment. Never commit them. Never put a Supabase service-role key in the patient or doctor browser.

The existing `RXDESK_CLINICAL_DATABASE_URL` remains supported for a legacy dedicated PostgreSQL deployment. When `SUPABASE_DB_URL` is set, it is preferred by the clinical data store. Supabase Auth handles SMS OTP; the Flask server uses its dedicated PostgreSQL connection for clinical records. The browser does not query Supabase tables directly.

### Patient access and feedback

- Patient portal sends an SMS OTP through Supabase Auth. A verified, short-lived, HttpOnly, Secure, SameSite=Lax cookie contains only a signed HMAC phone reference.
- The prescription lookup requires both the verified phone HMAC and the HMAC of the hospital registration number, scoped to `RXDESK_FACILITY_ID`. A mismatch returns no clinical record.
- Prescription payloads remain Fernet-encrypted in the existing clinical schema. The hospital index stores only the minimum searchable metadata and keyed HMAC references; it does not store the raw registration number or mobile number.
- Feedback is linked to an individual prescription medicine and captures overall response, symptom score before/current (0–10), adherence, suspected side effects/severity, stopping the medicine, and urgent-care use. Free-text side-effect details are encrypted.
- Every feedback submission is retained for care/service follow-up. A separate optional research-consent checkbox controls inclusion in the aggregate drug-outcome analysis. Research analytics only include feedback where `research_consent=true`.
- Severe side-effect or urgent-care reports are added to the hospital safety queue. This queue requires prompt clinician review and is not an emergency-response service or a replacement for formal PvPI reporting.
- The portal tells patients to seek emergency care directly and not to wait for the software.

### Hospital analytics and interpretation

The research dashboard reports, by department, generic medicine and documented indication:

- Number of distinct research respondents and feedback submissions.
- Proportion reporting improvement (much better/better) and a Wilson 95% confidence interval.
- Mean change in patient-reported symptom score (baseline minus current).
- Full-adherence percentage, worsening reports, side-effect reports, serious/urgent reports, and discontinuation proportion.

These are exploratory observational, patient-reported outcomes. They do not establish drug efficacy or causality. Do not rank medicines or change treatment based on these percentages alone. A valid evaluation needs a prespecified protocol, validated outcomes, appropriate comparator, indication and severity adjustment, follow-up definitions, missing-data handling, clinical/statistical review, and ethics approval where this constitutes human-participant research.

### Pilot security and production blockers

This branch is a pilot implementation, not a validated hospital information system. The current doctor write endpoint still uses a shared clinical token and the admin portal still uses HTTP Basic authentication. These are temporary access gates, not individual clinician identity, MFA, granular roles or a complete audit trail. Before any live patient use, implement named staff accounts and role-based access, MFA, per-record audit logging, formal key/secret rotation and revocation, backup/restore and disaster-recovery testing, retention/deletion rules, a privacy impact assessment, institutional security review and incident-response procedures. Keep the database schema private and database access restricted to the app server.

Do not deploy to a live hospital until the institution approves the workflow, patient notice/consent, research protocol and relevant ethics/IEC requirements, and the applicable Indian privacy/health-data and ABDM requirements. The feature is not an ABDM-certified application or an integrated electronic health record.

The current Render `prescription-writer` service is configured on the free plan and a single instance. This configuration is for development only, not the stated high-volume government-hospital workload. Capacity planning must include production compute, connection pooling, queueing, database sizing/partitioning, monitoring, backups, multi-instance load distribution and peak-load/failover testing before scale-up. No load test or production-readiness certification is claimed by this branch.
