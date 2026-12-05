import { createClient } from '@supabase/supabase-js';
import './styles.css';

const root = document.querySelector('#app');
const toastRoot = document.querySelector('#toast-root');
const state = {
  supabase: null,
  config: null,
  user: null,
  session: null,
  screen: 'landing',
  loginRole: 'doctor',
  memberships: [],
  choices: [],
  facilities: [],
  activeChoice: null,
  medicineCatalog: [],
  outcomeScales: [],
  patientChallenge: null,
  patientAccessIssue: null,
  registeredPatient: null,
  patientData: null,
  adminRows: [],
  adminDetail: null,
  analyticsRows: [],
  clinicalAlerts: [],
  isBusy: false,
};

const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[char]));
const uid = () => crypto.randomUUID();
const fmtDate = (value, withTime = false) => value
  ? new Intl.DateTimeFormat(undefined, withTime
    ? { dateStyle: 'medium', timeStyle: 'short' }
    : { dateStyle: 'medium' }).format(new Date(value))
  : '—';
const roleLabel = (role) => ({
  doctor: 'Doctor', department_admin: 'Department admin', facility_admin: 'Facility admin',
  analyst: 'Analyst', auditor: 'Auditor',
}[role] ?? role);
const byId = (items, id) => items?.find((item) => item.id === id);

function toast(message, kind = '') {
  const node = document.createElement('div');
  node.className = `toast ${kind}`;
  node.textContent = message;
  toastRoot.append(node);
  setTimeout(() => node.remove(), 4300);
}

function errorMessage(error) {
  if (!error) return 'Something went wrong. Please try again.';
  const raw = error.message ?? String(error);
  if (/Invalid login credentials/i.test(raw)) return 'Email or password was not recognised.';
  if (/Failed to fetch|NetworkError/i.test(raw)) return 'Could not reach the service. Check the connection and try again.';
  return raw;
}

async function loadConfig() {
  try {
    let config;
    if (import.meta.env.VITE_SUPABASE_URL && import.meta.env.VITE_SUPABASE_ANON_KEY) {
      config = {
        supabaseUrl: import.meta.env.VITE_SUPABASE_URL,
        supabaseAnonKey: import.meta.env.VITE_SUPABASE_ANON_KEY,
        hospitalName: import.meta.env.VITE_HOSPITAL_NAME || 'Hospital Prescription Portal',
        hospitalPhone: import.meta.env.VITE_HOSPITAL_PHONE || '',
      };
    } else {
      const response = await fetch('/config.json', { cache: 'no-store' });
      if (!response.ok) throw new Error('config missing');
      config = await response.json();
    }
    if (!config.supabaseUrl?.startsWith('https://') || !config.supabaseAnonKey || config.supabaseAnonKey.includes('YOUR_')) {
      throw new Error('config incomplete');
    }
    state.config = config;
    state.supabase = createClient(config.supabaseUrl, config.supabaseAnonKey, {
      auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true },
    });
    state.supabase.auth.onAuthStateChange((event, session) => {
      state.session = session;
      state.user = session?.user ?? null;
      if (event === 'SIGNED_OUT') {
        state.memberships = [];
        state.choices = [];
        state.patientData = null;
        state.registeredPatient = null;
        state.screen = 'landing';
        render();
      }
    });
    const { data, error } = await state.supabase.auth.getSession();
    if (error) throw error;
    state.session = data.session;
    state.user = data.session?.user ?? null;
    if (state.user) await loadStaffChoices();
  } catch {
    state.supabase = null;
  }
  render();
}

function shell(content, options = {}) {
  const signedIn = Boolean(state.user);
  const displayName = state.profile?.full_name || state.user?.email || state.user?.phone || 'Your account';
  const initials = displayName.split(/[\s@+]/).filter(Boolean).slice(0, 2).map((part) => part[0]).join('').toUpperCase();
  const tabs = signedIn ? `
    ${state.choices.some((c) => c.role === 'doctor') ? `<button class="button ghost small" data-action="view-doctor">Doctor</button>` : ''}
    ${state.choices.some((c) => ['department_admin','facility_admin','analyst','auditor'].includes(c.role)) ? `<button class="button ghost small" data-action="view-admin">Admin &amp; analysis</button>` : ''}
    <button class="button ghost small" data-action="view-patient">Patient portal</button>
  ` : '';
  return `<div class="shell">
    <header class="topbar">
      <a href="#" class="brand" data-action="home" aria-label="CareScript home">
        <span class="brand-mark">Rx</span><span class="brand-name">CareScript<span class="brand-sub">Hospital prescription portal</span></span>
      </a>
      <div class="top-actions">
        ${tabs}
        ${signedIn ? `<span class="user-chip"><span class="avatar">${esc(initials)}</span><span>${esc(displayName)}</span></span><button class="button secondary small" data-action="sign-out">Sign out</button>` : ''}
      </div>
    </header>
    <main class="page ${options.narrow ? 'narrow' : ''} ${options.className ?? ''}">${content}</main>
    <footer class="footer">CareScript · Private patient information is shown only to verified accounts.</footer>
  </div>`;
}

function setupView() {
  return shell(`<section class="hero">
    <div><p class="eyebrow">Secure care, simpler follow-up</p><h1>Prescriptions patients can actually use.</h1>
      <p class="lede">A mobile-friendly workspace for doctors, a private prescription portal for patients, and an outcomes view for authorised hospital teams.</p>
    </div><div class="hero-art"><div class="art-note"><span class="mini-icon">✓</span><strong>Connect your hospital workspace</strong><p>Set the public Supabase URL and publishable key in the local config file to turn on sign-in and live records.</p></div></div>
  </section>
  <div class="notice warning"><strong>Setup needed.</strong> No Supabase connection is configured yet. Copy <code>public/config.example.json</code> to <code>public/config.json</code> and add the project's URL and publishable key. Keep the service-role key in Supabase Edge Function secrets only.</div>
  ${portals()}`);
}

function portals() {
  return `<div class="section-head"><div><p class="eyebrow">Three connected workspaces</p><h2>Choose how you’re using CareScript</h2></div><p>Use your hospital-issued account or verified patient phone.</p></div>
    <div class="portal-grid">
      <article class="portal-card"><span class="pill">01 · Clinical</span><h3>Doctor workspace</h3><p>Register or select a patient, issue a clear prescription, and offer a voluntary treatment follow-up.</p><button class="button" data-action="open-login" data-role="doctor">Staff sign in →</button></article>
      <article class="portal-card"><span class="pill">02 · Patient</span><h3>Patient portal</h3><p>View prescriptions using your hospital registration number and the phone number already on your record.</p><button class="button secondary" data-action="open-patient-access">View my prescriptions →</button></article>
      <article class="portal-card"><span class="pill">03 · Operations</span><h3>Admin &amp; analysis</h3><p>Choose a department and OPD, review authorised visit records, and explore aggregate treatment feedback.</p><button class="button" data-action="open-login" data-role="admin">Staff sign in →</button></article>
    </div>`;
}

function landingView() {
  const sessionNotice = state.user ? `<div class="notice">You are signed in as ${esc(state.user.email || state.user.phone || 'a patient')}. Choose a workspace above, or sign out to use a different account.</div>` : '';
  return shell(`<section class="hero">
    <div><p class="eyebrow">Prescription writer · patient follow-up</p><h1>Better prescriptions.<br><span style="color:var(--teal)">Clearer follow-up.</span></h1>
      <p class="lede">One connected portal for care teams and patients. Access is scoped to your hospital role, and patient records require phone verification.</p>
      ${sessionNotice}
    </div><div class="hero-art"><div class="art-note"><span class="mini-icon">✚</span><strong>Care continues after the visit</strong><p>Patients can read their instructions and voluntarily share how treatment is going.</p></div></div>
  </section>${portals()}`);
}

function loginView() {
  const roleText = state.loginRole === 'admin' ? 'Admin and analyst sign in' : 'Doctor sign in';
  return shell(`<button class="link-button" data-action="home">← Back to portal choices</button>
    <section class="panel" style="margin-top:1rem">
      <p class="eyebrow">Hospital staff</p><h2>${roleText}</h2>
      <p class="muted">Use the individual staff account assigned by your hospital. Your department and OPD access is checked after sign-in.</p>
      <form id="staff-login" class="form-grid">
        <div class="field full"><label for="staff-email">Work email</label><input id="staff-email" name="email" type="email" autocomplete="username" required placeholder="name@hospital.gov.in"></div>
        <div class="field full"><label for="staff-password">Password</label><input id="staff-password" name="password" type="password" autocomplete="current-password" required></div>
        <div class="field full"><button class="button" type="submit">Sign in securely</button></div>
      </form>
      <p class="small-text">If you do not have an account or your OPD is missing, contact your hospital administrator.</p>
    </section>`, { narrow: true });
}

function patientAccessView() {
  if (state.user) return shell(`<section class="panel">
    <p class="eyebrow">Patient access</p><h2>Switch to your patient account</h2>
    <p class="muted">This browser is signed in as ${esc(state.user.email || state.user.phone || 'another account')}. Sign out before verifying a patient record.</p>
    <button class="button" data-action="sign-out">Sign out and continue</button>
  </section>`, { narrow: true });

  const challenge = state.patientChallenge;
  return shell(`<button class="link-button" data-action="home">← Back to portal choices</button>
    <section class="panel" style="margin-top:1rem">
      <p class="eyebrow">Patient access · private by phone verification</p>
      <h2>${challenge ? 'Enter your verification code' : 'Find your prescription'}</h2>
      <p class="muted">Your registration number helps locate the record. A one-time code must also be sent to the phone number already recorded by the hospital.</p>
      ${state.patientAccessIssue ? `<div class="notice warning" role="status">${esc(state.patientAccessIssue)}</div>` : ''}
      <div class="notice warning" style="margin-bottom:1rem">A registration number alone is not enough to open a medical record. If you do not have access to the registered phone, ask the hospital for help.</div>
      ${challenge ? `<form id="patient-verify" class="form-grid">
        <div class="field full"><label for="otp-code">One-time code</label><input id="otp-code" name="token" inputmode="numeric" autocomplete="one-time-code" required minlength="4" maxlength="10" placeholder="Enter the code from your SMS"></div>
        <div class="field full"><button class="button" type="submit">Verify and continue</button></div>
      </form>
      <p class="small-text">If the details match a record with a mobile number, a code has been sent. The message does not confirm whether a registration number exists.</p>
      <button class="link-button" data-action="restart-patient-access">Use different details</button>` : `<form id="patient-request" class="form-grid">
        <div class="field full"><label for="facility-id">Hospital / facility</label><select id="facility-id" name="facility_id" required ${state.facilities.length ? '' : 'disabled'}><option value="">${state.facilities.length ? 'Choose your hospital' : 'Hospital directory is not available yet'}</option>${state.facilities.map((facility)=>`<option value="${esc(facility.id)}">${esc(facility.name)} · ${esc(facility.code)}</option>`).join('')}</select></div>
        <div class="field"><label for="patient-reg">Registration number</label><input id="patient-reg" name="registration_number" required autocomplete="off"></div>
        <div class="field"><label for="patient-phone">Registered mobile number</label><input id="patient-phone" name="phone" type="tel" inputmode="tel" required placeholder="+91 98765 43210" autocomplete="tel"></div>
        <div class="field full"><button class="button" type="submit" ${state.facilities.length ? '' : 'disabled'}>Send verification code</button></div>
      </form>
      <p class="small-text">Use the mobile number the hospital has on file. Phone numbers are checked privately and never shown in this portal.</p>`}
    </section>`, { narrow: true });
}

