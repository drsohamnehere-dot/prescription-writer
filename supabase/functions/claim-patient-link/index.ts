import { bearerToken, jsonResponse, preflight } from "../_shared/http.ts";
import { lookupDigest, normalizePhone, sameDigest } from "../_shared/crypto.ts";
import { adminClient } from "../_shared/supabase.ts";

Deno.serve(async (request) => {
  const early = preflight(request);
  if (early) return early;
  try {
    const token = bearerToken(request);
    if (!token) return jsonResponse({ error: "Sign in with the code first." }, 401);
    const { facility_id, registration_number } = await request.json();
    const facilityId = String(facility_id ?? "");
    const registrationNumber = String(registration_number ?? "").trim();
    if (!facilityId || !registrationNumber) return jsonResponse({ error: "Could not verify this record." }, 400);

    const admin = adminClient();
    const { data: authResult, error: authError } = await admin.auth.getUser(token);
    const user = authResult?.user;
    if (authError || !user?.id || !user.phone || !user.phone_confirmed_at) {
      return jsonResponse({ error: "Verify the code sent to the registered phone." }, 401);
    }

    const { data: patient } = await admin.from("patients")
      .select("id")
      .eq("facility_id", facilityId)
      .eq("registration_number", registrationNumber)
      .maybeSingle();
    if (!patient) return jsonResponse({ error: "Could not verify this record." }, 400);

    const phone = normalizePhone(user.phone);
    const digest = await lookupDigest(phone);
    const { data: contacts } = await admin.from("patient_contact_methods")
      .select("id,lookup_digest")
      .eq("patient_id", patient.id)
      .eq("method", "phone");
    let matchedContact: { id: string } | undefined;
    for (const contact of contacts ?? []) {
      if (await sameDigest(contact.lookup_digest, digest)) matchedContact = contact;
    }
    if (!matchedContact) return jsonResponse({ error: "Could not verify this record." }, 400);

    const { error: linkError } = await admin.from("patient_auth_links")
      .upsert({ user_id: user.id, patient_id: patient.id }, { onConflict: "user_id,patient_id" });
    if (linkError) throw linkError;
    await admin.from("patient_contact_methods")
      .update({ verified_at: new Date().toISOString() })
      .eq("id", matchedContact.id);
    await admin.from("audit_events").insert({
      actor_user_id: user.id,
      facility_id: facilityId,
      action: "patient.portal_linked",
      resource_type: "patient",
      resource_id: patient.id,
    });
    return jsonResponse({ linked: true });
  } catch {
    return jsonResponse({ error: "Could not verify this record." }, 400);
  }
});
