import { bearerToken, jsonResponse, preflight } from "../_shared/http.ts";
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
    const { data, error } = await client.rpc("issue_prescription", {
      p_facility_id: body.facility_id,
      p_department_id: body.department_id,
      p_opd_id: body.opd_id,
      p_patient_id: body.patient_id,
      p_diagnosis_code: body.diagnosis_code || null,
      p_diagnosis_display: body.diagnosis_display || null,
      p_items: body.items,
      p_feedback_consented: Boolean(body.feedback_consented),
      p_feedback_notice_version: body.feedback_notice_version || null,
      p_feedback_language_code: body.feedback_language_code || "en",
      p_feedback_due_at: body.feedback_due_at || null,
    });
    if (error) throw error;
    return jsonResponse({ result: data });
  } catch (error) {
    return jsonResponse({ error: error instanceof Error ? error.message : "Could not issue prescription." }, 400);
  }
});