function render() {
  if (!state.supabase) { root.innerHTML = setupView(); return; }
  if (state.screen === 'login') { root.innerHTML = loginView(); return; }
  if (state.screen === 'patient-access') { root.innerHTML = patientAccessView(); return; }
  if (state.screen === 'doctor') { root.innerHTML = renderDoctor(); return; }
  if (state.screen === 'admin') { root.innerHTML = renderAdmin(); return; }
  if (state.screen === 'patient') { root.innerHTML = renderPatient(); return; }
  root.innerHTML = landingView();
}

async function loadStaffChoices() {
  if (!state.user || !state.supabase) return;
  const { data, error } = await state.supabase.from('staff_memberships')
    .select('id,user_id,facility_id,department_id,opd_id,role,is_active')
    .eq('user_id', state.user.id).eq('is_active', true);
  if (error) { state.memberships = []; return; }
  state.memberships = data ?? [];
  if (!state.memberships.length) { state.choices = []; return; }
  const deptIds = [...new Set(state.memberships.map((m) => m.department_id))];
  const facilityIds = [...new Set(state.memberships.map((m) => m.facility_id))];
  const [{ data: departments }, { data: facilities }, { data: opds }, { data: profile }] = await Promise.all([
    state.supabase.from('departments').select('id,name,facility_id').in('id', deptIds),
    state.supabase.from('facilities').select('id,name,code').in('id', facilityIds),
    state.supabase.from('opds').select('id,name,code,department_id').in('department_id', deptIds),
    state.supabase.from('staff_profiles').select('user_id,full_name,specialization').eq('user_id', state.user.id).maybeSingle(),
  ]);
  state.profile = profile ?? null;
  const choices = [];
  for (const membership of state.memberships) {
    const dept = byId(departments, membership.department_id);
    const facility = byId(facilities, membership.facility_id);
    const opdOptions = membership.opd_id
      ? (opds ?? []).filter((opd) => opd.id === membership.opd_id)
      : (opds ?? []).filter((opd) => opd.department_id === membership.department_id);
    for (const opd of opdOptions) choices.push({
      ...membership,
      opd_id: opd.id,
      facility_name: facility?.name ?? facility?.code ?? 'Facility',
      department_name: dept?.name ?? 'Department',
      opd_name: opd.name,
    });
  }
  state.choices = choices;
}

async function logRecordAccess(action, resourceType, resourceId) {
  if (!resourceId || !state.supabase) return;
  const { error } = await state.supabase.rpc('log_record_access', {
    p_action:action, p_resource_type:resourceType, p_resource_id:resourceId,
  });
  if (error) throw error;
}

async function selectedStaffChoice(roleGroup) {
  const allowed = roleGroup === 'doctor'
    ? state.choices.filter((c) => c.role === 'doctor')
    : state.choices.filter((c) => ['department_admin','facility_admin','analyst','auditor'].includes(c.role));
  if (!allowed.length) return null;
  if (!state.activeChoice || !allowed.some((c) => c.id === state.activeChoice.id && c.opd_id === state.activeChoice.opd_id)) {
    state.activeChoice = allowed[0];
  }
  return state.activeChoice;
}

function choiceOptions(roleGroup) {
  const allowed = roleGroup === 'doctor'
    ? state.choices.filter((c) => c.role === 'doctor')
    : state.choices.filter((c) => ['department_admin','facility_admin','analyst','auditor'].includes(c.role));
  return allowed.map((c, index) => `<option value="${esc(c.id)}::${esc(c.opd_id)}" ${state.activeChoice?.id === c.id && state.activeChoice?.opd_id === c.opd_id ? 'selected' : ''}>${esc(c.facility_name)} · ${esc(c.department_name)} · ${esc(c.opd_name)} · ${esc(roleLabel(c.role))}</option>`).join('');
}

function workspaceHeader(title, subtitle, roleGroup) {
  if (roleGroup === 'admin') {
    const choices = state.choices.filter((c)=>['department_admin','facility_admin','analyst','auditor'].includes(c.role));
    const departments = [...new Map(choices.map((c)=>[c.department_id,{id:c.department_id,name:c.department_name}])).values()];
    const currentDepartment = state.activeChoice?.department_id ?? departments[0]?.id ?? '';
    const opds = [...new Map(choices.filter((c)=>c.department_id===currentDepartment).map((c)=>[c.opd_id,{id:c.opd_id,name:c.opd_name}])).values()];
    return `<div class="section-head">
      <div><p class="eyebrow">Hospital operations</p><h2>${title}</h2><p>${subtitle}</p></div>
      <div class="toolbar admin-scope-selectors"><div class="field"><label for="admin-department-choice">1. Choose department</label><select id="admin-department-choice">${departments.map((d)=>`<option value="${esc(d.id)}" ${d.id===currentDepartment?'selected':''}>${esc(d.name)}</option>`).join('')}</select></div>
      <div class="field"><label for="admin-opd-choice">2. Choose OPD</label><select id="admin-opd-choice">${opds.map((o)=>`<option value="${esc(o.id)}" ${o.id===state.activeChoice?.opd_id?'selected':''}>${esc(o.name)}</option>`).join('')}</select></div></div>
    </div>`;
  }
  return `<div class="section-head">
    <div><p class="eyebrow">${roleGroup === 'doctor' ? 'Clinical workspace' : 'Hospital operations'}</p><h2>${title}</h2><p>${subtitle}</p></div>
    <div class="field"><label for="active-assignment">Department and OPD</label><select id="active-assignment">${choiceOptions(roleGroup)}</select></div>
  </div>`;
}

function medicineSelectOptions() {
  return `<option value="">Choose a medicine</option>${state.medicineCatalog.map((m) => {
    const label = `${m.ingredient_name}${m.brand_name ? ` · ${m.brand_name}` : ''} · ${m.strength} · ${m.dosage_form}`;
    return `<option value="${esc(m.id)}">${esc(label)}</option>`;
  }).join('')}`;
}

function medicineRow(index) {
  return `<section class="medicine-row" data-medicine-row="${index}">
    <div class="medicine-grid">
      <div class="field"><label>Medicine</label><select name="medicine_id" required>${medicineSelectOptions()}</select></div>
      <div class="field"><label>Dose amount</label><input name="dose_amount" type="number" min="0" step="0.001" placeholder="e.g. 1"></div>
      <div class="field"><label>Dose unit</label><input name="dose_unit" placeholder="tablet, ml"></div>
      <div class="field"><label>Times per day</label><input name="frequency_per_day" type="number" min="0.1" step="0.1" placeholder="e.g. 2"></div>
    </div>
    <div class="medicine-grid">
      <div class="field"><label>Route</label><input name="route" required placeholder="Oral, topical…"></div>
      <div class="field"><label>Days</label><input name="duration_days" type="number" min="1" step="1" placeholder="e.g. 5"></div>
      <div class="field"><label>Quantity</label><input name="quantity" type="number" min="0" step="0.1" placeholder="Optional"></div>
      <div class="field"><label>Schedule</label><input name="schedule_text" placeholder="e.g. after meals"></div>
    </div>
    <div class="medicine-grid">
      <div class="field"><label>Validated symptom scale <span class="muted">(optional)</span></label><select name="outcome_scale_id"><option value="">No score scale</option>${state.outcomeScales.map((scale)=>`<option value="${esc(scale.id)}" data-min="${esc(scale.minimum_score)}" data-max="${esc(scale.maximum_score)}">${esc(scale.label)}${scale.indication_code ? ` · ${esc(scale.indication_code)}` : ''}</option>`).join('')}</select></div>
      <div class="field"><label>Baseline score before treatment</label><input name="baseline_symptom_score" type="number" step="0.01" inputmode="decimal" placeholder="Required if scale selected"></div>
      <div class="field full"><span class="small-text">Use the same approved scale at follow-up. The patient will be asked for the later score.</span></div>
    </div>
    <div class="field" style="margin-top:.6rem"><label>Instructions for the patient</label><input name="instructions" placeholder="Plain language instructions"></div>
    <div style="display:flex;justify-content:flex-end;margin-top:.55rem"><button class="link-button" type="button" data-action="remove-medicine" data-index="${index}">Remove medicine</button></div>
  </section>`;
}

