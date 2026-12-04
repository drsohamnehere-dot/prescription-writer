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
    const { data, error } = await client.rpc("amend_prescription", {
      p_prescription_id: body.prescription_id,
      p_amendment_reason: body.amendment_reason,
      p_items: body.items,
    });
    if (error) throw error;
    return jsonResponse({ result: data });
  } catch (error) {
    return jsonResponse({ error: error instanceof Error ? error.message : "Could not amend prescription." }, 400);
  }
});
