begin;

create table public.clinical_followup_alerts (
  id uuid primary key default gen_random_uuid(),
  facility_id uuid not null references public.facilities(id) on delete restrict,
  department_id uuid not null,
  opd_id uuid not null,
  encounter_id uuid not null references public.encounters(id) on delete restrict,
  patient_id uuid not null references public.patients(id) on delete restrict,
  feedback_response_id uuid not null unique references public.feedback_responses(id) on delete restrict,
  severity text not null check (severity in ('urgent_symptoms', 'severe_side_effect')),
  status text not null default 'open' check (status in ('open', 'in_review', 'resolved')),
  triage_note text,
  reviewed_by uuid references auth.users(id) on delete set null,
  reviewed_at timestamptz,
  created_at timestamptz not null default now(),
  foreign key (department_id, facility_id)
    references public.departments(id, facility_id) on delete restrict,
  foreign key (opd_id, department_id)
    references public.opds(id, department_id) on delete restrict
);
create index clinical_followup_alerts_scope_status_idx
  on public.clinical_followup_alerts (facility_id, department_id, opd_id, status, created_at desc);
alter table public.clinical_followup_alerts enable row level security;
create policy clinical_alert_scoped_read on public.clinical_followup_alerts
  for select to authenticated
  using (app_private.can_view_encounter(encounter_id));
revoke all on public.clinical_followup_alerts from anon, authenticated;
grant select on public.clinical_followup_alerts to authenticated;
grant all privileges on public.clinical_followup_alerts to service_role;

-- The server checks patient ownership, invitation state, and the medicine's
-- configured scale, then stores the response and any urgent-review alert in one
-- transaction. The browser cannot insert an unreviewed response directly.
create function public.submit_patient_feedback(
  p_invite_id uuid,
  p_prescription_version_id uuid,
  p_prescription_item_id uuid,
  p_treatment_started text,
  p_adherence text,
  p_perceived_change text,
  p_side_effects_reported boolean,
  p_side_effect_severity text,
  p_side_effect_details text,
  p_stopped_treatment boolean,
  p_stopped_reason text,
  p_urgent_symptoms_reported boolean,
  p_free_text text,
  p_symptom_score_after numeric
)
returns jsonb
language plpgsql security definer
set search_path = ''
as $$
declare
  v_patient_id uuid;
  v_facility_id uuid;
  v_department_id uuid;
  v_opd_id uuid;
  v_encounter_id uuid;
  v_scale_id uuid;
  v_response_id uuid;
  v_alert_id uuid;
  v_severity text;