function renderDoctor() {
  const choice = state.choices.find((c) => c.id === state.activeChoice?.id && c.opd_id === state.activeChoice?.opd_id && c.role === 'doctor');
  if (!choice) return shell(`<div class="empty"><strong>No doctor OPD access is assigned.</strong>Ask your hospital administrator to add your staff account to the correct department and OPD.</div>`);
  const selectedPatient = state.registeredPatient;
  const medicineContent = state.medicineCatalog.length
    ? `<div id="medicine-list">${medicineRow(0)}</div><button class="button secondary small" type="button" data-action="add-medicine">＋ Add another medicine</button>`
    : `<div class="notice warning">The medicine catalogue has no active medicines yet. Ask an administrator to load the hospital-approved catalogue.</div>`;
  return shell(`<div class="app-layout">
    <aside class="sidebar"><button class="side-link active"><span class="side-icon">✚</span>New prescription</button><button class="side-link" data-action="view-admin"><span class="side-icon">▦</span>Admin &amp; analysis</button></aside>
    <section class="content">
      ${workspaceHeader('Doctor workspace','Create a clear, traceable prescription for today’s visit.','doctor')}
      <div class="notice" style="margin-bottom:1rem"><strong>${esc(choice.facility_name)} / ${esc(choice.department_name)} / ${esc(choice.opd_name)}</strong> · Signed prescriptions are saved as a versioned record. Corrections should be issued as a new amendment.</div>
      <section class="panel">
        <div class="panel-head"><div><p class="eyebrow">Step 1</p><h3>Patient details</h3><p class="small-text">Registration numbers are scoped to this facility. Existing patient details are kept intact.</p></div>${selectedPatient ? '<span class="pill">Patient ready</span>' : ''}</div>
        <form id="patient-register" class="form-grid">
          <div class="field"><label for="reg-number">Hospital registration number</label><input id="reg-number" name="registration_number" required maxlength="80" autocomplete="off"></div>
          <div class="field"><label for="patient-name">Patient full name</label><input id="patient-name" name="full_name" required maxlength="160"></div>
          <div class="field"><label for="patient-dob">Date of birth</label><input id="patient-dob" name="date_of_birth" type="date"></div>
          <div class="field"><label for="patient-sex">Sex at birth <span class="muted">(optional)</span></label><select id="patient-sex" name="sex_at_birth"><option value="">Not recorded</option><option value="female">Female</option><option value="male">Male</option><option value="intersex">Intersex</option><option value="unknown">Unknown</option></select></div>
          <div class="field full"><label for="patient-phone">Mobile number <span class="muted">(for patient portal access)</span></label><input id="patient-phone" name="phone" type="tel" placeholder="+91 98765 43210"><span class="small-text">Use international format. A patient can access records after verifying this number by code.</span></div>
          <div class="field full"><button class="button" type="submit">Find or register patient</button></div>
        </form>
        ${selectedPatient ? `<div class="notice" style="margin-top:1rem">Patient record is ready for this visit. Internal record ID: <code>${esc(selectedPatient.id)}</code></div>` : ''}
      </section>
      ${selectedPatient && state.doctorHistory?.length ? `<section class="panel"><div class="panel-head"><div><p class="eyebrow">Recent history</p><h3>Prescriptions for this patient</h3><p class="small-text">Only visits in your authorised care scope are shown. An amendment creates a signed new version.</p></div></div>
        ${state.doctorHistory.map((entry)=>`<article class="rx-card"><div class="rx-title"><div><strong>${fmtDate(entry.encounter.seen_at)} · ${esc(entry.encounter.diagnosis_display ?? entry.encounter.diagnosis_code ?? 'Visit')}</strong><div class="small-text">${entry.prescription.versions.length ? `Latest version ${entry.prescription.versions[0].version_number} · ${esc(entry.prescription.status)}` : esc(entry.prescription.status)}</div></div><button class="button secondary small" data-action="start-amend" data-id="${esc(entry.prescription.id)}">Amend prescription</button></div>
          <ul class="medicine-list">${(entry.prescription.versions[0]?.items ?? []).map((item)=>{const med=byId(state.medicineCatalog,item.medicine_id);return `<li><span class="medicine-name">${esc(med?.ingredient_name ?? 'Medicine')} ${esc(med?.strength ?? '')}</span><div class="medicine-note">${esc(item.dose_amount ?? '')} ${esc(item.dose_unit ?? '')} · ${esc(item.frequency_per_day ?? '')} times/day · ${esc(item.duration_days ?? '')} days · ${esc(item.route)}</div></li>`;}).join('')}</ul>
        </article>`).join('')}
      </section>` : ''}
      <section class="panel">
        <div class="panel-head"><div><p class="eyebrow">Step 2</p><h3>${state.amendmentTarget ? 'Amend signed prescription' : 'Prescription'}</h3><p class="small-text">Double-check medicine, strength, dose, frequency, route, and duration before issuing.</p></div>${state.amendmentTarget ? '<button class="button ghost small" data-action="cancel-amend">Cancel amendment</button>' : ''}</div>
        ${selectedPatient && state.medicineCatalog.length ? `<form id="prescription-form">
          ${state.amendmentTarget ? `<div class="notice warning" style="margin-bottom:.9rem">You are creating a new signed version of prescription ${esc(state.amendmentTarget.id.slice(0,8))}. Enter the complete corrected medicine list and explain the change.</div><div class="field" style="margin-bottom:1rem"><label for="amendment-reason">Reason for amendment</label><input id="amendment-reason" name="amendment_reason" maxlength="500" required></div>` : ''}
          <div class="form-grid">
            <div class="field"><label for="diagnosis-code">Diagnosis code <span class="muted">(optional)</span></label><input id="diagnosis-code" name="diagnosis_code" placeholder="Hospital-approved code"></div>
            <div class="field"><label for="diagnosis-display">Diagnosis / indication</label><input id="diagnosis-display" name="diagnosis_display" placeholder="Clinical indication"></div>
          </div>
          <div style="margin:1rem 0 .7rem"><label>Medicines and instructions</label></div>${medicineContent}
          <div class="check-row" style="margin-top:1rem"><input id="feedback-consent" name="feedback_consented" type="checkbox"><label for="feedback-consent"><strong>Patient agreed to voluntary treatment follow-up.</strong><br>Feedback covers treatment start, adherence, symptom change, and side effects. It does not change the prescription or replace clinical advice.</label></div>
          <div id="feedback-date-wrap" class="field hide" style="margin-top:.8rem"><label for="feedback-due">Follow-up date selected by the care team</label><input id="feedback-due" name="feedback_due_at" type="date"><span class="small-text">Choose a clinically appropriate date for this condition and treatment.</span></div>
          <div class="notice warning" style="margin:1rem 0">Before issuing, confirm the prescription and explain the instructions to the patient. Feedback is voluntary and is not proof that a medicine caused an outcome.</div>
          <button class="button" type="submit">${state.amendmentTarget ? 'Issue signed amendment' : 'Review and issue prescription'}</button>
        </form>` : `<div class="empty"><strong>Complete patient details first.</strong>Then the prescription form will be ready for this visit.</div>`}
      </section>
      ${state.issueResult ? `<section class="panel"><div class="notice"><strong>Prescription issued.</strong> Record ${esc(state.issueResult.prescription_id)} · issued ${fmtDate(new Date().toISOString(), true)}. ${state.issueResult.feedback_invite_id ? 'A follow-up invitation was added to the patient portal.' : 'No follow-up invitation was created.'}</div></section>` : ''}
    </section>
  </div>`);
}

async function enterDoctor() {
  if (!state.user) { state.loginRole = 'doctor'; state.screen = 'login'; render(); return; }
  await loadStaffChoices();
  const choice = state.choices.find((c) => c.role === 'doctor');
  if (!choice) { state.screen = 'doctor'; render(); return; }
  state.activeChoice = choice;
  state.screen = 'doctor';
  state.registeredPatient = null;
  state.issueResult = null;
  state.doctorHistory = [];
  state.amendmentTarget = null;
  const { data } = await state.supabase.from('medicine_catalog')
    .select('id,ingredient_name,brand_name,strength,dosage_form,route')
    .eq('is_active', true).order('ingredient_name').limit(500);
  state.medicineCatalog = data ?? [];
  const { data: scales } = await state.supabase.from('outcome_scales')
    .select('id,code,label,indication_code,minimum_score,maximum_score,lower_score_is_better')
    .eq('is_active',true).order('label').limit(100);
  state.outcomeScales = scales ?? [];
  render();
}

async function loadDoctorHistory(patientId) {
  const { data: encounters, error } = await state.supabase.from('encounters')
    .select('id,seen_at,diagnosis_code,diagnosis_display')
    .eq('patient_id',patientId).order('seen_at',{ascending:false}).limit(20);
  if (error) throw error;
  const encounterIds = (encounters ?? []).map((e)=>e.id);
  const { data: prescriptions } = encounterIds.length
    ? await state.supabase.from('prescriptions').select('id,encounter_id,status,created_at').in('encounter_id',encounterIds)
    : { data:[] };
  const prescriptionIds = (prescriptions ?? []).map((p)=>p.id);
  const { data: versions } = prescriptionIds.length
    ? await state.supabase.from('prescription_versions').select('id,prescription_id,version_number,status,amendment_reason').in('prescription_id',prescriptionIds).order('version_number',{ascending:false})
    : { data:[] };
  const versionIds = (versions ?? []).map((v)=>v.id);
  const { data: items } = versionIds.length
    ? await state.supabase.from('prescription_items').select('*').in('prescription_version_id',versionIds)
    : { data:[] };
  const medicineIds = [...new Set((items ?? []).map((i)=>i.medicine_id))];
  const { data: catalog } = medicineIds.length
    ? await state.supabase.from('medicine_catalog').select('id,ingredient_name,brand_name,strength,dosage_form,route').in('id',medicineIds)
    : { data:[] };
  state.medicineCatalog = [...new Map([...state.medicineCatalog,...(catalog ?? [])].map((item)=>[item.id,item])).values()];
  state.doctorHistory = (prescriptions ?? []).map((prescription)=>({
    encounter:byId(encounters,prescription.encounter_id),
    prescription:{...prescription,versions:(versions ?? []).filter((v)=>v.prescription_id===prescription.id).map((version)=>({...version,items:(items ?? []).filter((item)=>item.prescription_version_id===version.id)}))},
  })).filter((row)=>row.encounter);
}

