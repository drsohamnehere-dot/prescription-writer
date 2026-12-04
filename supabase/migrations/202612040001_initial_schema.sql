-- Supabase schema foundation for the prescription writer pilot.
-- Apply only to a non-production Supabase project after review. This migration
-- intentionally grants clients read access through RLS and patient feedback
-- submission; prescription creation and patient identity linking belong behind
-- trusted server endpoints.

begin;

create schema if not exists app_private;
revoke all on schema app_private from public, anon, authenticated;

create table public.facilities (
  id uuid primary key default gen_random_uuid(),
  code text not null unique,
  name text not null,
  timezone text not null default 'Asia/Kolkata',
  created_at timestamptz not null default now()
);

create table public.departments (
  id uuid primary key default gen_random_uuid(),
  facility_id uuid not null references public.facilities(id) on delete restrict,
  code text not null,
  name text not null,
  created_at timestamptz not null default now(),
  unique (facility_id, code),
  unique (id, facility_id)
);

create table public.opds (
  id uuid primary key default gen_random_uuid(),
  department_id uuid not null,
  code text not null,
  name text not null,
  created_at timestamptz not null default now(),
  foreign key (department_id) references public.departments(id) on delete restrict,
  unique (department_id, code),
  unique (id, department_id)
);

-- Memberships are provisioned by hospital administrators, never by the client.
-- A NULL opd_id grants department-wide scope; otherwise access is OPD-scoped.
create table public.staff_memberships (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete restrict,
  facility_id uuid not null references public.facilities(id) on delete restrict,
  department_id uuid not null,
  opd_id uuid,
  role text not null check (role in (
    'doctor', 'department_admin', 'facility_admin', 'analyst', 'auditor'
  )),
  is_active boolean not null default true,
  created_at timestamptz not null default now(),
  foreign key (department_id, facility_id)
    references public.departments(id, facility_id) on delete restrict,
  foreign key (opd_id, department_id)
    references public.opds(id, department_id) on delete restrict
);
create unique index staff_membership_opd_unique_idx
  on public.staff_memberships (user_id, facility_id, department_id, opd_id, role)
  where opd_id is not null;
create unique index staff_membership_department_unique_idx
  on public.staff_memberships (user_id, facility_id, department_id, role)
  where opd_id is null;

create table public.patients (
  id uuid primary key default gen_random_uuid(),
  facility_id uuid not null references public.facilities(id) on delete restrict,
  registration_number text not null,
  full_name text not null,
  date_of_birth date,
  sex_at_birth text,
  preferred_language text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (facility_id, registration_number),
  unique (id, facility_id)
);

-- Contact details stay out of normal client queries. The server stores a
-- ciphertext plus a keyed lookup digest; encryption keys must live outside DB.
create table public.patient_contact_methods (
  id uuid primary key default gen_random_uuid(),
  patient_id uuid not null references public.patients(id) on delete restrict,
  method text not null check (method in ('phone')),
  value_ciphertext bytea not null,
  lookup_digest bytea not null,
  encryption_key_version text not null,
  is_primary boolean not null default false,
  verified_at timestamptz,
  created_at timestamptz not null default now()
);
create index patient_contact_lookup_digest_idx
  on public.patient_contact_methods (lookup_digest);

-- Links are written only after a server-side OTP check against the hospital's
-- already-verified contact method. Never accept a patient_id from the browser.
create table public.patient_auth_links (
  user_id uuid not null references auth.users(id) on delete restrict,
  patient_id uuid not null references public.patients(id) on delete restrict,
  linked_at timestamptz not null default now(),
  primary key (user_id, patient_id)
);
create index patient_auth_links_patient_idx
  on public.patient_auth_links (patient_id, user_id);

