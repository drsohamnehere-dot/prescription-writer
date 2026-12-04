begin;

create table public.staff_profiles (
  user_id uuid primary key references auth.users(id) on delete restrict,
  full_name text not null,
  professional_id text,
  specialization text,
  preferred_language text not null default 'en',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
alter table public.staff_profiles enable row level security;
create policy staff_profiles_scoped_read on public.staff_profiles
  for select to authenticated
  using (
    user_id = auth.uid()
    or exists (
      select 1 from public.staff_memberships sm
      where sm.user_id = staff_profiles.user_id and sm.is_active
        and app_private.can_manage_membership_scope(
          sm.facility_id, sm.department_id, sm.opd_id
        )
    )
  );
revoke all on public.staff_profiles from anon, authenticated;
grant select on public.staff_profiles to authenticated;
grant all privileges on public.staff_profiles to service_role;

create table public.patient_access_attempts (
  id bigint generated always as identity primary key,
  bucket_hash bytea not null,
  attempted_at timestamptz not null default now()
);
create index patient_access_attempts_bucket_time_idx
  on public.patient_access_attempts (bucket_hash, attempted_at desc);
create index patient_access_attempts_time_idx
  on public.patient_access_attempts (attempted_at);
alter table public.patient_access_attempts enable row level security;
revoke all on public.patient_access_attempts from anon, authenticated;
grant all privileges on public.patient_access_attempts to service_role;
grant usage, select on sequence public.patient_access_attempts_id_seq to service_role;

create function public.reserve_patient_access_attempt(
  p_ip_bucket bytea,
  p_patient_bucket bytea
)
returns boolean
language plpgsql security definer
set search_path = ''
as $$
declare
  v_ip_lock bigint;
  v_patient_lock bigint;
  v_ip_count integer;
  v_patient_count integer;
begin
  if p_ip_bucket is null or p_patient_bucket is null then
    raise exception 'Rate limit bucket is required';
  end if;
  v_ip_lock := pg_catalog.hashtext(pg_catalog.encode(p_ip_bucket, 'hex'))::bigint;
  v_patient_lock := pg_catalog.hashtext(pg_catalog.encode(p_patient_bucket, 'hex'))::bigint;
  if v_ip_lock <= v_patient_lock then
    perform pg_catalog.pg_advisory_xact_lock(v_ip_lock);
    if v_patient_lock <> v_ip_lock then perform pg_catalog.pg_advisory_xact_lock(v_patient_lock); end if;
  else
    perform pg_catalog.pg_advisory_xact_lock(v_patient_lock);
    perform pg_catalog.pg_advisory_xact_lock(v_ip_lock);
  end if;
  select count(*)::integer into v_ip_count from public.patient_access_attempts
  where bucket_hash = p_ip_bucket and attempted_at >= now() - interval '1 hour';
  select count(*)::integer into v_patient_count from public.patient_access_attempts
  where bucket_hash = p_patient_bucket and attempted_at >= now() - interval '1 hour';
  if v_ip_count >= 60 or v_patient_count >= 3 then
    return false;
  end if;
  insert into public.patient_access_attempts (bucket_hash)
  values (p_ip_bucket), (p_patient_bucket);
  return true;
end;
$$;
revoke all on function public.reserve_patient_access_attempt(bytea, bytea) from public, anon, authenticated;
grant execute on function public.reserve_patient_access_attempt(bytea, bytea) to service_role;

create function public.cleanup_patient_access_attempts()
returns integer
language plpgsql security definer
set search_path = ''
as $$
declare
  v_deleted integer;
begin
  delete from public.patient_access_attempts
  where attempted_at < now() - interval '7 days';
  get diagnostics v_deleted = row_count;
  return v_deleted;
end;
$$;
revoke all on function public.cleanup_patient_access_attempts() from public, anon, authenticated;
grant execute on function public.cleanup_patient_access_attempts() to service_role;

-- Registration is atomic. Existing patient details are not silently overwritten.
create function public.register_patient(
  p_facility_id uuid,
  p_department_id uuid,
  p_opd_id uuid,
  p_registration_number text,
  p_full_name text,
  p_date_of_birth date,
  p_sex_at_birth text,
  p_preferred_language text,
  p_phone_ciphertext bytea,
  p_phone_lookup_digest bytea,
  p_encryption_key_version text
)
returns uuid
language plpgsql security definer
set search_path = ''
as $$
declare
  v_patient_id uuid;
begin
  if auth.uid() is null then
    raise exception 'Authentication required';
  end if;
  if nullif(btrim(p_registration_number), '') is null
     or nullif(btrim(p_full_name), '') is null then
    raise exception 'Registration number and patient name are required';
  end if;
  if not exists (
    select 1 from public.staff_memberships sm
    where sm.user_id = auth.uid() and sm.is_active and sm.role = 'doctor'
      and sm.facility_id = p_facility_id
      and sm.department_id = p_department_id
      and (sm.opd_id is null or sm.opd_id = p_opd_id)
  ) then
    raise exception 'Not authorized for this OPD';
  end if;
  if (p_phone_ciphertext is null) <> (p_phone_lookup_digest is null)
     or (p_phone_ciphertext is not null and p_encryption_key_version is null) then
    raise exception 'Invalid contact details';
  end if;

  insert into public.patients (
    facility_id, registration_number, full_name, date_of_birth,
    sex_at_birth, preferred_language
  ) values (
    p_facility_id, btrim(p_registration_number), btrim(p_full_name),
    p_date_of_birth, p_sex_at_birth, p_preferred_language
  ) on conflict (facility_id, registration_number) do nothing
    returning id into v_patient_id;

  if v_patient_id is null then
    select p.id into v_patient_id from public.patients p
    where p.facility_id = p_facility_id
      and p.registration_number = btrim(p_registration_number);
    insert into public.audit_events (
      actor_user_id, facility_id, action, resource_type, resource_id
    ) values (
      auth.uid(), p_facility_id, 'patient.lookup', 'patient', v_patient_id
    );
    return v_patient_id;
  end if;

  if p_phone_ciphertext is not null then
    insert into public.patient_contact_methods (
      patient_id, method, value_ciphertext, lookup_digest,
      encryption_key_version, is_primary
    ) values (
      v_patient_id, 'phone', p_phone_ciphertext, p_phone_lookup_digest,
      p_encryption_key_version, true
    );
  end if;
  insert into public.audit_events (
    actor_user_id, facility_id, action, resource_type, resource_id
  ) values (
    auth.uid(), p_facility_id, 'patient.registered', 'patient', v_patient_id
  );
  return v_patient_id;
end;
$$;

-- All encounter, prescription, version, item, consent, invitation, and audit
-- writes commit together. Issued rows are never edited in place.
create function public.issue_prescription(
  p_facility_id uuid,
  p_department_id uuid,
  p_opd_id uuid,
  p_patient_id uuid,
  p_diagnosis_code text,
  p_diagnosis_display text,
  p_items jsonb,
  p_feedback_consented boolean default false,
  p_feedback_notice_version text default null,
  p_feedback_language_code text default 'en',
  p_feedback_due_at timestamptz default null
)
returns jsonb
language plpgsql security definer
set search_path = ''
as $$
declare
  v_encounter_id uuid;
  v_prescription_id uuid;
  v_version_id uuid;
  v_invite_id uuid;
  v_item_count integer;
  v_inserted_count integer;
begin
  if auth.uid() is null then
    raise exception 'Authentication required';
  end if;
  if not exists (
    select 1 from public.staff_memberships sm
    where sm.user_id = auth.uid() and sm.is_active and sm.role = 'doctor'
      and sm.facility_id = p_facility_id
      and sm.department_id = p_department_id
      and (sm.opd_id is null or sm.opd_id = p_opd_id)
  ) then
    raise exception 'Not authorized for this OPD';
  end if;
  if not exists (
    select 1 from public.patients p
    where p.id = p_patient_id and p.facility_id = p_facility_id
  ) then
    raise exception 'Patient not found in this facility';
  end if;
  if jsonb_typeof(p_items) <> 'array' then
    raise exception 'Medicine list must be an array';
  end if;
  select count(*) into v_item_count from jsonb_array_elements(p_items);
  if v_item_count < 1 or v_item_count > 50 then
    raise exception 'Prescription must contain between 1 and 50 medicines';
  end if;
  if exists (
    select 1
    from jsonb_to_recordset(p_items) as x(medicine_id uuid)
    left join public.medicine_catalog m on m.id = x.medicine_id and m.is_active
    where m.id is null
  ) then
    raise exception 'A selected medicine is unavailable';
  end if;
  if p_feedback_consented and
     (nullif(btrim(p_feedback_notice_version), '') is null or p_feedback_due_at is null
      or p_feedback_due_at <= now()) then
    raise exception 'Feedback notice and future follow-up date are required';
  end if;

  insert into public.encounters (
    facility_id, department_id, opd_id, patient_id,
    clinician_user_id, diagnosis_code, diagnosis_display
  ) values (
    p_facility_id, p_department_id, p_opd_id, p_patient_id,
    auth.uid(), p_diagnosis_code, p_diagnosis_display
  ) returning id into v_encounter_id;

  insert into public.prescriptions (encounter_id, status, created_by)
  values (v_encounter_id, 'issued', auth.uid())
  returning id into v_prescription_id;

  insert into public.prescription_versions (
    prescription_id, version_number, status, authored_by, signed_by, signed_at
  ) values (
    v_prescription_id, 1, 'issued', auth.uid(), auth.uid(), now()
  ) returning id into v_version_id;

  insert into public.prescription_items (
    prescription_version_id, medicine_id, outcome_scale_id, baseline_symptom_score,
    dose_amount, dose_unit,
    frequency_per_day, duration_days, quantity, route, schedule_text, instructions
  )
  select
    v_version_id, x.medicine_id, x.outcome_scale_id, x.baseline_symptom_score,
    x.dose_amount, x.dose_unit,
    x.frequency_per_day, x.duration_days, x.quantity, x.route,
    x.schedule_text, x.instructions
  from jsonb_to_recordset(p_items) as x(
    medicine_id uuid, outcome_scale_id uuid, baseline_symptom_score numeric,
    dose_amount numeric, dose_unit text,
    frequency_per_day numeric, duration_days integer, quantity numeric,
    route text, schedule_text text, instructions text
  );
  get diagnostics v_inserted_count = row_count;
  if v_inserted_count <> v_item_count then
    raise exception 'Could not save all prescription medicines';
  end if;

  if p_feedback_consented then
    insert into public.patient_consent_records (
      patient_id, purpose, notice_version, language_code, granted, recorded_by
    ) values (
      p_patient_id, 'treatment_followup', p_feedback_notice_version,
      p_feedback_language_code, true, auth.uid()
    );
    insert into public.feedback_invites (
      prescription_version_id, patient_id, followup_due_at, expires_at
    ) values (
      v_version_id, p_patient_id, p_feedback_due_at, p_feedback_due_at + interval '60 days'
    ) returning id into v_invite_id;
  end if;

  insert into public.audit_events (
    actor_user_id, facility_id, action, resource_type, resource_id
  ) values (
    auth.uid(), p_facility_id, 'prescription.issued', 'prescription', v_prescription_id
  );

  return jsonb_build_object(
    'encounter_id', v_encounter_id,
    'prescription_id', v_prescription_id,
    'prescription_version_id', v_version_id,
    'feedback_invite_id', v_invite_id
  );
end;
$$;

create function public.amend_prescription(
  p_prescription_id uuid,
  p_amendment_reason text,
  p_items jsonb
)
returns jsonb
language plpgsql security definer
set search_path = ''
as $$
declare
  v_facility_id uuid;
  v_department_id uuid;
  v_opd_id uuid;
  v_status text;
  v_encounter_id uuid;
  v_version_id uuid;
  v_previous_version_id uuid;
  v_version_number integer;
  v_item_count integer;
  v_inserted_count integer;
begin
  if auth.uid() is null then
    raise exception 'Authentication required';
  end if;
  if nullif(btrim(p_amendment_reason), '') is null or length(p_amendment_reason) > 500 then
    raise exception 'A short amendment reason is required';
  end if;
  if jsonb_typeof(p_items) <> 'array' then
    raise exception 'Medicine list must be an array';
  end if;
  select count(*) into v_item_count from jsonb_array_elements(p_items);
  if v_item_count < 1 or v_item_count > 50 then
    raise exception 'Prescription must contain between 1 and 50 medicines';
  end if;

  select e.id, e.facility_id, e.department_id, e.opd_id, p.status
    into v_encounter_id, v_facility_id, v_department_id, v_opd_id, v_status
  from public.prescriptions p
  join public.encounters e on e.id = p.encounter_id
  where p.id = p_prescription_id
  for update of p;
  if v_encounter_id is null then
    raise exception 'Prescription not found';
  end if;
  if v_status not in ('issued', 'amended') then
    raise exception 'Only an active signed prescription can be amended';
  end if;
  if not exists (
    select 1 from public.staff_memberships sm
    where sm.user_id = auth.uid() and sm.is_active and sm.role = 'doctor'
      and sm.facility_id = v_facility_id
      and sm.department_id = v_department_id
      and (sm.opd_id is null or sm.opd_id = v_opd_id)
  ) then
    raise exception 'Not authorized to amend this prescription';
  end if;
  if exists (
    select 1 from jsonb_to_recordset(p_items) as x(medicine_id uuid)
    left join public.medicine_catalog m on m.id = x.medicine_id and m.is_active
    where m.id is null
  ) then
    raise exception 'A selected medicine is unavailable';
  end if;

  select id, version_number + 1 into v_previous_version_id, v_version_number
  from public.prescription_versions
  where prescription_id = p_prescription_id
  order by version_number desc limit 1;
  if v_previous_version_id is null then
    raise exception 'No previous prescription version exists';
  end if;

  insert into public.prescription_versions (
    prescription_id, version_number, status, authored_by, signed_by,
    signed_at, amendment_reason, supersedes_version_id
  ) values (
    p_prescription_id, v_version_number, 'amended', auth.uid(), auth.uid(),
    now(), btrim(p_amendment_reason), v_previous_version_id
  ) returning id into v_version_id;

  insert into public.prescription_items (
    prescription_version_id, medicine_id, outcome_scale_id, baseline_symptom_score,
    dose_amount, dose_unit,
    frequency_per_day, duration_days, quantity, route, schedule_text, instructions
  )
  select
    v_version_id, x.medicine_id, x.outcome_scale_id, x.baseline_symptom_score,
    x.dose_amount, x.dose_unit,
    x.frequency_per_day, x.duration_days, x.quantity, x.route,
    x.schedule_text, x.instructions
  from jsonb_to_recordset(p_items) as x(
    medicine_id uuid, outcome_scale_id uuid, baseline_symptom_score numeric,
    dose_amount numeric, dose_unit text,
    frequency_per_day numeric, duration_days integer, quantity numeric,
    route text, schedule_text text, instructions text
  );
  get diagnostics v_inserted_count = row_count;
  if v_inserted_count <> v_item_count then
    raise exception 'Could not save all prescription medicines';
  end if;

  update public.prescriptions set status = 'amended', updated_at = now()
  where id = p_prescription_id;
  insert into public.audit_events (
    actor_user_id, facility_id, action, resource_type, resource_id,
    metadata
  ) values (
    auth.uid(), v_facility_id, 'prescription.amended', 'prescription', p_prescription_id,
    jsonb_build_object('version_id', v_version_id, 'reason', btrim(p_amendment_reason))
  );
  return jsonb_build_object('prescription_id', p_prescription_id, 'prescription_version_id', v_version_id, 'version_number', v_version_number);
end;
$$;

create function public.log_record_access(
  p_action text,
  p_resource_type text,
  p_resource_id uuid
)
returns void
language plpgsql security definer
set search_path = ''
as $$
declare
  v_facility_id uuid;
  v_patient_id uuid;
  v_allowed boolean := false;
begin
  if auth.uid() is null then
    raise exception 'Authentication required';
  end if;
  if p_action not in ('patient.portal_opened', 'doctor.patient_opened', 'admin.visit_listed', 'admin.visit_opened', 'admin.alert_listed', 'feedback.submitted') then
    raise exception 'Unsupported audit action';
  end if;

  if p_resource_type = 'patient' then
    select facility_id into v_facility_id from public.patients where id = p_resource_id;
    v_allowed := found and app_private.can_view_patient(p_resource_id);
  elsif p_resource_type = 'encounter' then
    select facility_id, patient_id into v_facility_id, v_patient_id
    from public.encounters where id = p_resource_id;
    v_allowed := found and (app_private.can_view_encounter(p_resource_id)
      or app_private.has_patient_link(v_patient_id));
  elsif p_resource_type = 'prescription' then
    select e.facility_id, e.patient_id into v_facility_id, v_patient_id
    from public.prescriptions p
    join public.encounters e on e.id = p.encounter_id
    where p.id = p_resource_id;
    v_allowed := found and (app_private.can_view_patient(v_patient_id)
      or exists (
        select 1 from public.encounters e
        join public.prescriptions p on p.encounter_id = e.id
        where p.id = p_resource_id and app_private.can_view_encounter(e.id)
      ));
  else
    raise exception 'Unsupported audit resource';
  end if;

  if not v_allowed then
    raise exception 'Not authorized to log this record';
  end if;
  insert into public.audit_events (
    actor_user_id, facility_id, action, resource_type, resource_id
  ) values (
    auth.uid(), v_facility_id, p_action, p_resource_type, p_resource_id
  );
end;
$$;

revoke all on function public.register_patient(
  uuid, uuid, uuid, text, text, date, text, text, bytea, bytea, text
) from public, anon;
revoke all on function public.issue_prescription(
  uuid, uuid, uuid, uuid, text, text, jsonb, boolean, text, text, timestamptz
) from public, anon;
revoke all on function public.amend_prescription(uuid, text, jsonb) from public, anon;
revoke all on function public.log_record_access(text, text, uuid) from public, anon;
grant execute on function public.register_patient(
  uuid, uuid, uuid, text, text, date, text, text, bytea, bytea, text
) to authenticated;
grant execute on function public.issue_prescription(
  uuid, uuid, uuid, uuid, text, text, jsonb, boolean, text, text, timestamptz
) to authenticated;
grant execute on function public.amend_prescription(uuid, text, jsonb) to authenticated;
grant execute on function public.log_record_access(text, text, uuid) to authenticated;

commit;