function renderAdmin() {
  const choice = state.choices.find((c) => c.id === state.activeChoice?.id && c.opd_id === state.activeChoice?.opd_id && ['department_admin','facility_admin','analyst','auditor'].includes(c.role));
  if (!choice) return shell(`<div class="empty"><strong>No admin or analytics access is assigned.</strong>Ask your hospital administrator to grant the correct department or OPD role.</div>`);
  const analystOnly = choice.role === 'analyst';
  const activeSection = analystOnly ? 'analytics' : (state.adminSection ?? 'records');
  const from = state.adminDateFrom || new Date(Date.now() - 90 * 86400000).toISOString().slice(0, 10);
  const to = state.adminDateTo || new Date().toISOString().slice(0, 10);
  const adminDoctors = state.adminDoctors ?? [];
  const details = state.adminDetail ? renderAdminDetail(state.adminDetail) : '';
  return shell(`<div class="app-layout">
    <aside class="sidebar">
      ${!analystOnly ? `<button class="side-link ${activeSection === 'records' ? 'active' : ''}" data-action="admin-section" data-section="records"><span class="side-icon">▤</span>Patient records</button>` : ''}
      ${!analystOnly ? `<button class="side-link ${activeSection === 'alerts' ? 'active' : ''}" data-action="admin-section" data-section="alerts"><span class="side-icon">!</span>Follow-up alerts${state.clinicalAlerts.filter((a)=>a.status!=='resolved').length ? ` <span class="pill">${state.clinicalAlerts.filter((a)=>a.status!=='resolved').length}</span>` : ''}</button>` : ''}
      <button class="side-link ${activeSection === 'analytics' ? 'active' : ''}" data-action="admin-section" data-section="analytics"><span class="side-icon">◔</span>Drug outcomes</button>
    </aside>
    <section class="content">
      ${workspaceHeader('Admin & analysis','Choose a department and OPD, then review records or aggregate patient-reported outcomes.','admin')}
      <div class="notice" style="margin-bottom:1rem">${esc(choice.facility_name)} · ${esc(choice.department_name)} · ${esc(choice.opd_name)} · ${esc(roleLabel(choice.role))}. Access follows your assigned scope.</div>
      ${activeSection === 'records' && !analystOnly ? `<section class="panel">
        <div class="panel-head"><div><p class="eyebrow">Scoped visit list</p><h3>Find patient visits</h3><p class="small-text">Identifiable records are visible to authorised admins and auditors only.</p></div></div>
        <form id="admin-search-form" class="form-grid">
          <div class="field"><label for="admin-search">Exact patient registration number</label><input id="admin-search" name="search" maxlength="80" placeholder="Optional"></div>
          <div class="field"><label for="admin-doctor">Doctor</label><select id="admin-doctor" name="doctor"><option value="">All doctors in this scope</option>${adminDoctors.map((d) => `<option value="${esc(d.user_id)}" ${state.adminDoctorFilter === d.user_id ? 'selected' : ''}>${esc(d.full_name ?? d.user_id)}</option>`).join('')}</select></div>
          <div class="field"><label for="admin-from">From</label><input id="admin-from" name="from" type="date" value="${esc(state.adminDateFrom || from)}"></div>
          <div class="field"><label for="admin-to">To</label><input id="admin-to" name="to" type="date" value="${esc(state.adminDateTo || to)}"></div>
          <div class="field full"><button class="button" type="submit">Search visits</button></div>
        </form>
      </section>
      ${state.adminRows.length ? `<section class="panel"><div class="panel-head"><div><h3>Visits (${state.adminRows.length}${state.adminRows.length === 100 ? '+' : ''})</h3><p class="small-text">Select a visit to see the prescription and submitted feedback.</p></div></div>
        <div class="table-wrap"><table><thead><tr><th>Date</th><th>Patient</th><th>Registration</th><th>Doctor</th><th>Diagnosis</th><th></th></tr></thead><tbody>${state.adminRows.map((row) => `<tr>
          <td>${fmtDate(row.seen_at)}</td><td>${esc(row.patient?.full_name ?? '—')}</td><td>${esc(row.patient?.registration_number ?? '—')}</td>
          <td>${esc(row.doctor?.full_name ?? '—')}</td><td>${esc(row.diagnosis_display ?? row.diagnosis_code ?? '—')}</td>
          <td><button class="button secondary small" data-action="admin-detail" data-id="${esc(row.id)}">Open</button></td>
        </tr>`).join('')}</tbody></table></div>
      </section>` : `<section class="empty"><strong>No visits loaded.</strong>Choose the time period and search to review visits in this department and OPD.</section>`}
      ${details}` : activeSection === 'alerts' && !analystOnly ? `${renderClinicalAlerts()}${details}` : `<section class="panel">
        <div class="panel-head"><div><p class="eyebrow">Aggregate outcomes</p><h3>Medicine and follow-up signals</h3><p class="small-text">Only pre-aggregated rows meeting the minimum response threshold are shown.</p></div></div>
        <form id="analytics-filter-form" class="form-grid">
          <div class="field"><label for="analytics-from">From</label><input id="analytics-from" name="from" type="date" value="${esc(state.adminDateFrom || from)}"></div>
          <div class="field"><label for="analytics-to">To</label><input id="analytics-to" name="to" type="date" value="${esc(state.adminDateTo || to)}"></div>
          <div class="field full"><button class="button" type="submit">Update analysis</button></div>
        </form>
      </section>
      ${renderAnalytics()}
      <div class="notice warning"><strong>How to read this.</strong> These are voluntary patient-reported signals. They do not prove the medicine caused an improvement or side effect. Review indication, dose, adherence, follow-up timing, and who did not respond before drawing conclusions.</div>`}
    </section>
  </div>`);
}

function renderAnalytics() {
  const rows = state.analyticsRows ?? [];
  if (!rows.length) return `<section class="empty"><strong>No aggregate rows are available for this period.</strong>The analytics table is populated by a separate background rollup. It remains empty until that reporting job is configured and feedback has been collected.</section>`;
  const groups = new Map();
  for (const row of rows) {
    const groupKey = [row.medicine_id,row.indication_code,row.outcome_scale_code,row.dose_band,row.followup_day_band].join('|');
    const group = groups.get(groupKey) ?? {
      medicine_id: row.medicine_id, indication_code: row.indication_code,
      outcome_scale_code: row.outcome_scale_code, dose_band: row.dose_band,
      followup_day_band: row.followup_day_band, eligible: 0, invited: 0, responses: 0,
      started: 0, adherent: 0, improved: 0, adverse: 0, severe: 0,
      scoreCount: 0, weightedScore: 0, weightedCount: 0, distribution: {},
    };
    for (const key of ['eligible_count','invited_count','response_count','started_count','adherent_count','improved_count','adverse_event_count','severe_adverse_event_count']) {
      group[{ eligible_count:'eligible', invited_count:'invited', response_count:'responses', started_count:'started', adherent_count:'adherent', improved_count:'improved', adverse_event_count:'adverse', severe_adverse_event_count:'severe' }[key]] += Number(row[key] ?? 0);
    }
    if (row.mean_score_change !== null && row.mean_score_change !== undefined) {
      group.weightedScore += Number(row.mean_score_change) * Number(row.score_count);
      group.weightedCount += Number(row.score_count);
    }
    group.scoreCount += Number(row.score_count ?? 0);
    for (const [bucket,count] of Object.entries(row.score_change_distribution ?? {})) {
      group.distribution[bucket] = (group.distribution[bucket] ?? 0) + Number(count ?? 0);
    }
    groups.set(groupKey, group);
  }
  const catalog = state.analyticsCatalog ?? [];
  const items = [...groups.values()].map((g) => ({ ...g, medicine: byId(catalog, g.medicine_id) })).sort((a,b) => b.responses-a.responses);
  const totalInvited = items.reduce((s,x)=>s+x.invited,0);
  const totalResponses = items.reduce((s,x)=>s+x.responses,0);
  const totalAdverse = items.reduce((s,x)=>s+x.adverse,0);
  return `<div class="stats">
    <div class="stat"><div class="stat-label">Follow-ups due</div><div class="stat-value">${totalInvited.toLocaleString()}</div><div class="stat-foot">Consented invitations whose follow-up date passed</div></div>
    <div class="stat"><div class="stat-label">Feedback responses</div><div class="stat-value">${totalResponses.toLocaleString()}</div><div class="stat-foot">Patient submissions in the due cohort</div></div>
    <div class="stat"><div class="stat-label">Response rate</div><div class="stat-value">${totalInvited ? Math.round(100*totalResponses/totalInvited) : 0}%</div><div class="stat-foot">Responses among follow-ups due</div></div>
    <div class="stat"><div class="stat-label">Adverse-effect reports</div><div class="stat-value">${totalAdverse.toLocaleString()}</div><div class="stat-foot">${totalResponses ? Math.round(100*totalAdverse/totalResponses) : 0}% of responses</div></div>
  </div>
  <section class="panel"><div class="panel-head"><div><h3>Responses by medicine</h3><p class="small-text">Reported improvement share and adherence are shown beside each response count.</p></div></div>
    <div class="chart-list">${items.map((item) => {
      const label = `${item.medicine ? `${item.medicine.ingredient_name}${item.medicine.brand_name ? ` · ${item.medicine.brand_name}` : ''} ${item.medicine.strength}` : 'Medicine'} · ${item.indication_code ?? 'unspecified'}`;
      const improvement = item.responses ? Math.round(100 * item.improved / item.responses) : 0;
      return `<div><div class="chart-row"><strong>${esc(label)}</strong><div class="bar-track" aria-label="${improvement}% reported improvement"><div class="bar-fill" style="width:${Math.min(100,improvement)}%"></div></div><span>${improvement}%</span></div>
        <div class="small-text" style="margin:.25rem 0 .2rem 0">${item.responses.toLocaleString()} responses · ${item.invited ? Math.round(100*item.responses/item.invited) : 0}% response rate · ${item.responses ? Math.round(100*item.adherent/item.responses) : 0}% report following most/all doses · ${item.severe.toLocaleString()} severe reports</div></div>`;
    }).join('')}</div>
  </section>
  <section class="panel"><div class="panel-head"><div><h3>Summary by medicine</h3><p class="small-text">Raw response volume is shown with its denominator, so it is not mistaken for a comparative effectiveness score.</p></div></div>
    <div class="table-wrap"><table><thead><tr><th>Medicine</th><th>Indication</th><th>Dose band</th><th>Follow-up</th><th>Scale</th><th>Follow-ups due</th><th>Responded</th><th>Started</th><th>Adherent</th><th>Improved</th><th>Adverse events</th><th>Mean score improvement*</th><th>Score distribution</th></tr></thead><tbody>${items.map((item)=>`<tr><td>${esc(item.medicine?.ingredient_name ?? 'Medicine')} ${esc(item.medicine?.strength ?? '')}</td><td>${esc(item.indication_code ?? 'unspecified')}</td><td>${esc(item.dose_band)}</td><td>${esc(item.followup_day_band)}</td><td>${esc(item.outcome_scale_code)}</td><td>${item.invited}</td><td>${item.responses} (${item.invited ? Math.round(100*item.responses/item.invited) : 0}%)</td><td>${item.started}</td><td>${item.adherent}</td><td>${item.improved}</td><td>${item.adverse} (${item.severe} severe)</td><td>${item.weightedCount ? (item.weightedScore/item.weightedCount).toFixed(2) : '—'}</td><td>${Object.entries(item.distribution).map(([k,v])=>`${esc(k)} ${v}`).join(' · ') || '—'}</td></tr>`).join('')}</tbody></table></div>
    <p class="small-text">*Positive score improvement means symptoms moved in the better direction on the approved scale. Rows with fewer than 20 scored responses are hidden.</p>
  </section>`;
}

function renderClinicalAlerts() {
  const alerts=state.clinicalAlerts ?? [];
  if (!alerts.length) return `<section class="empty"><strong>No clinical follow-up alerts in this OPD.</strong>Urgent symptom and severe side-effect reports will appear here for authorised care-team review.</section>`;
  return `<section class="panel"><div class="panel-head"><div><p class="eyebrow">Care-team queue</p><h3>Patient follow-up alerts</h3><p class="small-text">Alerts are created for patient-reported urgent symptoms or severe side effects. This queue does not contact patients or replace emergency care.</p></div><button class="button secondary small" data-action="refresh-alerts">Refresh queue</button></div>
    <div class="notice warning" style="margin-bottom:1rem"><strong>Human review required.</strong> A portal report does not trigger a diagnosis or treatment recommendation. Contact the patient through the hospital's approved workflow.</div>
    ${alerts.map((alert)=>`<article class="rx-card"><div class="rx-title"><div><span class="pill ${alert.status==='resolved'?'':'pill-alert'}">${esc(alert.severity==='urgent_symptoms'?'Urgent symptoms':'Severe side effect')}</span><h3 style="margin-top:.55rem">${esc(alert.patient?.full_name ?? 'Patient')} · ${esc(alert.patient?.registration_number ?? '')}</h3><p class="small-text">Reported ${fmtDate(alert.created_at,true)} · Status: <strong>${esc(alert.status.replace('_',' '))}</strong></p></div><button class="button secondary small" data-action="admin-detail" data-id="${esc(alert.encounter_id)}">Open visit</button></div>
      <div class="feedback-card"><strong>${esc(alert.medicine?.ingredient_name ?? 'Medicine')} ${esc(alert.medicine?.strength ?? '')}</strong><p class="small-text">${esc(alert.response?.perceived_change ?? '')} · Side effects: ${esc(alert.response?.side_effect_severity ?? '—')}${alert.response?.side_effect_details ? ` · ${esc(alert.response.side_effect_details)}` : ''}${alert.response?.urgent_symptoms_reported ? ' · Patient marked this as possibly urgent.' : ''}</p>${alert.response?.free_text ? `<p>${esc(alert.response.free_text)}</p>` : ''}</div>
      ${alert.triage_note ? `<div class="notice" style="margin-top:.7rem"><strong>Review note:</strong> ${esc(alert.triage_note)}${alert.reviewed_at ? ` · ${fmtDate(alert.reviewed_at,true)}` : ''}</div>` : ''}
      ${alert.status!=='resolved' ? `<form class="alert-review-form" data-id="${esc(alert.id)}" style="margin-top:.8rem"><div class="field"><label>Clinical review note${alert.status==='open'?' (optional while assigning review)':' (required to resolve)'}</label><textarea name="triage_note" maxlength="2000" placeholder="Document the human review and next step">${esc(alert.triage_note ?? '')}</textarea></div><div class="toolbar" style="margin-top:.6rem"><button class="button secondary small" type="submit" name="status" value="in_review">Mark in review</button><button class="button small" type="submit" name="status" value="resolved">Resolve alert</button></div></form>` : ''}
    </article>`).join('')}
  </section>`;
}