create table public.patient_consent_records (
  id uuid primary key default gen_random_uuid(),
  patient_id uuid not null references public.patients(id) on delete restrict,
  purpose text not null check (purpose in (
    'portal_access', 'treatment_followup', 'research_use'
  )),
  notice_version text not null,
  language_code text not null,
  granted boolean not null,
  recorded_at timestamptz not null default now(),
  withdrawn_at timestamptz,
  recorded_by uuid references auth.users(id) on delete set null
);

create table public.encounters (
  id uuid primary key default gen_random_uuid(),
  facility_id uuid not null references public.facilities(id) on delete restrict,
  department_id uuid not null,
  opd_id uuid not null,
  patient_id uuid not null,
  clinician_user_id uuid not null references auth.users(id) on delete restrict,
  diagnosis_code text,
  diagnosis_display text,
  seen_at timestamptz not null default now(),
  created_at timestamptz not null default now(),
  foreign key (department_id, facility_id)
    references public.departments(id, facility_id) on delete restrict,
  foreign key (opd_id, department_id)
    references public.opds(id, department_id) on delete restrict,
  foreign key (patient_id, facility_id)
    references public.patients(id, facility_id) on delete restrict,
  unique (id, patient_id)
);
create index encounters_patient_seen_idx
  on public.encounters (patient_id, seen_at desc);
create index encounters_scope_seen_idx
  on public.encounters (facility_id, department_id, opd_id, seen_at desc);
create index encounters_clinician_seen_idx
  on public.encounters (clinician_user_id, seen_at desc);

create table public.medicine_catalog (
  id uuid primary key default gen_random_uuid(),
  ingredient_name text not null,
  brand_name text,
  strength text not null,
  dosage_form text not null,
  route text not null,
  catalog_code text,
  is_active boolean not null default true,
  created_at timestamptz not null default now(),
  unique (ingredient_name, brand_name, strength, dosage_form, route)
);

