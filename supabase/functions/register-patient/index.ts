import { bearerToken, jsonResponse, preflight } from "../_shared/http.ts";
import { encryptPhone } from "../_shared/crypto.ts";
import { userClient } from "../_shared/supabase.ts";

Deno.serve(async (request) => {
  const early = preflight(request);
  if (early) return early;
  try {
    const token = bearerToken(request);
    if (!token) return jsonResponse({ error: "Sign in required." }, 401);
    const body = await request.json();
    const client = userClient(token);
    const { data: authResult, error: authError } = await client.auth.getUser(token);
    if (authError || !authResult.user) return jsonResponse({ error: "Sign in required." }, 401);
    const phone = String(body.phone ?? "").trim();
    const encrypted = phone ? await encryptPhone(phone) : { ciphertext: null, digest: null };
    const { data: patientId, error } = await client.rpc("register_patient", {
      p_facility_id: body.facility_id,
      p_department_id: body.department_id,
      p_opd_id: body.opd_id,
      p_registration_number: body.registration_number,
      p_full_name: body.full_name,
      p_date_of_birth: body.date_of_birth || null,
      p_sex_at_birth: body.sex_at_birth || null,
      p_preferred_language: body.preferred_language || "en",
      p_phone_ciphertext: encrypted.ciphertext,
      p_phone_lookup_digest: encrypted.digest,
      p_encryption_key_version: phone ? (Deno.env.get("CONTACT_ENCRYPTION_KEY_VERSION") ?? "v1") : null,
    });
    if (error) throw error;
    return jsonResponse({ patient_id: patientId });
  } catch (error) {
    return jsonResponse({ error: error instanceof Error ? error.message : "Could not register patient." }, 400);
  }
});