function renderAdminDetail(detail) {
  const { encounter, prescriptions, versions, items, catalog, invites, responses } = detail;
  const patient = encounter.patient ?? {};
  return `<section class="panel" id="admin-detail"><div class="panel-head"><div><p class="eyebrow">Patient visit</p><h3>${esc(patient.full_name ?? 'Patient')} · ${esc(patient.registration_number ?? '')}</h3><p class="small-text">${fmtDate(encounter.seen_at,true)} · ${esc(encounter.diagnosis_display ?? encounter.diagnosis_code ?? 'No diagnosis recorded')}</p></div><button class="button ghost small" data-action="close-admin-detail">Close</button></div>
    ${prescriptions.length ? prescriptions.map((prescription) => {
      const rxVersions = versions.filter((v)=>v.prescription_id===prescription.id).sort((a,b)=>b.version_number-a.version_number);
      return `<div class="rx-card"><div class="rx-title"><div><strong>Prescription ${esc(prescription.id.slice(0,8))}</strong><div class="small-text">${esc(prescription.status)} · ${fmtDate(prescription.created_at,true)}</div></div></div>
        ${rxVersions.map((version)=>`<div style="margin-top:.8rem"><span class="pill">Version ${version.version_number} · ${esc(version.status)}</span>
          <ul class="medicine-list">${items.filter((i)=>i.prescription_version_id===version.id).map((item)=>{
            const med=byId(catalog,item.medicine_id);
            return `<li><div class="medicine-name">${esc(med?.ingredient_name ?? 'Medicine')}${med?.brand_name ? ` · ${esc(med.brand_name)}` : ''} ${esc(med?.strength ?? '')}</div><div class="medicine-note">${esc(item.dose_amount ?? '')} ${esc(item.dose_unit ?? '')} · ${esc(item.frequency_per_day ?? '')} times/day · ${esc(item.duration_days ?? '')} days · ${esc(item.route)}<br>${esc(item.schedule_text ?? '')} ${esc(item.instructions ?? '')}</div></li>`;
          }).join('') || '<li class="small-text">No medicine details recorded.</li>'}</ul>
        </div>`).join('')}
      </div>`;
    }).join('') : '<div class="empty">No prescription is linked to this visit.</div>'}
    <div class="panel" style="margin-top:1rem"><h3>Patient feedback</h3>${responses.length ? `<div class="table-wrap"><table><thead><tr><th>Medicine</th><th>Started</th><th>Adherence</th><th>Change</th><th>Score, baseline → follow-up</th><th>Side effects</th><th>Reported</th></tr></thead><tbody>${responses.map((r)=>{const item=items.find((i)=>i.id===r.prescription_item_id);const med=byId(catalog,item?.medicine_id);return `<tr><td>${esc(med?.ingredient_name ?? 'Medicine')}</td><td>${esc(r.treatment_started)}</td><td>${esc(r.adherence)}</td><td>${esc(r.perceived_change)}</td><td>${item?.baseline_symptom_score ?? '—'} → ${r.symptom_score_after ?? '—'}</td><td>${esc(r.side_effect_severity)}${r.side_effects_reported ? ` · ${esc(r.side_effect_details ?? '')}` : ''}</td><td>${fmtDate(r.submitted_at)}</td></tr>`;}).join('')}</tbody></table></div>` : `<p class="muted">No feedback has been submitted for this visit yet. ${invites.length ? 'A follow-up invitation is open.' : 'No invitation was created.'}</p>`}</div>
  </section>`;
}

async function enterAdmin() {
  if (!state.user) { state.loginRole = 'admin'; state.screen = 'login'; render(); return; }
  await loadStaffChoices();
  const choice = state.choices.find((c) => ['department_admin','facility_admin','analyst','auditor'].includes(c.role));
  if (!choice) { state.screen = 'admin'; render(); return; }
  state.activeChoice = choice;
  state.screen = 'admin';
  state.adminSection = choice.role === 'analyst' ? 'analytics' : (state.adminSection ?? 'records');
  state.adminRows = [];
  state.adminDetail = null;
  await loadAdminDoctors();
  await loadClinicalAlerts();
  await loadAnalytics();
  render();
}

async function loadAdminDoctors() {
  const choice = state.activeChoice;
  if (!choice) return;
  const { data: memberships } = await state.supabase.from('staff_memberships')
    .select('user_id,role,opd_id')
    .eq('facility_id', choice.facility_id)
    .eq('department_id', choice.department_id)
    .eq('is_active', true);
  const doctors = (memberships ?? []).filter((m) => m.role === 'doctor' && (!m.opd_id || m.opd_id === choice.opd_id));
  const userIds = [...new Set(doctors.map((m) => m.user_id))];
  if (!userIds.length) { state.adminDoctors = []; return; }
  const { data: profiles } = await state.supabase.from('staff_profiles')
    .select('user_id,full_name')
    .in('user_id', userIds);
  const byUser = new Map((profiles ?? []).map((p) => [p.user_id,p]));
  state.adminDoctors = doctors.map((d) => ({ ...d, full_name: byUser.get(d.user_id)?.full_name ?? d.user_id }));
}

async function loadClinicalAlerts() {
  const choice=state.activeChoice;
  if (!choice) return;
  const { data: alerts, error } = await state.supabase.from('clinical_followup_alerts')
    .select('id,facility_id,department_id,opd_id,encounter_id,patient_id,feedback_response_id,severity,status,triage_note,reviewed_at,created_at')
    .eq('facility_id',choice.facility_id).eq('department_id',choice.department_id).eq('opd_id',choice.opd_id)
    .order('created_at',{ascending:false}).limit(100);
  if (error) throw error;
  await Promise.all((alerts??[]).map((alert)=>logRecordAccess('admin.alert_listed','encounter',alert.encounter_id)));
  await decorateAlerts(alerts ?? []);
}

async function decorateAlerts(alerts) {
  const patientIds=[...new Set(alerts.map((a)=>a.patient_id))];
  const responseIds=[...new Set(alerts.map((a)=>a.feedback_response_id))];
  const [{data:patients},{data:responses}]=await Promise.all([
    patientIds.length?state.supabase.from('patients').select('id,full_name,registration_number').in('id',patientIds):Promise.resolve({data:[]}),
    responseIds.length?state.supabase.from('feedback_responses').select('id,prescription_item_id,treatment_started,adherence,perceived_change,side_effects_reported,side_effect_severity,side_effect_details,urgent_symptoms_reported,free_text,submitted_at').in('id',responseIds):Promise.resolve({data:[]}),
  ]);
  const responseMap=new Map((responses??[]).map((r)=>[r.id,r]));
  const itemIds=[...new Set((responses??[]).map((r)=>r.prescription_item_id))];
  const {data:items}=itemIds.length?await state.supabase.from('prescription_items').select('id,medicine_id').in('id',itemIds):{data:[]};
  const medIds=[...new Set((items??[]).map((i)=>i.medicine_id))];
  const {data:catalog}=medIds.length?await state.supabase.from('medicine_catalog').select('id,ingredient_name,brand_name,strength').in('id',medIds):{data:[]};
  state.clinicalAlerts=alerts.map((alert)=>{
    const response=responseMap.get(alert.feedback_response_id);
    const item=(items??[]).find((i)=>i.id===response?.prescription_item_id);
    return {...alert,patient:(patients??[]).find((p)=>p.id===alert.patient_id),response,medicine:byId(catalog,item?.medicine_id)};
  });
}

async function loadAdminRecords(formData = new FormData()) {
  const choice = state.activeChoice;
  if (!choice) return;
  const query = String(formData.get('search') ?? '').trim();
  state.adminDateFrom = String(formData.get('from') ?? state.adminDateFrom ?? '');
  state.adminDateTo = String(formData.get('to') ?? state.adminDateTo ?? '');
  state.adminDoctorFilter = String(formData.get('doctor') ?? state.adminDoctorFilter ?? '');
  let patientIds = null;
  if (query) {
    const exactRegistration = query.slice(0,80);
    const { data: patients, error } = await state.supabase.from('patients')
      .select('id')
      .eq('facility_id', choice.facility_id)
      .eq('registration_number',exactRegistration)
      .limit(10);
    if (error) throw error;
    patientIds = (patients ?? []).map((p)=>p.id);
    if (!patientIds.length) { state.adminRows = []; state.adminDetail = null; render(); return; }
  }
  let request = state.supabase.from('encounters')
    .select('id,facility_id,department_id,opd_id,patient_id,clinician_user_id,diagnosis_code,diagnosis_display,seen_at')
    .eq('facility_id', choice.facility_id)
    .eq('department_id', choice.department_id)
    .eq('opd_id', choice.opd_id)
    .order('seen_at',{ascending:false}).limit(100);
  if (state.adminDateFrom) request = request.gte('seen_at', `${state.adminDateFrom}T00:00:00+05:30`);
  if (state.adminDateTo) request = request.lte('seen_at', `${state.adminDateTo}T23:59:59+05:30`);
  if (state.adminDoctorFilter) request = request.eq('clinician_user_id', state.adminDoctorFilter);
  if (patientIds) request = request.in('patient_id', patientIds);
  const { data: encounters, error } = await request;
  if (error) throw error;
  const rows = encounters ?? [];
  const pids = [...new Set(rows.map((r)=>r.patient_id))];
  const dids = [...new Set(rows.map((r)=>r.clinician_user_id))];
  const [{ data: patients }, { data: profiles }] = await Promise.all([
    pids.length ? state.supabase.from('patients').select('id,full_name,registration_number,date_of_birth,sex_at_birth').in('id',pids) : Promise.resolve({data:[]}),
    dids.length ? state.supabase.from('staff_profiles').select('user_id,full_name,specialization').in('user_id',dids) : Promise.resolve({data:[]}),
  ]);
  const pMap = new Map((patients ?? []).map((p)=>[p.id,p]));
  const dMap = new Map((profiles ?? []).map((p)=>[p.user_id,p]));
  state.adminRows = rows.map((r)=>({ ...r, patient:pMap.get(r.patient_id), doctor:dMap.get(r.clinician_user_id) }));
  await Promise.all(rows.map((row)=>logRecordAccess('admin.visit_listed','encounter',row.id)));
  state.adminDetail = null;
  render();
}