create table public.prescriptions (
  id uuid primary key default gen_random_uuid(),
  encounter_id uuid not null references public.encounters(id) on delete restrict,
  status text not null default 'draft' check (status in (
    'draft', 'issued', 'amended', 'cancelled'
  )),
  created_by uuid not null references auth.users(id) on delete restrict,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index prescriptions_encounter_idx on public.prescriptions (encounter_id, created_at desc);

create table public.prescription_versions (
  id uuid primary key default gen_random_uuid(),
  prescription_id uuid not null references public.prescriptions(id) on delete restrict,
  version_number integer not null check (version_number > 0),
  status text not null check (status in ('draft', 'issued', 'amended', 'cancelled')),
  authored_by uuid not null references auth.users(id) on delete restrict,
  signed_by uuid references auth.users(id) on delete restrict,
  signed_at timestamptz,
  amendment_reason text,
  supersedes_version_id uuid,
  created_at timestamptz not null default now(),
  foreign key (supersedes_version_id, prescription_id)
    references public.prescription_versions(id, prescription_id) on delete restrict,
  check ((status = 'draft' and signed_at is null and signed_by is null) or status <> 'draft'),
  check ((status in ('issued', 'amended') and signed_at is not null and signed_by is not null)
         or status not in ('issued', 'amended')),
  unique (prescription_id, version_number),
  unique (id, prescription_id)
);

create table public.prescription_items (
  id uuid primary key default gen_random_uuid(),
  prescription_version_id uuid not null
    references public.prescription_versions(id) on delete restrict,
  medicine_id uuid not null references public.medicine_catalog(id) on delete restrict,
  outcome_scale_id uuid,
  baseline_symptom_score numeric(8, 2),
  dose_amount numeric(12, 4),
  dose_unit text,
  frequency_per_day numeric(6, 2),
  duration_days integer check (duration_days is null or duration_days > 0),
  quantity numeric(12, 3),
  route text not null,
  schedule_text text,
  instructions text,
  created_at timestamptz not null default now(),
  check ((outcome_scale_id is null and baseline_symptom_score is null)
      or (outcome_scale_id is not null and baseline_symptom_score is not null)),
  unique (id, prescription_version_id)
);
create index prescription_items_medicine_idx on public.prescription_items (medicine_id);

-- Scale codes prevent comparisons between unlike symptom measures.
create table public.outcome_scales (
  id uuid primary key default gen_random_uuid(),
  code text not null unique,
  label text not null,
  indication_code text,
  minimum_score numeric(8, 2) not null,
  maximum_score numeric(8, 2) not null,
  lower_score_is_better boolean not null,
  is_active boolean not null default true,
  check (minimum_score < maximum_score)
);
alter table public.prescription_items
  add constraint prescription_items_outcome_scale_fk
  foreign key (outcome_scale_id) references public.outcome_scales(id) on delete restrict;

create table public.feedback_invites (
  id uuid primary key default gen_random_uuid(),
  prescription_version_id uuid not null
    references public.prescription_versions(id) on delete restrict,
  patient_id uuid not null references public.patients(id) on delete restrict,
  invited_at timestamptz not null default now(),
  followup_due_at timestamptz,
  expires_at timestamptz,
  closed_at timestamptz,
  unique (id, prescription_version_id)
);
create index feedback_invites_due_idx
  on public.feedback_invites (followup_due_at) where closed_at is null;

create table public.feedback_responses (
  id uuid primary key default gen_random_uuid(),
  invite_id uuid not null,
  prescription_version_id uuid not null,
  prescription_item_id uuid not null,
  outcome_scale_id uuid references public.outcome_scales(id) on delete restrict,
  treatment_started text not null check (treatment_started in ('yes', 'no', 'unsure')),
  adherence text not null check (adherence in (
    'all', 'most', 'some', 'none', 'not_started', 'unknown'
  )),
  symptom_score_after numeric(8, 2),
  perceived_change text not null check (perceived_change in (
    'much_better', 'somewhat_better', 'same', 'somewhat_worse', 'much_worse', 'unsure'
  )),
  side_effects_reported boolean not null default false,
  side_effect_severity text not null default 'none' check (side_effect_severity in (
    'none', 'mild', 'moderate', 'severe', 'unknown'
  )),
  side_effect_details text,
  stopped_treatment boolean not null default false,
  stopped_reason text,
  urgent_symptoms_reported boolean not null default false,
  free_text text,
  submitted_by uuid not null default auth.uid() references auth.users(id) on delete restrict,
  submitted_at timestamptz not null default now(),
  foreign key (invite_id, prescription_version_id)
    references public.feedback_invites(id, prescription_version_id) on delete restrict,
  foreign key (prescription_item_id, prescription_version_id)
    references public.prescription_items(id, prescription_version_id) on delete restrict,
  check ((outcome_scale_id is null and symptom_score_after is null)
      or (outcome_scale_id is not null and symptom_score_after is not null)),
  unique (invite_id, prescription_item_id)
);
create index feedback_responses_item_submitted_idx
  on public.feedback_responses (prescription_item_id, submitted_at desc);

-- Aggregate rows are populated asynchronously by a reviewed reporting job.
-- Keep them de-identified and suppress small cohorts in the reporting API too.
create table public.analytics_daily_drug_outcomes (
  id uuid primary key default gen_random_uuid(),
  facility_id uuid not null references public.facilities(id) on delete restrict,
  department_id uuid not null,
  opd_id uuid not null,
  medicine_id uuid not null references public.medicine_catalog(id) on delete restrict,
  indication_code text not null default 'unspecified',
  outcome_scale_code text not null default 'none',
  dose_band text not null default 'unspecified',
  followup_day_band text not null default 'unspecified',
  reporting_day date not null,
  eligible_count integer not null default 0 check (eligible_count >= 0),
  invited_count integer not null default 0 check (invited_count >= 0),
  response_count integer not null default 0 check (response_count >= 0),
  started_count integer not null default 0 check (started_count >= 0),
  adherent_count integer not null default 0 check (adherent_count >= 0),
  improved_count integer not null default 0 check (improved_count >= 0),
  adverse_event_count integer not null default 0 check (adverse_event_count >= 0),
  severe_adverse_event_count integer not null default 0 check (severe_adverse_event_count >= 0),
  score_count integer not null default 0 check (score_count >= 0),
  mean_score_change numeric(10, 3),
  score_change_distribution jsonb not null default '{}'::jsonb,
  refreshed_at timestamptz not null default now(),
  foreign key (department_id, facility_id)
    references public.departments(id, facility_id) on delete restrict,
  foreign key (opd_id, department_id)
    references public.opds(id, department_id) on delete restrict,
  check (response_count <= invited_count and invited_count <= eligible_count),
  check (adherent_count <= response_count and improved_count <= response_count),
  check (severe_adverse_event_count <= adverse_event_count and adverse_event_count <= response_count),
  check (score_count <= response_count),
  unique (facility_id, department_id, opd_id, medicine_id, indication_code,
          outcome_scale_code, dose_band, followup_day_band, reporting_day)
);
create index analytics_daily_scope_idx
  on public.analytics_daily_drug_outcomes
    (facility_id, department_id, opd_id, reporting_day desc, medicine_id);

-- Audit records are written by trusted server endpoints. Read access is not
-- granted to browser clients; the hospital audit process owns retention rules.
create table public.audit_events (
  id bigint generated always as identity primary key,
  actor_user_id uuid references auth.users(id) on delete set null,
  facility_id uuid references public.facilities(id) on delete set null,
  action text not null,
  resource_type text not null,
  resource_id uuid,
  request_id text,
  metadata jsonb not null default '{}'::jsonb,
  occurred_at timestamptz not null default now()
);
create index audit_events_scope_time_idx
  on public.audit_events (facility_id, occurred_at desc);

-- Helpers run with a fixed search path and reveal only boolean access checks.
create function app_private.has_patient_link(p_patient_id uuid)
returns boolean
language sql stable security definer
set search_path = ''
as $$
  select exists (
    select 1 from public.patient_auth_links pal
    where pal.patient_id = p_patient_id and pal.user_id = auth.uid()
  );
$$;

create function app_private.has_staff_scope(
  p_facility_id uuid, p_department_id uuid, p_opd_id uuid
)
returns boolean
language sql stable security definer
set search_path = ''
as $$
  select exists (
    select 1 from public.staff_memberships sm
    where sm.user_id = auth.uid() and sm.is_active
      and sm.facility_id = p_facility_id
      and (p_department_id is null or sm.department_id = p_department_id)
      and (p_opd_id is null or sm.opd_id is null or sm.opd_id = p_opd_id)
  );
$$;

create function app_private.can_manage_membership_scope(
  p_facility_id uuid, p_department_id uuid, p_opd_id uuid
)
returns boolean
language sql stable security definer
set search_path = ''
as $$
  select exists (
    select 1 from public.staff_memberships sm
    where sm.user_id = auth.uid() and sm.is_active
      and sm.facility_id = p_facility_id
      and sm.department_id = p_department_id
      and (sm.opd_id is null or sm.opd_id = p_opd_id)
      and sm.role in ('department_admin', 'facility_admin', 'auditor')
  );
$$;

create function app_private.can_view_encounter(p_encounter_id uuid)
returns boolean
language sql stable security definer
set search_path = ''
as $$
  select exists (
    select 1
    from public.encounters e
    join public.staff_memberships sm
      on sm.user_id = auth.uid()
     and sm.facility_id = e.facility_id
     and sm.department_id = e.department_id
     and (sm.opd_id is null or sm.opd_id = e.opd_id)
     and sm.is_active
    where e.id = p_encounter_id
      and (
        sm.role in ('department_admin', 'facility_admin', 'auditor')
        or (sm.role = 'doctor' and e.clinician_user_id = sm.user_id)
      )
  );
$$;

create function app_private.can_view_patient(p_patient_id uuid)
returns boolean
language sql stable security definer
set search_path = ''
as $$
  select app_private.has_patient_link(p_patient_id)
    or exists (
      select 1 from public.encounters e
      where e.patient_id = p_patient_id
        and app_private.can_view_encounter(e.id)
    );
$$;

create function app_private.can_view_analytics(
  p_facility_id uuid, p_department_id uuid, p_opd_id uuid
)
returns boolean
language sql stable security definer
set search_path = ''
as $$
  select exists (
    select 1 from public.staff_memberships sm
    where sm.user_id = auth.uid() and sm.is_active
      and sm.facility_id = p_facility_id
      and sm.department_id = p_department_id
      and (sm.opd_id is null or sm.opd_id = p_opd_id)
      and sm.role in ('analyst', 'department_admin', 'facility_admin', 'auditor')
  );
$$;

create function app_private.reject_immutable_change()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  raise exception 'Issued prescription history is append-only; create a new version.';
end;
$$;

create function app_private.validate_item_outcome_scale()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  v_min numeric(8, 2);
  v_max numeric(8, 2);
  v_active boolean;
begin
  if new.outcome_scale_id is null then
    if new.baseline_symptom_score is not null then
      raise exception 'A baseline score requires an outcome scale';
    end if;
    return new;
  end if;
  select minimum_score, maximum_score, is_active
    into v_min, v_max, v_active
  from public.outcome_scales where id = new.outcome_scale_id;
  if not found or not v_active then
    raise exception 'Outcome scale is not active';
  end if;
  if new.baseline_symptom_score is null
     or new.baseline_symptom_score < v_min
     or new.baseline_symptom_score > v_max then
    raise exception 'Baseline score is outside the selected scale';
  end if;
  return new;
end;
$$;

create function app_private.validate_feedback_scale()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  v_item_scale uuid;
  v_min numeric(8, 2);
  v_max numeric(8, 2);
begin
  select i.outcome_scale_id, s.minimum_score, s.maximum_score
    into v_item_scale, v_min, v_max
  from public.prescription_items i
  left join public.outcome_scales s on s.id = i.outcome_scale_id
  where i.id = new.prescription_item_id
    and i.prescription_version_id = new.prescription_version_id;
  if not found or new.outcome_scale_id is distinct from v_item_scale then
    raise exception 'Feedback must use the scale selected for this medicine';
  end if;
  if new.outcome_scale_id is not null and
     (new.symptom_score_after < v_min or new.symptom_score_after > v_max) then
    raise exception 'Follow-up score is outside the selected scale';
  end if;
  return new;
end;
$$;

create trigger prescription_item_scale_validation
  before insert on public.prescription_items
  for each row execute function app_private.validate_item_outcome_scale();
create trigger feedback_scale_validation
  before insert on public.feedback_responses
  for each row execute function app_private.validate_feedback_scale();

create trigger prescription_versions_are_immutable
  before update or delete on public.prescription_versions
  for each row execute function app_private.reject_immutable_change();
create trigger prescription_items_are_immutable
  before update or delete on public.prescription_items
  for each row execute function app_private.reject_immutable_change();

revoke all on function app_private.has_patient_link(uuid) from public, anon;
revoke all on function app_private.has_staff_scope(uuid, uuid, uuid) from public, anon;
revoke all on function app_private.can_manage_membership_scope(uuid, uuid, uuid) from public, anon;
revoke all on function app_private.can_view_encounter(uuid) from public, anon;
revoke all on function app_private.can_view_patient(uuid) from public, anon;
revoke all on function app_private.can_view_analytics(uuid, uuid, uuid) from public, anon;
revoke all on function app_private.reject_immutable_change() from public, anon, authenticated;
revoke all on function app_private.validate_item_outcome_scale() from public, anon, authenticated;
revoke all on function app_private.validate_feedback_scale() from public, anon, authenticated;
grant usage on schema app_private to authenticated;
grant execute on function app_private.has_patient_link(uuid) to authenticated;
grant execute on function app_private.has_staff_scope(uuid, uuid, uuid) to authenticated;
grant execute on function app_private.can_manage_membership_scope(uuid, uuid, uuid) to authenticated;
grant execute on function app_private.can_view_encounter(uuid) to authenticated;
grant execute on function app_private.can_view_patient(uuid) to authenticated;
grant execute on function app_private.can_view_analytics(uuid, uuid, uuid) to authenticated;

alter table public.facilities enable row level security;
alter table public.departments enable row level security;
alter table public.opds enable row level security;
alter table public.staff_memberships enable row level security;
alter table public.patients enable row level security;
alter table public.patient_contact_methods enable row level security;
alter table public.patient_auth_links enable row level security;
alter table public.patient_consent_records enable row level security;
alter table public.encounters enable row level security;
alter table public.medicine_catalog enable row level security;
alter table public.prescriptions enable row level security;
alter table public.prescription_versions enable row level security;
alter table public.prescription_items enable row level security;
alter table public.outcome_scales enable row level security;
alter table public.feedback_invites enable row level security;
alter table public.feedback_responses enable row level security;
alter table public.analytics_daily_drug_outcomes enable row level security;
alter table public.audit_events enable row level security;

create policy facilities_scoped_read on public.facilities
  for select to authenticated
  using (app_private.has_staff_scope(id, null, null));
create policy departments_scoped_read on public.departments
  for select to authenticated
  using (app_private.has_staff_scope(facility_id, id, null));
create policy opds_scoped_read on public.opds
  for select to authenticated
  using (
    exists (
      select 1 from public.departments d
      where d.id = opds.department_id
        and app_private.has_staff_scope(d.facility_id, d.id, opds.id)
    )
  );
create policy staff_memberships_scoped_read on public.staff_memberships
  for select to authenticated
  using (
    user_id = auth.uid()
    or app_private.can_manage_membership_scope(facility_id, department_id, opd_id)
  );
create policy patients_self_or_care_team_read on public.patients
  for select to authenticated
  using (app_private.can_view_patient(id));
create policy patient_auth_links_self_read on public.patient_auth_links
  for select to authenticated
  using (user_id = auth.uid());
create policy patient_consents_self_or_care_team_read on public.patient_consent_records
  for select to authenticated
  using (app_private.can_view_patient(patient_id));
create policy encounters_scoped_read on public.encounters
  for select to authenticated
  using (app_private.can_view_encounter(id) or app_private.has_patient_link(patient_id));
create policy medicine_catalog_authenticated_read on public.medicine_catalog
  for select to authenticated using (is_active);
create policy prescriptions_scoped_read on public.prescriptions
  for select to authenticated
  using (
    exists (
      select 1 from public.encounters e
      where e.id = encounter_id
        and (app_private.can_view_encounter(e.id) or app_private.has_patient_link(e.patient_id))
    )
  );
create policy prescription_versions_scoped_read on public.prescription_versions
  for select to authenticated
  using (
    exists (
      select 1 from public.prescriptions p
      join public.encounters e on e.id = p.encounter_id
      where p.id = prescription_id
        and (app_private.can_view_encounter(e.id) or app_private.has_patient_link(e.patient_id))
    )
  );
create policy prescription_items_scoped_read on public.prescription_items
  for select to authenticated
  using (
    exists (
      select 1 from public.prescription_versions v
      join public.prescriptions p on p.id = v.prescription_id
      join public.encounters e on e.id = p.encounter_id
      where v.id = prescription_version_id
        and (app_private.can_view_encounter(e.id) or app_private.has_patient_link(e.patient_id))
    )
  );
create policy outcome_scales_authenticated_read on public.outcome_scales
  for select to authenticated using (is_active);
create policy feedback_invites_scoped_read on public.feedback_invites
  for select to authenticated
  using (
    app_private.has_patient_link(patient_id)
    or exists (
      select 1 from public.prescriptions p
      join public.encounters e on e.id = p.encounter_id
      join public.prescription_versions v on v.prescription_id = p.id
      where v.id = prescription_version_id and app_private.can_view_encounter(e.id)
    )
  );
create policy feedback_responses_scoped_read on public.feedback_responses
  for select to authenticated
  using (
    exists (
      select 1 from public.feedback_invites fi
      where fi.id = invite_id and app_private.has_patient_link(fi.patient_id)
    )
    or exists (
      select 1 from public.feedback_invites fi
      join public.prescription_versions v on v.id = fi.prescription_version_id
      join public.prescriptions p on p.id = v.prescription_id
      join public.encounters e on e.id = p.encounter_id
      where fi.id = feedback_responses.invite_id
        and app_private.can_view_encounter(e.id)
    )
  );
create policy feedback_responses_patient_insert on public.feedback_responses
  for insert to authenticated
  with check (
    submitted_by = auth.uid()
    and exists (
      select 1
      from public.feedback_invites fi
      join public.prescription_versions v on v.id = fi.prescription_version_id
      join public.prescriptions p on p.id = v.prescription_id
      join public.encounters e on e.id = p.encounter_id
      where fi.id = feedback_responses.invite_id
        and fi.prescription_version_id = feedback_responses.prescription_version_id
        and fi.patient_id = e.patient_id
        and app_private.has_patient_link(fi.patient_id)
        and (fi.expires_at is null or fi.expires_at > now())
        and fi.closed_at is null
    )
  );
create policy analytics_scoped_read on public.analytics_daily_drug_outcomes
  for select to authenticated
  using (
    response_count >= 20
    and (outcome_scale_code = 'none' or score_count >= 20)
    and app_private.can_view_analytics(facility_id, department_id, opd_id)
  );

-- Clients receive read-only access to clinical records. Trusted endpoints
-- perform identity linking and prescription writes after explicit checks.
revoke all on public.facilities, public.departments, public.opds,
  public.staff_memberships, public.patients, public.patient_contact_methods,
  public.patient_auth_links, public.patient_consent_records, public.encounters,
  public.medicine_catalog, public.prescriptions, public.prescription_versions,
  public.prescription_items, public.outcome_scales, public.feedback_invites,
  public.feedback_responses, public.analytics_daily_drug_outcomes,
  public.audit_events from anon, authenticated;
grant select on public.facilities, public.departments, public.opds,
  public.staff_memberships, public.patients, public.patient_auth_links,
  public.patient_consent_records, public.encounters, public.medicine_catalog,
  public.prescriptions, public.prescription_versions, public.prescription_items,
  public.outcome_scales, public.feedback_invites, public.feedback_responses,
  public.analytics_daily_drug_outcomes to authenticated;
grant insert (
  invite_id, prescription_version_id, prescription_item_id, outcome_scale_id,
  treatment_started, adherence, symptom_score_after,
  perceived_change, side_effects_reported, side_effect_severity,
  side_effect_details, stopped_treatment, stopped_reason,
  urgent_symptoms_reported, free_text
) on public.feedback_responses to authenticated;

-- The service-role key bypasses RLS. Use it only in trusted server endpoints
-- that perform their own caller, role, patient, and scope checks.
grant all privileges on public.facilities, public.departments, public.opds,
  public.staff_memberships, public.patients, public.patient_contact_methods,
  public.patient_auth_links, public.patient_consent_records, public.encounters,
  public.medicine_catalog, public.prescriptions, public.prescription_versions,
  public.prescription_items, public.outcome_scales, public.feedback_invites,
  public.feedback_responses, public.analytics_daily_drug_outcomes,
  public.audit_events to service_role;
grant usage, select on all sequences in schema public to service_role;

-- Do not expose encrypted phone details or access logs to browser clients.
revoke all on public.patient_contact_methods, public.audit_events from anon, authenticated;

commit;
