import { jsonResponse, preflight } from "../_shared/http.ts";
import { adminClient } from "../_shared/supabase.ts";

function todayInIndia(): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit",
  }).format(new Date());
}

Deno.serve(async (request) => {
  const early = preflight(request);
  if (early) return early;
  const expected = Deno.env.get("ANALYTICS_CRON_SECRET");
  if (!expected || request.headers.get("x-analytics-cron-secret") !== expected) {
    return jsonResponse({ error: "Unauthorized" }, 401);
  }
  try {
    const body = await request.json().catch(() => ({}));
    const daysBack = Math.min(60, Math.max(1, Number(body.days_back ?? 30)));
    const localToday = todayInIndia();
    const admin = adminClient();
    const { error: cleanupError } = await admin.rpc("cleanup_patient_access_attempts");
    if (cleanupError) throw cleanupError;
    const refreshed: Array<{ day: string; rows: number }> = [];
    for (let offset = daysBack - 1; offset >= 0; offset--) {
      const date = new Date(`${localToday}T00:00:00Z`);
      date.setUTCDate(date.getUTCDate() - offset);
      const day = date.toISOString().slice(0, 10);
      const { data, error } = await admin.rpc("refresh_analytics_for_day", { p_reporting_day: day });
      if (error) throw error;
      refreshed.push({ day, rows: Number(data ?? 0) });
    }
    return jsonResponse({ refreshed_days: refreshed.length, rows_written: refreshed.reduce((sum, item) => sum + item.rows, 0) });
  } catch {
    return jsonResponse({ error: "Analytics refresh failed." }, 500);
  }
});