begin
  if auth.uid() is null then
    raise exception 'Authentication required';
  end if;
  select fi.patient_id, e.facility_id, e.department_id, e.opd_id, e.id, mi.outcome_scale_id
    into v_patient_id, v_facility_id, v_department_id, v_opd_id, v_encounter_id, v_scale_id
  from public.feedback_invites fi
  join public.prescription_versions pv on pv.id = fi.prescription_version_id
  join public.prescriptions rx on rx.id = pv.prescription_id
  join public.encounters e on e.id = rx.encounter_id
  join public.prescription_items mi
    on mi.prescription_version_id = pv.id and mi.id = p_prescription_item_id
  where fi.id = p_invite_id
    and fi.prescription_version_id = p_prescription_version_id
    and fi.patient_id = e.patient_id
    and (fi.expires_at is null or fi.expires_at > now())
    and fi.closed_at is null
  for update of fi;

  if v_patient_id is null or not app_private.has_patient_link(v_patient_id) then
    raise exception 'Feedback invitation is not available for this account';
  end if;
  if p_side_effects_reported is false then
    p_side_effect_severity := 'none';
    p_side_effect_details := null;
  end if;
  if p_side_effects_reported and coalesce(p_side_effect_severity, 'unknown') = 'none' then
    p_side_effect_severity := 'unknown';
  end if;

  insert into public.feedback_responses (
    invite_id, prescription_version_id, prescription_item_id,
    outcome_scale_id, treatment_started, adherence, symptom_score_after,
    perceived_change, side_effects_reported, side_effect_severity,
    side_effect_details, stopped_treatment, stopped_reason,
    urgent_symptoms_reported, free_text, submitted_by
  ) values (
    p_invite_id, p_prescription_version_id, p_prescription_item_id,
    v_scale_id, p_treatment_started, p_adherence, p_symptom_score_after,
    p_perceived_change, p_side_effects_reported, coalesce(p_side_effect_severity, 'unknown'),
    nullif(left(btrim(coalesce(p_side_effect_details, '')), 1200), ''),
    p_stopped_treatment, nullif(left(btrim(coalesce(p_stopped_reason, '')), 500), ''),
    p_urgent_symptoms_reported, nullif(left(btrim(coalesce(p_free_text, '')), 2000), ''), auth.uid()
  ) returning id into v_response_id;

  if p_urgent_symptoms_reported or (p_side_effects_reported and p_side_effect_severity = 'severe') then
    v_severity := case when p_urgent_symptoms_reported then 'urgent_symptoms' else 'severe_side_effect' end;
    insert into public.clinical_followup_alerts (
      facility_id, department_id, opd_id, encounter_id, patient_id, feedback_response_id, severity
    ) values (
      v_facility_id, v_department_id, v_opd_id, v_encounter_id, v_patient_id, v_response_id, v_severity
    ) returning id into v_alert_id;
  end if;

  insert into public.audit_events (
    actor_user_id, facility_id, action, resource_type, resource_id
  ) values (
    auth.uid(), v_facility_id, 'feedback.submitted', 'patient', v_patient_id
  );
  return jsonb_build_object('response_id', v_response_id, 'clinical_alert_id', v_alert_id);
end;
$$;

create function public.review_clinical_alert(
  p_alert_id uuid,
  p_status text,
  p_triage_note text
)
returns void
language plpgsql security definer
set search_path = ''
as $$
declare
  v_encounter_id uuid;
  v_facility_id uuid;
begin
  if auth.uid() is null or p_status not in ('in_review', 'resolved') then
    raise exception 'Invalid alert update';
  end if;
  select encounter_id, facility_id into v_encounter_id, v_facility_id
  from public.clinical_followup_alerts where id = p_alert_id for update;
  if v_encounter_id is null or not app_private.can_view_encounter(v_encounter_id) then
    raise exception 'Not authorized to review this alert';
  end if;
  if p_status = 'resolved' and nullif(btrim(coalesce(p_triage_note, '')), '') is null then
    raise exception 'A clinical review note is required before resolving';
  end if;
  update public.clinical_followup_alerts
    set status = p_status,
        triage_note = nullif(left(btrim(coalesce(p_triage_note, '')), 2000), ''),
        reviewed_by = auth.uid(),
        reviewed_at = now()
  where id = p_alert_id;
  insert into public.audit_events (
    actor_user_id, facility_id, action, resource_type, resource_id
  ) values (
    auth.uid(), v_facility_id, 'clinical_alert.reviewed', 'clinical_alert', p_alert_id
  );
end;
$$;

drop policy if exists feedback_responses_patient_insert on public.feedback_responses;
revoke insert on public.feedback_responses from authenticated;
revoke all on function public.submit_patient_feedback(
  uuid, uuid, uuid, text, text, text, boolean, text, text, boolean, text, boolean, text, numeric
) from public, anon;
revoke all on function public.review_clinical_alert(uuid, text, text) from public, anon;
grant execute on function public.submit_patient_feedback(
  uuid, uuid, uuid, text, text, text, boolean, text, text, boolean, text, boolean, text, numeric
) to authenticated;
grant execute on function public.review_clinical_alert(uuid, text, text) to authenticated;

commit;