async function loadAdminDetail(encounterId) {
  let row = state.adminRows.find((r)=>r.id===encounterId);
  if (!row) {
    const { data: encounter, error: encounterError } = await state.supabase.from('encounters')
      .select('id,facility_id,department_id,opd_id,patient_id,clinician_user_id,diagnosis_code,diagnosis_display,seen_at')
      .eq('id',encounterId).maybeSingle();
    if (encounterError) throw encounterError;
    if (!encounter) throw new Error('Visit is not available in your assigned scope.');
    const [{data: patient},{data: doctor}] = await Promise.all([
      state.supabase.from('patients').select('id,full_name,registration_number,date_of_birth,sex_at_birth').eq('id',encounter.patient_id).maybeSingle(),
      state.supabase.from('staff_profiles').select('user_id,full_name,specialization').eq('user_id',encounter.clinician_user_id).maybeSingle(),
    ]);
    row={...encounter,patient,doctor};
  }
  if (!row) return;
  const { data: prescriptions, error } = await state.supabase.from('prescriptions')
    .select('id,status,created_at').eq('encounter_id',encounterId).order('created_at',{ascending:false});
  if (error) throw error;
  const rxIds = (prescriptions ?? []).map((p)=>p.id);
  const { data: versions } = rxIds.length
    ? await state.supabase.from('prescription_versions').select('id,prescription_id,version_number,status,signed_at,amendment_reason').in('prescription_id',rxIds)
    : { data:[] };
  const versionIds = (versions ?? []).map((v)=>v.id);
  const { data: invites } = versionIds.length
    ? await state.supabase.from('feedback_invites').select('id,prescription_version_id,followup_due_at,closed_at').in('prescription_version_id',versionIds)
    : { data:[] };
  const inviteIds = (invites ?? []).map((i)=>i.id);
  const [{ data: items }, { data: responses }] = await Promise.all([
    versionIds.length ? state.supabase.from('prescription_items').select('*').in('prescription_version_id',versionIds) : Promise.resolve({data:[]}),
    inviteIds.length ? state.supabase.from('feedback_responses').select('*').in('invite_id',inviteIds) : Promise.resolve({data:[]}),
  ]);
  const medicineIds = [...new Set((items ?? []).map((i)=>i.medicine_id))];
  const { data: catalog } = medicineIds.length
    ? await state.supabase.from('medicine_catalog').select('id,ingredient_name,brand_name,strength,dosage_form,route').in('id',medicineIds)
    : { data: [] };
  state.adminDetail = {
    encounter: { ...row, patient:row.patient },
    prescriptions:prescriptions ?? [], versions:versions ?? [], items:items ?? [],
    catalog:catalog ?? [], invites:invites ?? [], responses:responses ?? [],
  };
  await logRecordAccess('admin.visit_opened','encounter',encounterId);
  render();
  document.querySelector('#admin-detail')?.scrollIntoView({ behavior:'smooth', block:'start' });
}

async function loadAnalytics() {
  if (!state.activeChoice) return;
  const choice = state.activeChoice;
  const from = state.adminDateFrom || new Date(Date.now()-90*86400000).toISOString().slice(0,10);
  const to = state.adminDateTo || new Date().toISOString().slice(0,10);
  const { data, error } = await state.supabase.from('analytics_daily_drug_outcomes')
    .select('medicine_id,indication_code,outcome_scale_code,dose_band,followup_day_band,eligible_count,invited_count,response_count,started_count,adherent_count,improved_count,adverse_event_count,severe_adverse_event_count,score_count,mean_score_change,score_change_distribution,reporting_day')
    .eq('facility_id',choice.facility_id).eq('department_id',choice.department_id).eq('opd_id',choice.opd_id)
    .gte('reporting_day',from).lte('reporting_day',to).order('reporting_day',{ascending:true}).limit(5000);
  if (error) throw error;
  state.analyticsRows = data ?? [];
  const medIds = [...new Set(state.analyticsRows.map((r)=>r.medicine_id))];
  const { data: catalog } = medIds.length
    ? await state.supabase.from('medicine_catalog').select('id,ingredient_name,brand_name,strength').in('id',medIds)
    : { data: [] };
  state.analyticsCatalog = catalog ?? [];
}

async function loadPatientData() {
  const { data: links, error: linkError } = await state.supabase.from('patient_auth_links')
    .select('patient_id').eq('user_id', state.user.id);
  if (linkError) throw linkError;
  const patientIds = [...new Set((links ?? []).map((link)=>link.patient_id))];
  if (!patientIds.length) {
    state.patientData = { patients:[], encounters:[], prescriptions:[], versions:[], items:[], invites:[], responses:[], catalog:[], scales:[] };
    return;
  }
  const [{ data: patients, error: patientError }, { data: encounters, error: encounterError }, { data: invites, error: inviteError }, { data: scales }] = await Promise.all([
    state.supabase.from('patients').select('id,facility_id,registration_number,full_name,date_of_birth,preferred_language').in('id',patientIds),
    state.supabase.from('encounters').select('id,facility_id,department_id,opd_id,patient_id,diagnosis_code,diagnosis_display,seen_at').in('patient_id',patientIds).order('seen_at',{ascending:false}).limit(500),
    state.supabase.from('feedback_invites').select('id,patient_id,prescription_version_id,followup_due_at,expires_at,closed_at').in('patient_id',patientIds).order('followup_due_at',{ascending:false}),
    state.supabase.from('outcome_scales').select('id,code,label,indication_code,minimum_score,maximum_score,lower_score_is_better').eq('is_active',true),
  ]);
  if (patientError) throw patientError;
  if (encounterError) throw encounterError;
  if (inviteError) throw inviteError;
  const encounterIds = (encounters ?? []).map((row)=>row.id);
  const { data: prescriptions, error: rxError } = encounterIds.length
    ? await state.supabase.from('prescriptions').select('id,encounter_id,status,created_at').in('encounter_id',encounterIds).order('created_at',{ascending:false})
    : { data:[], error:null };
  if (rxError) throw rxError;
  const rxIds = (prescriptions ?? []).map((row)=>row.id);
  const { data: versions, error: versionError } = rxIds.length
    ? await state.supabase.from('prescription_versions').select('id,prescription_id,version_number,status,signed_at,amendment_reason').in('prescription_id',rxIds).order('version_number',{ascending:false})
    : { data:[], error:null };
  if (versionError) throw versionError;
  const versionIds = (versions ?? []).map((row)=>row.id);
  const { data: items, error: itemError } = versionIds.length
    ? await state.supabase.from('prescription_items').select('*').in('prescription_version_id',versionIds)
    : { data:[], error:null };
  if (itemError) throw itemError;
  const inviteIds = (invites ?? []).map((row)=>row.id);
  const { data: responses, error: responseError } = inviteIds.length
    ? await state.supabase.from('feedback_responses').select('*').in('invite_id',inviteIds)
    : { data:[], error:null };
  if (responseError) throw responseError;
  const medicineIds = [...new Set((items ?? []).map((row)=>row.medicine_id))];
  const { data: catalog } = medicineIds.length
    ? await state.supabase.from('medicine_catalog').select('id,ingredient_name,brand_name,strength,dosage_form,route').in('id',medicineIds)
    : { data:[], error:null };
  state.patientData = {
    patients:patients ?? [], encounters:encounters ?? [], prescriptions:prescriptions ?? [],
    versions:versions ?? [], items:items ?? [], invites:invites ?? [], responses:responses ?? [],
    catalog:catalog ?? [], scales:scales ?? [],
  };
  await Promise.all((patients ?? []).map((patient)=>logRecordAccess('patient.portal_opened','patient',patient.id)));
}

function renderPatientFeedback(invite, data) {
  const version = byId(data.versions, invite.prescription_version_id);
  if (!version) return '';
  const prescription = byId(data.prescriptions, version.prescription_id);
  const encounter = byId(data.encounters, prescription?.encounter_id);
  const patient = byId(data.patients, encounter?.patient_id);
  const items = data.items.filter((item)=>item.prescription_version_id===version.id);
  if (!items.length) return '';
  const open = !invite.closed_at && (!invite.expires_at || new Date(invite.expires_at) > new Date());
  return `<section class="panel"><div class="panel-head"><div><p class="eyebrow">Treatment follow-up</p><h3>How is treatment going?</h3><p class="small-text">${esc(patient?.full_name ?? 'Patient')} · follow-up due ${fmtDate(invite.followup_due_at)}</p></div><span class="pill">Voluntary</span></div>
    <div class="notice warning" style="margin-bottom:.9rem">This form is not an emergency service. For a severe reaction or urgent symptoms, contact your hospital or local emergency service now${state.config.hospitalPhone ? ` at ${esc(state.config.hospitalPhone)}` : ' using the contact on your prescription'}.</div>
    ${items.map((item)=>{
      const existing = data.responses.find((response)=>response.invite_id===invite.id && response.prescription_item_id===item.id);
      const medicine = byId(data.catalog,item.medicine_id);
      const scale = byId(data.scales,item.outcome_scale_id);
      if (existing) return `<div class="feedback-card"><strong>${esc(medicine?.ingredient_name ?? 'Medicine')} · feedback received</strong><p class="small-text">Reported ${fmtDate(existing.submitted_at)} · ${esc(existing.perceived_change)}${existing.symptom_score_after !== null ? ` · score ${esc(item.baseline_symptom_score)} → ${esc(existing.symptom_score_after)}` : ''} · side effects: ${esc(existing.side_effect_severity)}</p></div>`;
      if (!open) return `<div class="feedback-card"><strong>${esc(medicine?.ingredient_name ?? 'Medicine')} · invitation closed</strong></div>`;
      return `<form class="feedback-form feedback-card" data-invite="${esc(invite.id)}" data-version="${esc(version.id)}" data-item="${esc(item.id)}" data-scale="${esc(item.outcome_scale_id ?? '')}">
        <h3>${esc(medicine?.ingredient_name ?? 'Medicine')}${medicine?.brand_name ? ` · ${esc(medicine.brand_name)}` : ''} ${esc(medicine?.strength ?? '')}</h3>
        <div class="form-grid">
          <div class="field"><label>Did you start this medicine?</label><select name="treatment_started" required><option value="">Choose</option><option value="yes">Yes</option><option value="no">No</option><option value="unsure">Not sure</option></select></div>
          <div class="field"><label>How closely did you follow the instructions?</label><select name="adherence" required><option value="">Choose</option><option value="all">All of the time</option><option value="most">Most of the time</option><option value="some">Some of the time</option><option value="none">Not at all</option><option value="not_started">I did not start</option><option value="unknown">Not sure</option></select></div>
          <div class="field"><label>Did you stop this medicine after starting?</label><select name="stopped_treatment"><option value="false">No</option><option value="true">Yes</option></select></div>
          <div class="field"><label>Why did you stop? <span class="muted">(optional)</span></label><input name="stopped_reason" maxlength="500"></div>
          <div class="field"><label>How have your symptoms changed?</label><select name="perceived_change" required><option value="">Choose</option><option value="much_better">Much better</option><option value="somewhat_better">Somewhat better</option><option value="same">About the same</option><option value="somewhat_worse">Somewhat worse</option><option value="much_worse">Much worse</option><option value="unsure">Not sure</option></select></div>
          <div class="field"><label>Any side effects?</label><select name="side_effects_reported" required><option value="false">No</option><option value="true">Yes</option></select></div>
          <div class="field"><label>Side-effect severity</label><select name="side_effect_severity"><option value="none">None</option><option value="mild">Mild</option><option value="moderate">Moderate</option><option value="severe">Severe</option><option value="unknown">Not sure</option></select></div>
          ${scale ? `<div class="field full"><div class="notice">Your baseline was ${esc(item.baseline_symptom_score)} on ${esc(scale.label)}. Please use the same scale now.</div></div><div class="field"><label>Score now (${esc(scale.minimum_score)}–${esc(scale.maximum_score)})</label><input name="symptom_score_after" type="number" min="${esc(scale.minimum_score)}" max="${esc(scale.maximum_score)}" step="0.01" inputmode="decimal" required></div>` : ''}
          <div class="field full"><label>Side-effect details <span class="muted">(optional)</span></label><textarea name="side_effect_details" maxlength="1200" placeholder="Tell the care team what happened"></textarea></div>
          <div class="field full"><label>Other comments <span class="muted">(optional)</span></label><textarea name="free_text" maxlength="2000" placeholder="Anything else you want your care team to know"></textarea></div>
          <div class="check-row field full"><input name="urgent_symptoms_reported" type="checkbox"><label>My symptoms or reaction may be urgent</label></div>
          <div class="field full"><button class="button" type="submit">Send feedback</button></div>
        </div>
      </form>`;
    }).join('')}
  </section>`;
}

