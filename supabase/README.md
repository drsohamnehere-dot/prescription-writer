# Supabase implementation foundation

`migrations/` contains the schema, scoped workflow functions, and daily pilot analytics rollup. The responsive doctor, patient, and admin browser app is in `../web/`. No hospital Supabase project or credentials are connected, so none of this has been deployed.

## Access model

| User | Access in this foundation |
| --- | --- |
| Doctor | Reads records from their assigned OPD that they issued. Prescription writes must go through a trusted endpoint that checks the caller's staff membership. |
| Department/facility admin or auditor | Reads identifiable records within their assigned scope. |
| Analyst | Reads only pre-aggregated outcome rows in assigned scope; rows with fewer than 20 responses are hidden. |
| Patient | Reads records linked to their authenticated account and may submit one feedback response per medicine on an open invitation. An urgent or severe report creates a human-review alert in the scoped care-team queue. |
| Anonymous visitor | No patient or prescription access. |

The registration number is an identifier, not a password. Patient access must verify a one-time code sent to a phone already on the hospital record. If a phone is missing or shared, use an assisted hospital workflow; do not make registration number alone sufficient. The `patient_auth_links` table must only be populated after server-side verification of both the patient match and OTP. Return the same response for matched and unmatched lookup attempts to reduce record enumeration.

The phone table stores ciphertext and a keyed lookup digest. Keep encryption keys in a secrets manager, rotate them, and never expose the phone table or Supabase secret/service-role key to browser code. Supabase documents that secret/service-role keys bypass RLS, so any endpoint using one must check the authenticated caller, facility/department/OPD membership, patient match, and requested operation itself. [Supabase API key guidance](https://supabase.com/docs/guides/getting-started/api-keys) · [Supabase RLS guidance](https://supabase.com/docs/guides/database/postgres/row-level-security)

## Required server workflows

1. **Staff sign-in and membership provisioning:** create individual staff accounts, scope them to facility/department/OPD, and disable access promptly when roles change.
2. **Patient verification:** accept registration number and phone, rate-limit attempts, send OTP only to the stored verified phone, expire codes, use generic responses, then link the verified account to the patient. Provide an assisted route for patients without a suitable phone.
3. **Prescription issue/amendment:** `register_patient`, `issue_prescription`, and `amend_prescription` verify the signed-in doctor's active assignment. Issuing and amendment writes are atomic; issued versions and medicine rows are append-only. A correction creates a new signed version with a reason.
4. **Feedback invite and response:** an invite is created only when the clinician records the approved follow-up notice and a clinically chosen due date. `submit_patient_feedback` checks ownership and invitation state, stores one response per medicine, logs submission, and creates a clinical follow-up alert for urgent symptoms or a severe side effect. The alert queue requires human review; it does not notify the patient or diagnose/recommend treatment.
5. **Analytics rollup:** `refresh_analytics_for_day` rebuilds a reporting day, and the `refresh-analytics` Edge Function supports a scheduled refresh. Do not run this on a dashboard request or prescribing path. This SQL worker is for a measured pilot, not the stated million-visit daily production target.
6. **Auditing:** log identifiable record views, exports, prescription changes, role changes, verification attempts, and admin actions. This migration provides the audit table, but read logging must be implemented in the trusted API layer.

## Outcome analysis

Treat feedback as voluntary patient-reported outcome data. The reporting pipeline should show, beside every result, how many patients were eligible, invited, and responding; follow-up timing; and missingness. Compare only records using the same approved symptom scale and indication. Show score-change distributions and before/after values, adherence, treatment start/stop, and side-effect reports. Break down by ingredient, brand where meaningful, strength, dosage form, route, dose, department, OPD, and time period when the cohort is large enough.

The initial RLS rule hides aggregate cells with fewer than 20 responses; scale-based cells also require 20 scored responses. The hospital privacy and clinical governance leads should approve the threshold and any complementary-suppression rules before launch; small cells can still be inferred by subtracting overlapping totals. Do not rank drugs or clinicians from raw feedback or describe these observational reports as proof that a medicine caused an outcome. Route adverse-event reports to a clinical reviewer and report them separately from improvement measures.

## Scale and rollout

The stated 8–10 lakh visits per day is about 800,000–1,000,000 visits daily, or roughly 9–12 visits per second averaged over 24 hours before peak-hour bursts, prescription writes, portal reads, and retries. This migration is not a capacity guarantee. Confirm whether the number is for one facility or a network, model peak concurrency, choose the hosting region and recovery targets with the hospital, and run measured load and restore tests before production. Use pooled connections for backend workloads, keep analytics asynchronous, and partition high-volume tables only after measured access patterns and retention requirements justify it. [Supabase pooling and limits](https://supabase.com/docs/guides/database/connecting-to-postgres/pooling-and-limits)

Before real patient data is loaded, have the hospital privacy/security and clinical governance leads approve notice and consent, identity matching, retention/deletion, access roles, outcome scales, adverse-event escalation, and ABDM scope. MeitY has notified DPDP Rules 2025 with phased commencement dates; confirm which provisions apply at the intended launch date with the hospital's legal/privacy lead. [MeitY DPDP Rules 2025](https://www.meity.gov.in/documents/act-and-policies/digital-personal-data-protection-rules-2025-gDOxUjMtQWa?pageTitle=Digital-Personal-Data-Protection-Rules-2025) · [ABDM Health Data Management Policy](https://abdm.gov.in/publications/policies_regulations/health_data_management_policy)

## Still needed to connect the existing doctor app

- The existing app's repository/source folder and framework.
- A Supabase project configured in the hospital-approved region, with database and Auth settings.
- Confirmation whether 8–10 lakh daily visits refers to one hospital or a wider network, plus expected peak-hour load.
- The pilot facility, department, OPDs, staff roles, and patient identity source.
- Approved language set, feedback timing, symptom scales, adverse-event escalation contact, and privacy suppression policy.
- A reviewed backup, restore, downtime, retention, and operational monitoring plan.
