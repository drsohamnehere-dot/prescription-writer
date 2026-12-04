import { jsonResponse, preflight } from "../_shared/http.ts";
import { adminClient } from "../_shared/supabase.ts";

Deno.serve(async (request) => {
  const early = preflight(request);
  if (early) return early;
  try {
    const { data, error } = await adminClient().from("facilities")
      .select("id,code,name").order("name").limit(200);
    if (error) throw error;
    return jsonResponse({ facilities: data ?? [] });
  } catch {
    return jsonResponse({ error: "Hospital list is unavailable." }, 503);
  }
});