function renderPatient() {
  if (!state.user) return patientAccessView();
  const data = state.patientData;
  if (!data) return shell(`<div class="empty"><strong>Loading your records…</strong>Please wait a moment.</div>`,{narrow:true});
  if (!data.patients.length) return shell(`<section class="panel"><p class="eyebrow">Patient portal</p><h2>No linked patient record</h2><p class="muted">This account is signed in, but no hospital record is linked to it yet. Verify with your registration number and the mobile number recorded by the hospital.</p><button class="button" data-action="switch-patient-account">Verify another patient record</button></section>`,{narrow:true});
  const latestVersions = new Map();
  for (const version of data.versions) {
    const current = latestVersions.get(version.prescription_id);
    if (!current || version.version_number > current.version_number) latestVersions.set(version.prescription_id,version);
  }
  return shell(`<div class="section-head"><div><p class="eyebrow">Patient portal · private to your account</p><h2>Your prescriptions</h2><p>Instructions from your hospital visits, with optional follow-up feedback.</p></div><div class="toolbar"><button class="button ghost small" data-action="print-page">Print / save PDF</button><button class="button secondary small" data-action="refresh-patient">Refresh records</button></div></div>
    <div class="notice">These records are linked to your verified hospital account. If you think a prescription is missing or incorrect, contact the treating department.</div>
    <section class="panel" style="margin-top:1rem"><h3>Linked patient record${data.patients.length>1?'s':''}</h3><div class="table-wrap"><table><thead><tr><th>Name</th><th>Registration number</th><th>Date of birth</th></tr></thead><tbody>${data.patients.map((p)=>`<tr><td>${esc(p.full_name)}</td><td>${esc(p.registration_number)}</td><td>${p.date_of_birth ? fmtDate(p.date_of_birth) : '—'}</td></tr>`).join('')}</tbody></table></div></section>
    ${data.encounters.length ? `<section class="panel"><div class="panel-head"><div><h3>Visit history</h3><p class="small-text">Newest visits appear first.</p></div></div>
      ${data.encounters.map((encounter)=>{
        const prescriptions = data.prescriptions.filter((p)=>p.encounter_id===encounter.id);
        return `<article class="rx-card"><div class="rx-title"><div><span class="pill">${fmtDate(encounter.seen_at)}</span><h3 style="margin-top:.55rem">${esc(encounter.diagnosis_display ?? encounter.diagnosis_code ?? 'Prescription')}</h3></div></div>
          ${prescriptions.map((prescription)=>{
            const version = latestVersions.get(prescription.id);
            const items = data.items.filter((item)=>item.prescription_version_id===version?.id);
            return `<div style="margin-top:.7rem"><div class="small-text">Prescription ${esc(prescription.id.slice(0,8))} · ${esc(prescription.status)}${version ? ` · version ${version.version_number}` : ''}</div><ul class="medicine-list">${items.map((item)=>{const med=byId(data.catalog,item.medicine_id);return `<li><div class="medicine-name">${esc(med?.ingredient_name ?? 'Medicine')}${med?.brand_name ? ` · ${esc(med.brand_name)}` : ''} ${esc(med?.strength ?? '')} <span class="muted">${esc(med?.dosage_form ?? '')}</span></div><div class="medicine-note">Dose: ${esc(item.dose_amount ?? '—')} ${esc(item.dose_unit ?? '')} · ${esc(item.frequency_per_day ?? '—')} times/day · ${esc(item.duration_days ?? '—')} days<br>Route: ${esc(item.route)}${item.schedule_text ? ` · ${esc(item.schedule_text)}` : ''}${item.instructions ? `<br>${esc(item.instructions)}` : ''}</div></li>`;}).join('') || '<li class="small-text">Prescription details are unavailable.</li>'}</ul></div>`;
          }).join('')}
        </article>`;
      }).join('')}
    </section>` : `<section class="empty" style="margin-top:1rem"><strong>No prescriptions are linked yet.</strong>Your hospital can help check your registration record.</section>`}
    ${data.invites.map((invite)=>renderPatientFeedback(invite,data)).join('')}
    <div class="small-text" style="margin-top:1.2rem">CareScript does not provide emergency care or medication advice. Contact your treating hospital for questions.</div>`,{narrow:false,className:'patient-portal'});
}

async function enterPatient() {
  if (!state.user) { state.patientChallenge = null; state.screen = 'patient-access'; render(); return; }
  state.screen = 'patient';
  state.patientData = null;
  render();
  try {
    await loadPatientData();
  } catch (error) {
    toast(errorMessage(error),'error');
    state.patientData = { patients:[], encounters:[], prescriptions:[], versions:[], items:[], invites:[], responses:[], catalog:[], scales:[] };
  }
  render();
}

async function loadFacilities() {
  if (!state.supabase) return;
  const { data, error } = await state.supabase.functions.invoke('get-facilities',{body:{}});
  if (error) throw error;
  state.facilities = data.facilities ?? [];
}

async function submitPatientRequest(form) {
  const formData = new FormData(form);
  const details = {
    facility_id: String(formData.get('facility_id') ?? '').trim(),
    registration_number: String(formData.get('registration_number') ?? '').trim(),
    phone: String(formData.get('phone') ?? '').replace(/[\s().-]/g, ''),
  };
  if (!/^\+[1-9]\d{7,14}$/.test(details.phone)) {
    throw new Error('Enter your mobile number with country code, for example +919876543210.');
  }
  const { error } = await state.supabase.functions.invoke('request-patient-otp', { body: details });
  if (error) throw error;
  state.patientChallenge = details;
  render();
  toast('If the details match a record, a verification code has been sent.');
}

async function submitPatientCode(form) {
  const token = String(new FormData(form).get('token') ?? '').trim();
  if (!state.patientChallenge) throw new Error('Start patient verification again.');
  const { data, error } = await state.supabase.auth.verifyOtp({
    phone: state.patientChallenge.phone,
    token,
    type: 'sms',
  });
  if (error) throw error;
  state.session = data.session;
  state.user = data.user;
  const { error: claimError } = await state.supabase.functions.invoke('claim-patient-link', {
    body: {
      facility_id: state.patientChallenge.facility_id,
      registration_number: state.patientChallenge.registration_number,
    },
  });
  if (claimError) {
    await state.supabase.auth.signOut();
    state.screen = 'patient-access';
    throw claimError;
  }
  state.patientChallenge = null;
  toast('Your hospital record is verified.');
  await enterPatient();
}

async function submitStaffLogin(form) {
  const values = new FormData(form);
  const { data, error } = await state.supabase.auth.signInWithPassword({
    email: String(values.get('email') ?? '').trim(),
    password: String(values.get('password') ?? ''),
  });
  if (error) throw error;
  state.session = data.session;
  state.user = data.user;
  await loadStaffChoices();
  const targetRole = state.loginRole;
  const hasRole = targetRole === 'doctor'
    ? state.choices.some((c)=>c.role==='doctor')
    : state.choices.some((c)=>['department_admin','facility_admin','analyst','auditor'].includes(c.role));
  if (!hasRole) {
    state.screen = 'landing';
    render();
    toast('You are signed in, but this account has no access to that workspace. Contact your hospital administrator.','error');
    return;
  }
  if (targetRole === 'doctor') await enterDoctor();
  else await enterAdmin();
}

async function submitPatientRegistration(form) {
  if (!state.activeChoice) throw new Error('Choose a department and OPD first.');
  const values = new FormData(form);
  const body = {
    facility_id: state.activeChoice.facility_id,
    department_id: state.activeChoice.department_id,
    opd_id: state.activeChoice.opd_id,
    registration_number: String(values.get('registration_number') ?? '').trim(),
    full_name: String(values.get('full_name') ?? '').trim(),
    date_of_birth: values.get('date_of_birth') || null,
    sex_at_birth: values.get('sex_at_birth') || null,
    preferred_language: 'en',
    phone: String(values.get('phone') ?? '').trim(),
  };
  const { data, error } = await state.supabase.functions.invoke('register-patient', { body });
  if (error) throw error;
  state.registeredPatient = {
    id: data.patient_id,
    registration_number: body.registration_number,
    full_name: body.full_name,
  };
  await loadDoctorHistory(data.patient_id);
  await logRecordAccess('doctor.patient_opened','patient',data.patient_id);
  state.issueResult = null;
  render();
  toast('Patient record is ready for this visit.');
}

function numberOrNull(value) {
  const text = String(value ?? '').trim();
  if (!text) return null;
  const number = Number(text);
  return Number.isFinite(number) ? number : null;
}

