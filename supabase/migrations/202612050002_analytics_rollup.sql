begin;

create index if not exists feedback_invites_due_all_idx
  on public.feedback_invites (followup_due_at);

-- Rebuild one local reporting day. This is intended for the pilot's asynchronous
-- reporting worker, never for a dashboard request or the prescription path.
create function public.refresh_analytics_for_day(p_reporting_day date)
returns integer
language plpgsql security definer
set search_path = ''
as $$
declare
  v_row_count integer;
begin
  if p_reporting_day is null
     or p_reporting_day > date(now() at time zone 'Asia/Kolkata') then
    raise exception 'Reporting date is invalid or in the future';
  end if;
  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtext('prescription-analytics:' || p_reporting_day::text)::bigint
  );
  delete from public.analytics_daily_drug_outcomes
  where reporting_day = p_reporting_day;

  with source_rows as (
    select
      e.facility_id,
      e.department_id,
      e.opd_id,
      mi.id as medicine_id,
      coalesce(e.diagnosis_code, 'unspecified') as indication_code,
      coalesce(os.code, 'none') as outcome_scale_code,
      case
        when mi.dose_amount is null then 'unspecified'
        else concat(mi.dose_amount::text, ' ', coalesce(mi.dose_unit, ''),
                    ' x ', coalesce(mi.frequency_per_day::text, '?'), '/day')
      end as dose_band,
      case
        when extract(epoch from (fi.followup_due_at - e.seen_at)) / 86400 <= 7 then '0-7 days'
        when extract(epoch from (fi.followup_due_at - e.seen_at)) / 86400 <= 30 then '8-30 days'
        else '31+ days'
      end as followup_day_band,
      fi.patient_id,
      fr.id as response_id,
      fr.treatment_started,
      fr.adherence,
      fr.perceived_change,
      fr.side_effects_reported,
      fr.side_effect_severity,
      case
        when fr.symptom_score_after is null or mi.baseline_symptom_score is null then null
        when os.lower_score_is_better then mi.baseline_symptom_score - fr.symptom_score_after
        else fr.symptom_score_after - mi.baseline_symptom_score
      end as score_improvement
    from public.feedback_invites fi
    join public.prescription_versions pv on pv.id = fi.prescription_version_id
    join public.prescriptions rx on rx.id = pv.prescription_id
    join public.encounters e on e.id = rx.encounter_id
    join public.facilities f on f.id = e.facility_id
    join public.prescription_items mi on mi.prescription_version_id = pv.id
    left join public.outcome_scales os on os.id = mi.outcome_scale_id
    left join public.feedback_responses fr
      on fr.invite_id = fi.id and fr.prescription_item_id = mi.id
    where fi.followup_due_at >= (p_reporting_day::timestamp at time zone f.timezone)
      and fi.followup_due_at < ((p_reporting_day + 1)::timestamp at time zone f.timezone)
  )
  insert into public.analytics_daily_drug_outcomes (
    facility_id, department_id, opd_id, medicine_id, indication_code,
    outcome_scale_code, dose_band, followup_day_band, reporting_day,
    eligible_count, invited_count, response_count, started_count,
    adherent_count, improved_count, adverse_event_count,
    severe_adverse_event_count, score_count, mean_score_change,
    score_change_distribution, refreshed_at
  )
  select
    facility_id, department_id, opd_id, medicine_id, indication_code,
    outcome_scale_code, dose_band, followup_day_band, p_reporting_day,
    count(*)::integer,
    count(*)::integer,
    count(*) filter (where response_id is not null)::integer,
    count(*) filter (where treatment_started = 'yes')::integer,
    count(*) filter (where adherence in ('all', 'most'))::integer,
    count(*) filter (where perceived_change in ('much_better', 'somewhat_better'))::integer,
    count(*) filter (where side_effects_reported)::integer,
    count(*) filter (where side_effect_severity = 'severe')::integer,
    count(score_improvement)::integer,
    avg(score_improvement),
    jsonb_build_object(
      'improved', count(*) filter (where score_improvement > 0),
      'no_change', count(*) filter (where score_improvement = 0),
      'worsened', count(*) filter (where score_improvement < 0)
    ),
    now()
  from source_rows
  group by facility_id, department_id, opd_id, medicine_id, indication_code,
    outcome_scale_code, dose_band, followup_day_band;

  get diagnostics v_row_count = row_count;
  return v_row_count;
end;
$$;

revoke all on function public.refresh_analytics_for_day(date) from public, anon, authenticated;
grant execute on function public.refresh_analytics_for_day(date) to service_role;

commit;
