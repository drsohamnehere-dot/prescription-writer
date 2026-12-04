import { jsonResponse, preflight } from "../_shared/http.ts";
import { lookupDigest, normalizePhone, rateBucketHash, sameDigest } from "../_shared/crypto.ts";
import { adminClient, publicClient } from "../_shared/supabase.ts";

const genericMessage = "If the details match a record with a mobile number, a code has been sent.";

Deno.serve(async (request) => {
  const early = preflight(request);
  if (early) return early;
  const startedAt = Date.now();
  try {
    const body = await request.json();
    const facilityId = String(body.facility_id ?? "");
    const registrationNumber = String(body.registration_number ?? "").trim();
    const phoneInput = String(body.phone ?? "").trim();
    const ip = request.headers.get("x-forwarded-for")?.split(",")[0]?.trim() ?? "unknown";
    if (!facilityId || !registrationNumber || registrationNumber.length > 80 || !phoneInput) {
      return jsonResponse({ message: genericMessage });
    }
    const phone = normalizePhone(phoneInput);

    const admin = adminClient();
    const buckets = await Promise.all([
      rateBucketHash(`ip:${ip}`),
      rateBucketHash(`patient:${facilityId}:${registrationNumber.toUpperCase()}`),
    ]);
    const { data: allowed, error: rateError } = await admin.rpc("reserve_patient_access_attempt", {
      p_ip_bucket:buckets[0], p_patient_bucket:buckets[1],
    });
    if (rateError) throw rateError;
    const blocked = !allowed;

    if (!blocked) {
      const { data: patient } = await admin.from("patients")
        .select("id")
        .eq("facility_id", facilityId)
        .eq("registration_number", registrationNumber)
        .maybeSingle();
      if (patient) {
        const { data: contacts } = await admin.from("patient_contact_methods")
          .select("lookup_digest")
          .eq("patient_id", patient.id)
          .eq("method", "phone")
          .eq("is_primary", true);
        const digest = await lookupDigest(phone);
        let match = false;
        for (const contact of contacts ?? []) {
          if (await sameDigest(contact.lookup_digest, digest)) match = true;
        }
        if (match) {
          await publicClient().auth.signInWithOtp({ phone, options: { shouldCreateUser: true } });
        }
      }
    }
    const remaining = 450 - (Date.now() - startedAt);
    if (remaining > 0) await new Promise((resolve) => setTimeout(resolve, remaining));
    return jsonResponse({ message: genericMessage });
  } catch {
    const remaining = 450 - (Date.now() - startedAt);
    if (remaining > 0) await new Promise((resolve) => setTimeout(resolve, remaining));
    return jsonResponse({ message: genericMessage });
  }
});
