# CareScript web app

This workspace contains three connected browser experiences in one responsive app:

- **Doctor:** staff sign-in, OPD-scoped patient registration, prescription issuing, immutable signed amendments, and consent-based follow-up invitations.
- **Patient:** mobile-number OTP access, prescription history, browser print/save as PDF, and one feedback response per invited medicine.
- **Admin:** department → OPD → doctor/patient visit drill-down, a clinical follow-up alert queue, and aggregate outcome analysis.

The browser only receives the Supabase publishable/anon key. It never receives the service-role key. Row-level security protects reads; database functions validate and commit prescription writes, amendments, patient feedback, and clinical alert review.

## Local setup

1. Create a Supabase project approved by the hospital, then apply the migrations in `../supabase/migrations/` in filename order.
2. Configure Supabase Auth with an approved SMS provider and the hospital's sign-in settings.
3. Create facility, department, and OPD rows; create individual Auth users; add their `staff_profiles` and scoped `staff_memberships`; load an approved medicine catalogue and outcome scales. Do not use real patient data in development.
4. For local use, copy `public/config.example.json` to `public/config.json` and fill in `supabaseUrl`, the publishable/anon key, the hospital name, and its patient-help phone number. `config.json` is ignored by Git. For a Render build, set `VITE_SUPABASE_URL` and `VITE_SUPABASE_ANON_KEY` as build environment variables; optionally set `VITE_HOSPITAL_NAME` and `VITE_HOSPITAL_PHONE`.
5. Install the dependencies and run the Vite development server from this folder (`npm install`, then `npm run dev`). Do not open `index.html` directly as a file; the app needs to be served over HTTP.
6. Deploy the Edge Functions under `../supabase/functions/` and set `APP_ORIGIN` to the exact portal origin.

The patient chooses their facility, then enters the registration number and the phone already recorded by the hospital. The backend compares a keyed phone digest before requesting an SMS code. The response is generic whether or not the details match. After OTP verification, the server links that Auth user to the record. Registration numbers alone never grant access.

## Supabase function secrets

Configure these as Edge Function secrets, never in `public/config.json` or browser code:

- `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`
- `APP_ORIGIN`
- `CONTACT_ENCRYPTION_KEY`, `CONTACT_LOOKUP_KEY`, `RATE_LIMIT_HMAC_KEY` (each base64-encoded 32-byte key)
- `CONTACT_ENCRYPTION_KEY_VERSION` (starts as `v1`)
- `ANALYTICS_CRON_SECRET` (long random secret used only by the scheduled rollup request)

The OTP request endpoint limits attempts to 60 per IP bucket and 3 per patient-registration bucket per hour. Its rate buckets are HMAC-hashed. Keep an upstream abuse-control layer and replace/extend this mechanism with a measured distributed rate limiter before a large public launch.

## Aggregate reporting

The `refresh-analytics` Edge Function rebuilds the previous 30 reporting days by default. Configure a once-daily scheduler to POST to `/functions/v1/refresh-analytics` with the `x-analytics-cron-secret` header. It also removes OTP rate-limit rows older than seven days.

Each aggregate cell separates medicine/strength, indication, dose band, approved outcome scale, follow-up timing, OPD, and day. It reports consented follow-up invitations whose due date has passed, response count and response rate, treatment start/adherence, perceived improvement, side-effect reports, and score-change distribution. Courses without a consented follow-up invitation are outside this denominator. A cell is hidden until it has at least 20 responses; scale-based cells also need at least 20 scored responses. The hospital must approve this threshold and complementary suppression before launch.

This SQL rollup is a **pilot implementation**, not a capacity plan for 8–10 lakh visits per day. At that volume, move analytics to an isolated warehouse or streaming aggregation path, measure peak concurrency, and keep reporting away from the prescription database workload. The daily volume is roughly 9–12 visits/second averaged across 24 hours, before peaks and patient portal traffic.

## Clinical and operational limits

- Severe side effects or patient-marked urgent symptoms create a scoped alert for human review. The alert queue does not call, text, diagnose, or recommend treatment. Patients are told to contact the hospital or emergency services directly for urgent concerns.
- Feedback is voluntary, observational, and patient-reported. Improvement percentages are not causal drug-effect estimates and should not be used to rank medicines or clinicians.
- Follow-up timing and score scales must be selected by clinical staff for the condition and pilot. The app records the baseline score at prescribing and asks for the same scale later.
- The first interface is English-only. Approve the pilot languages and medical translations with hospital staff before using it with patients.
- Browser print uses the device's print/save-to-PDF function. There is no SMS notification for new feedback invitations yet; patients see invitations after portal sign-in.
- The current migration and UI have not been connected to a live Supabase project or load-tested. Complete security review, backup/restore practice, load/recovery testing, and legal/privacy review before real patient records are entered.