async function submitPrescription(form) {
  if (!state.activeChoice || !state.registeredPatient) throw new Error('Register or find a patient before issuing.');
  const values = new FormData(form);
  const items = [...form.querySelectorAll('.medicine-row')].map((row) => {
    const get = (name) => row.querySelector(`[name="${name}"]`)?.value ?? '';
    const scaleId = get('outcome_scale_id');
    const baseline = numberOrNull(get('baseline_symptom_score'));
    const selectedScale = row.querySelector('[name="outcome_scale_id"] option:checked');
    if (scaleId) {
      const min = Number(selectedScale?.dataset.min);
      const max = Number(selectedScale?.dataset.max);
      if (baseline === null || baseline < min || baseline > max) {
        throw new Error(`Enter a baseline score between ${min} and ${max}, or remove the selected scale.`);
      }
    } else if (baseline !== null) {
      throw new Error('Choose a scale before entering a baseline score.');
    }
    return {
      medicine_id: get('medicine_id'),
      outcome_scale_id: scaleId || null,
      baseline_symptom_score: scaleId ? baseline : null,
      dose_amount: numberOrNull(get('dose_amount')),
      dose_unit: get('dose_unit').trim() || null,
      frequency_per_day: numberOrNull(get('frequency_per_day')),
      duration_days: numberOrNull(get('duration_days')),
      quantity: numberOrNull(get('quantity')),
      route: get('route').trim(),
      schedule_text: get('schedule_text').trim() || null,
      instructions: get('instructions').trim() || null,
    };
  });
  const consented = form.querySelector('[name="feedback_consented"]')?.checked ?? false;
  const followupDate = values.get('feedback_due_at');
  if (consented && !followupDate && !state.amendmentTarget) throw new Error('Choose a clinically appropriate follow-up date.');
  const body = state.amendmentTarget
    ? {
        prescription_id:state.amendmentTarget.id,
        amendment_reason:String(values.get('amendment_reason') ?? '').trim(),
        items,
      }
    : {
        facility_id: state.activeChoice.facility_id,
        department_id: state.activeChoice.department_id,
        opd_id: state.activeChoice.opd_id,
        patient_id: state.registeredPatient.id,
        diagnosis_code: String(values.get('diagnosis_code') ?? '').trim() || null,
        diagnosis_display: String(values.get('diagnosis_display') ?? '').trim() || null,
        items,
        feedback_consented: consented,
        feedback_notice_version: consented ? 'feedback-followup-v1' : null,
        feedback_language_code: 'en',
        feedback_due_at: consented ? new Date(`${followupDate}T12:00:00`).toISOString() : null,
      };
  const { data, error } = await state.supabase.functions.invoke(
    state.amendmentTarget ? 'amend-prescription' : 'issue-prescription', { body },
  );
  if (error) throw error;
  state.issueResult = data.result;
  state.amendmentTarget = null;
  await loadDoctorHistory(state.registeredPatient.id);
  render();
  toast('Signed prescription version saved.');
}

async function submitFeedback(form) {
  const values = new FormData(form);
  const scaleId = form.dataset.scale || '';
  const after = numberOrNull(values.get('symptom_score_after'));
  if (scaleId && after === null) throw new Error('Enter the follow-up score.');
  const selectedScale = byId(state.patientData?.scales,scaleId);
  if (scaleId) {
    const min = Number(selectedScale?.minimum_score);
    const max = Number(selectedScale?.maximum_score);
    if (after < min || after > max) throw new Error(`Score must be between ${min} and ${max}.`);
  }
  const effects = values.get('side_effects_reported') === 'true';
  const urgent = values.get('urgent_symptoms_reported') === 'on';
  const stopped = values.get('stopped_treatment') === 'true';
  const { data: result, error } = await state.supabase.rpc('submit_patient_feedback', {
    p_invite_id:form.dataset.invite,
    p_prescription_version_id:form.dataset.version,
    p_prescription_item_id:form.dataset.item,
    p_treatment_started:values.get('treatment_started'),
    p_adherence:values.get('adherence'),
    p_perceived_change:values.get('perceived_change'),
    p_side_effects_reported:effects,
    p_side_effect_severity:effects ? values.get('side_effect_severity') : 'none',
    p_side_effect_details:effects ? String(values.get('side_effect_details') ?? '').trim() || null : null,
    p_stopped_treatment:stopped,
    p_stopped_reason:stopped ? String(values.get('stopped_reason') ?? '').trim() || null : null,
    p_urgent_symptoms_reported:urgent,
    p_free_text:String(values.get('free_text') ?? '').trim() || null,
    p_symptom_score_after:scaleId ? after : null,
  });
  if (error) throw error;
  await loadPatientData();
  render();
  toast(result?.clinical_alert_id
    ? 'Your report was added to the hospital’s clinical follow-up queue. Contact the hospital directly for urgent concerns.'
    : 'Thank you. Your feedback was recorded for the care team.');
}

function assignmentChanged(value) {
  const [membershipId, opdId] = value.split('::');
  state.activeChoice = state.choices.find((choice)=>choice.id===membershipId && choice.opd_id===opdId) ?? null;
  state.adminRows = [];
  state.adminDetail = null;
  if (state.screen === 'admin') {
    loadAdminDoctors().then(loadAnalytics).then(render).catch((error)=>toast(errorMessage(error),'error'));
  } else {
    state.registeredPatient = null;
    state.issueResult = null;
    render();
  }
}

async function changeAdminDepartment(departmentId, opdId = null) {
  const previousRole = state.activeChoice?.role;
  const options = state.choices.filter((c)=>c.department_id===departmentId && ['department_admin','facility_admin','analyst','auditor'].includes(c.role));
  const next = options.find((c)=>c.role===previousRole && (!opdId || c.opd_id===opdId)) ?? options.find((c)=>!opdId || c.opd_id===opdId) ?? options[0];
  if (!next) return;
  state.activeChoice = next;
  state.adminRows=[];
  state.adminDetail=null;
  await loadAdminDoctors();
  await loadClinicalAlerts();
  await loadAnalytics();
  render();
}

root.addEventListener('click', async (event) => {
  const button = event.target.closest('[data-action]');
  if (!button) return;
  const action = button.dataset.action;
  try {
    if (action === 'home') { event.preventDefault(); state.screen='landing'; render(); }
    else if (action === 'open-login') { state.loginRole=button.dataset.role || 'doctor'; state.screen='login'; render(); }
    else if (action === 'open-patient-access') {
      state.patientChallenge=null; state.patientAccessIssue=null; state.facilities=[];
      state.screen='patient-access'; render();
      try { await loadFacilities(); }
      catch { state.patientAccessIssue='The hospital directory and patient verification service are not connected yet. You can view this portal, but code delivery will not work until the hospital services are deployed.'; }
      render();
    }
    else if (action === 'view-doctor') await enterDoctor();
    else if (action === 'view-admin') await enterAdmin();
    else if (action === 'view-patient') await enterPatient();
    else if (action === 'sign-out') { await state.supabase.auth.signOut(); state.patientChallenge=null; state.screen='landing'; render(); }
    else if (action === 'restart-patient-access') { state.patientChallenge=null; render(); }
    else if (action === 'switch-patient-account') { await state.supabase.auth.signOut(); state.screen='patient-access'; render(); }
    else if (action === 'refresh-patient') { await enterPatient(); }
    else if (action === 'print-page') { window.print(); }
    else if (action === 'add-medicine') {
      const list = document.querySelector('#medicine-list');
      const index = list.querySelectorAll('.medicine-row').length;
      list.insertAdjacentHTML('beforeend',medicineRow(index));
    }
    else if (action === 'remove-medicine') {
      const rows = document.querySelectorAll('.medicine-row');
      if (rows.length <= 1) toast('Keep at least one medicine on the prescription.');
      else button.closest('.medicine-row')?.remove();
    }
    else if (action === 'admin-section') { state.adminSection=button.dataset.section; state.adminDetail=null; render(); }
    else if (action === 'start-amend') {
      const entry=state.doctorHistory?.find((row)=>row.prescription.id===button.dataset.id);
      if (!entry) throw new Error('Prescription is no longer available. Refresh patient history.');
      state.amendmentTarget={id:entry.prescription.id};
      state.issueResult=null;
      render();
    }
    else if (action === 'cancel-amend') { state.amendmentTarget=null; render(); }
    else if (action === 'admin-detail') await loadAdminDetail(button.dataset.id);
    else if (action === 'refresh-alerts') { await loadClinicalAlerts(); render(); }
    else if (action === 'close-admin-detail') { state.adminDetail=null; render(); }
  } catch (error) { toast(errorMessage(error),'error'); }
});

root.addEventListener('change', async (event) => {
  if (event.target.id === 'active-assignment') assignmentChanged(event.target.value);
  if (event.target.id === 'admin-department-choice') await changeAdminDepartment(event.target.value);
  if (event.target.id === 'admin-opd-choice') await changeAdminDepartment(state.activeChoice.department_id,event.target.value);
  if (event.target.id === 'feedback-consent') {
    document.querySelector('#feedback-date-wrap')?.classList.toggle('hide',!event.target.checked);
  }
  if (event.target.matches('.medicine-row [name="medicine_id"]')) {
    const medicine = byId(state.medicineCatalog,event.target.value);
    const route = event.target.closest('.medicine-row')?.querySelector('[name="route"]');
    if (medicine && route && !route.value) route.value=medicine.route;
  }
});

root.addEventListener('submit', async (event) => {
  const form = event.target;
  if (!form.matches('form')) return;
  event.preventDefault();
  const submit = form.querySelector('[type="submit"]');
  if (submit) { submit.disabled=true; submit.dataset.original=submit.innerHTML; submit.innerHTML='<span class="spinner"></span> Please wait'; }
  try {
    if (form.id === 'staff-login') await submitStaffLogin(form);
    else if (form.id === 'patient-request') await submitPatientRequest(form);
    else if (form.id === 'patient-verify') await submitPatientCode(form);
    else if (form.id === 'patient-register') await submitPatientRegistration(form);
    else if (form.id === 'prescription-form') await submitPrescription(form);
    else if (form.id === 'admin-search-form') await loadAdminRecords(new FormData(form));
    else if (form.id === 'analytics-filter-form') {
      const values=new FormData(form); state.adminDateFrom=String(values.get('from')??''); state.adminDateTo=String(values.get('to')??'');
      await loadAnalytics(); render();
    }
    else if (form.classList.contains('feedback-form')) await submitFeedback(form);
    else if (form.classList.contains('alert-review-form')) {
      const status=event.submitter?.value;
      const values=new FormData(form);
      const note=String(values.get('triage_note')??'').trim();
      if (!['in_review','resolved'].includes(status)) throw new Error('Choose a review action.');
      if (status==='resolved' && !note) throw new Error('Add a review note before resolving this alert.');
      const {error}=await state.supabase.rpc('review_clinical_alert',{p_alert_id:form.dataset.id,p_status:status,p_triage_note:note||null});
      if (error) throw error;
      await loadClinicalAlerts();
      render();
      toast(status==='resolved'?'Clinical alert marked as reviewed.':'Clinical alert assigned for review.');
    }
  } catch (error) {
    toast(errorMessage(error),'error');
  } finally {
    if (submit?.isConnected) { submit.disabled=false; submit.innerHTML=submit.dataset.original || 'Submit'; }
  }
});

loadConfig();
