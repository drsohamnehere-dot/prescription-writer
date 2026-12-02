"""WhatsApp Cloud API integration for RxDesk.

Patient messages are processed only after explicit WhatsApp consent. Doctor
numbers are allow-listed. AI output is stored through the existing encrypted
clinical store and sent to the doctor as a draft; it is never issued as a
prescription or sent to a patient as treatment advice.
"""
from __future__ import annotations
import hashlib, hmac, json, os, re, uuid
from urllib.parse import urlparse
import psycopg, requests
from flask import Response, jsonify, request

def _cfg(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()

def _digits(value: str) -> str:
    return re.sub(r"\D", "", str(value or ""))

def _doctor_numbers() -> set[str]:
    return {_digits(x) for x in _cfg("RXDESK_WHATSAPP_DOCTOR_NUMBERS").split(",") if _digits(x)}

def _graph_version() -> str:
    return _cfg("RXDESK_WHATSAPP_GRAPH_VERSION", "v26.0")

def _db():
    url = _cfg("RXDESK_CLINICAL_DATABASE_URL")
    if not url:
        raise RuntimeError("Dedicated RxDesk clinical PostgreSQL database is not configured.")
    return psycopg.connect(url, connect_timeout=8, sslmode="require")

def _hash_sender(sender: str) -> str:
    key = _cfg("RXDESK_WHATSAPP_CONSENT_HASH_KEY")
    if not key:
        raise RuntimeError("WhatsApp consent hash key is not configured.")
    return hmac.new(key.encode(), _digits(sender).encode(), hashlib.sha256).hexdigest()

def _ensure_tables():
    with _db() as conn:
        conn.execute("CREATE SCHEMA IF NOT EXISTS rxdesk_clinical")
        conn.execute("""CREATE TABLE IF NOT EXISTS rxdesk_clinical.whatsapp_consent (
            phone_hash TEXT PRIMARY KEY, consented BOOLEAN NOT NULL DEFAULT FALSE,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        conn.execute("""CREATE TABLE IF NOT EXISTS rxdesk_clinical.whatsapp_events (
            message_id TEXT PRIMARY KEY, status TEXT NOT NULL DEFAULT 'processing',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        conn.execute("""CREATE TABLE IF NOT EXISTS rxdesk_clinical.whatsapp_doctor_attestations (
            phone_hash TEXT PRIMARY KEY, consented_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        conn.execute("DELETE FROM rxdesk_clinical.whatsapp_events WHERE updated_at < NOW() - INTERVAL '90 days'")
        conn.execute("DELETE FROM rxdesk_clinical.whatsapp_doctor_attestations WHERE consented_at < NOW() - INTERVAL '1 day'")

def _has_consent(sender: str) -> bool:
    digest = _hash_sender(sender)
    _ensure_tables()
    with _db() as conn:
        row = conn.execute("SELECT consented FROM rxdesk_clinical.whatsapp_consent WHERE phone_hash=%s", (digest,)).fetchone()
    return bool(row and row[0])

def _set_consent(sender: str, consented: bool):
    digest = _hash_sender(sender)
    _ensure_tables()
    with _db() as conn:
        conn.execute("""INSERT INTO rxdesk_clinical.whatsapp_consent (phone_hash, consented, updated_at)
            VALUES (%s, %s, NOW()) ON CONFLICT (phone_hash) DO UPDATE
            SET consented=EXCLUDED.consented, updated_at=NOW()""", (digest, bool(consented)))

def _set_doctor_attestation(sender: str):
    """Record a one-use doctor attestation that patient permission is in place."""
    digest = _hash_sender(sender)
    _ensure_tables()
    with _db() as conn:
        conn.execute("""
            INSERT INTO rxdesk_clinical.whatsapp_doctor_attestations (phone_hash, consented_at)
            VALUES (%s, NOW())
            ON CONFLICT (phone_hash) DO UPDATE SET consented_at=NOW()
        """, (digest,))


def _consume_doctor_attestation(sender: str) -> bool:
    """Consume one-use attestation, valid for 15 minutes."""
    digest = _hash_sender(sender)
    _ensure_tables()
    with _db() as conn:
        row = conn.execute("""
            DELETE FROM rxdesk_clinical.whatsapp_doctor_attestations
            WHERE phone_hash=%s AND consented_at >= NOW() - INTERVAL '15 minutes'
            RETURNING phone_hash
        """, (digest,)).fetchone()
    return bool(row)


def _claim_message(message_id: str) -> bool:
    _ensure_tables()
    with _db() as conn:
        row = conn.execute("""INSERT INTO rxdesk_clinical.whatsapp_events (message_id,status,updated_at)
            VALUES (%s,'processing',NOW()) ON CONFLICT (message_id) DO UPDATE
            SET status='processing',updated_at=NOW()
            WHERE whatsapp_events.status='failed'
               OR whatsapp_events.updated_at < NOW() - INTERVAL '5 minutes'
            RETURNING message_id""", (message_id,)).fetchone()
    return bool(row)

def _finish_message(message_id: str, success: bool):
    with _db() as conn:
        conn.execute("UPDATE rxdesk_clinical.whatsapp_events SET status=%s,updated_at=NOW() WHERE message_id=%s",
                     ("done" if success else "failed", message_id))

def _verify_signature(raw: bytes, signature: str | None) -> bool:
    secret = _cfg("RXDESK_WHATSAPP_APP_SECRET")
    if not secret or not signature or not signature.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.removeprefix("sha256="))

def _send_text(to: str, text: str):
    token, phone_id = _cfg("RXDESK_WHATSAPP_ACCESS_TOKEN"), _cfg("RXDESK_WHATSAPP_PHONE_NUMBER_ID")
    if not token or not phone_id:
        raise RuntimeError("WhatsApp Cloud API credentials are not configured.")
    response = requests.post(
        f"https://graph.facebook.com/{_graph_version()}/{phone_id}/messages",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"messaging_product":"whatsapp","recipient_type":"individual","to":_digits(to),
              "type":"text","text":{"preview_url":False,"body":str(text)[:4000]}}, timeout=25)
    if not response.ok:
        raise RuntimeError(f"WhatsApp message delivery failed (HTTP {response.status_code}).")

def _send_doctor_template(to: str, record_id: str, priority: str):
    """Send a low-PHI approved utility template; works outside the free-form window."""
    token = _cfg("RXDESK_WHATSAPP_ACCESS_TOKEN")
    phone_id = _cfg("RXDESK_WHATSAPP_PHONE_NUMBER_ID")
    template_name = _cfg("RXDESK_WHATSAPP_DOCTOR_TEMPLATE_NAME")
    language = _cfg("RXDESK_WHATSAPP_DOCTOR_TEMPLATE_LANGUAGE", "en")
    if not token or not phone_id or not template_name:
        raise RuntimeError("WhatsApp doctor notification template is not configured.")
    base_url = _cfg("RXDESK_PUBLIC_BASE_URL", "https://prescription-writer.onrender.com").rstrip("/")
    review_url = f"{base_url}/admin/prescriptions/{record_id}"
    payload = {
        "messaging_product": "whatsapp",
        "to": _digits(to),
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": language},
            "components": [{
                "type": "body",
                "parameters": [
                    {"type": "text", "text": record_id},
                    {"type": "text", "text": priority[:60]},
                    {"type": "text", "text": review_url},
                ],
            }],
        },
    }
    response = requests.post(
        f"https://graph.facebook.com/{_graph_version()}/{phone_id}/messages",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json=payload,
        timeout=25,
    )
    if not response.ok:
        raise RuntimeError(f"WhatsApp doctor template delivery failed (HTTP {response.status_code}).")


def _download_media(media_id: str):
    token = _cfg("RXDESK_WHATSAPP_ACCESS_TOKEN")
    if not token or not media_id:
        raise RuntimeError("WhatsApp media credentials or media ID are missing.")
    headers = {"Authorization": f"Bearer {token}"}
    metadata = requests.get(f"https://graph.facebook.com/{_graph_version()}/{media_id}", headers=headers, timeout=25)
    metadata.raise_for_status()
    info = metadata.json()
    media_url = str(info.get("url") or "")
    parsed = urlparse(media_url)
    host = (parsed.hostname or "").lower()
    trusted_media_host = any(host == domain or host.endswith("." + domain)
                             for domain in ("fbcdn.net", "fbsbx.com", "facebook.com"))
    if parsed.scheme != "https" or not trusted_media_host:
        raise RuntimeError("WhatsApp returned an unexpected media URL.")
    media = requests.get(media_url, headers=headers, timeout=60, stream=True)
    media.raise_for_status()
    chunks, size = [], 0
    for chunk in media.iter_content(chunk_size=65536):
        if chunk:
            size += len(chunk)
            if size > 20 * 1024 * 1024:
                raise RuntimeError("Voice note exceeds the 20 MB processing limit.")
            chunks.append(chunk)
    mime = str(info.get("mime_type") or media.headers.get("Content-Type") or "audio/ogg").split(";")[0]
    ext = {"audio/ogg":"ogg","audio/opus":"ogg","audio/mpeg":"mp3","audio/mp4":"m4a",
           "audio/amr":"amr","audio/wav":"wav","audio/x-wav":"wav","audio/aac":"aac"}.get(mime,"ogg")
    return b"".join(chunks), mime, f"whatsapp-voice.{ext}"

def _transcribe_media(media_id: str) -> str:
    api_key = _cfg("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("RxDesk voice transcription is not configured.")
    raw, mime, filename = _download_media(media_id)
    response = requests.post("https://api.openai.com/v1/audio/transcriptions",
        headers={"Authorization":f"Bearer {api_key}"},
        files={"file":(filename,raw,mime)},
        data={"model":_cfg("RXDESK_WHATSAPP_TRANSCRIPTION_MODEL","gpt-4o-mini-transcribe")},timeout=120)
    if not response.ok:
        raise RuntimeError("Voice transcription provider returned an error.")
    transcript = str(response.json().get("text") or "").strip()
    if not transcript:
        raise RuntimeError("No speech could be transcribed from that voice note.")
    return transcript[:12000]

def _run_analysis(app, analyze_func, presentation: str) -> dict:
    payload = {"presentation":presentation[:12000],
        "features":{"symptoms":presentation[:5000],"presentation":presentation[:12000]},
        "context":{"source":"WhatsApp","workflow":"clinician_review_draft"}}
    with app.test_request_context("/api/analyze",method="POST",json=payload):
        result = analyze_func()
        status = 200
        if isinstance(result,tuple):
            response,status = result[0],result[1]
        else:
            response = result
        response = app.make_response(response)
        data = response.get_json(silent=True) or {}
        if int(status) >= 400 or not data.get("analysis") or data.get("ai_enabled") is False:
            raise RuntimeError(data.get("error") or "RxDesk analysis could not create a draft.")
        return data

def _save_draft(save_func, presentation: str, analysis: dict, source: str, sender: str | None) -> str:
    record_id = str(uuid.uuid4())
    payload = {"prescriptionId":record_id,
        "fields":[
            {"label":"Source channel","value":"WhatsApp"},
            {"label":"Workflow","value":source},
            {"label":"Patient mobile number","value":sender or "Doctor-submitted case"},
            {"label":"Patient presentation","value":presentation[:12000]}],
        "presentation":presentation[:12000],"analysis":str(analysis.get("analysis") or "")[:18000],
        "medicationRows":[],"status":"AI draft - clinician review required","source_channel":"WhatsApp"}
    save_func(payload)
    return record_id

def _format_doctor_draft(record_id: str, sender: str | None, analysis: dict) -> str:
    triage = analysis.get("triage") or {}
    urgency = "URGENT REVIEW FLAGGED" if triage.get("urgent") else "Routine clinician review requested"
    red_flags = ", ".join(triage.get("red_flags") or []) or "None flagged by limited phrase screen"
    body = str(analysis.get("analysis") or "")
    base_url = _cfg("RXDESK_PUBLIC_BASE_URL", "https://prescription-writer.onrender.com").rstrip("/")
    review_url = f"{base_url}/admin/prescriptions/{record_id}"
    return (f"RxDesk WhatsApp — CLINICIAN REVIEW DRAFT\nReference: {record_id}\n"
        f"Sender: {sender or 'Doctor-submitted case'}\nStatus: NOT A PRESCRIPTION — NOT SIGNED\n"
        f"{urgency}\nRed flags: {red_flags}\n\nOpen protected RxDesk record (login required):\n{review_url}\n\n"
        f"{body[:2450]}\n\n"
        "Verify patient identity, history, examination, allergies and medicines. No treatment may be issued "
        "until a licensed clinician independently reviews and signs it.")[:3990]

def register_whatsapp_routes(app, analyze_func, save_func, emergency_detector):
    @app.get("/webhooks/whatsapp")
    def whatsapp_verify():
        mode, token, challenge = (request.args.get("hub.mode",""),request.args.get("hub.verify_token",""),
                                  request.args.get("hub.challenge",""))
        expected = _cfg("RXDESK_WHATSAPP_VERIFY_TOKEN")
        if expected and mode=="subscribe" and hmac.compare_digest(token,expected):
            return Response(challenge,mimetype="text/plain")
        return jsonify(error="WhatsApp webhook verification failed."),403

    @app.post("/webhooks/whatsapp")
    def whatsapp_receive():
        raw=request.get_data(cache=True)
        if not _verify_signature(raw,request.headers.get("X-Hub-Signature-256")):
            return jsonify(error="Invalid webhook signature or missing app secret."),401
        try: payload=json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError,json.JSONDecodeError): return jsonify(error="Invalid webhook payload."),400
        try:
            for entry in payload.get("entry",[]):
                for change in entry.get("changes",[]):
                    value=change.get("value",{})
                    if value.get("metadata",{}).get("phone_number_id") != _cfg("RXDESK_WHATSAPP_PHONE_NUMBER_ID"):
                        continue
                    for message in value.get("messages",[]):
                        message_id=str(message.get("id") or "")
                        sender=_digits(message.get("from",""))
                        if not message_id or not sender or not _claim_message(message_id): continue
                        success=False
                        try:
                            kind=message.get("type","")
                            doctors=_doctor_numbers()
                            doctor_attestation_consumed = False
                            # A doctor must explicitly attest to patient permission before a case is analysed.
                            # For a voice note, consume the one-use attestation before downloading audio.
                            if sender in doctors and kind=="audio":
                                if not _consume_doctor_attestation(sender):
                                    _send_text(sender,"Before sending a patient case by voice, send CONSENT YES. This confirms the patient has been informed and has consented to this AI processing and sharing with the authorised clinical team. The attestation expires after 15 minutes and is used once.")
                                    success=True
                                    continue
                                doctor_attestation_consumed = True
                            # Do not download or transcribe a patient's voice note before explicit consent.
                            if kind=="audio" and sender not in doctors and not _has_consent(sender):
                                _send_text(sender,"Welcome to RxDesk WhatsApp. If you continue, your voice note will be transcribed/processed by AI and shared with an authorised doctor for review. This is not an emergency service and no prescription is issued automatically. For an emergency in India, call 112 or go to the nearest emergency department now. Reply YES to consent or STOP to opt out.")
                                success=True
                                continue
                            if kind=="text":
                                text=str((message.get("text") or {}).get("body") or "").strip()
                            elif kind=="audio":
                                text=_transcribe_media(str((message.get("audio") or {}).get("id") or ""))
                            else:
                                _send_text(sender,"Please send a text message or WhatsApp voice note. For emergencies in India, call 112 or go to the nearest emergency department.")
                                success=True
                                continue

                            if sender in doctors:
                                if kind=="text" and text.strip().upper() in {"CONSENT YES","CONSENTED"}:
                                    _set_doctor_attestation(sender)
                                    _send_text(sender,"Patient-permission attestation recorded for one case. It expires in 15 minutes. Now send DRAFT: followed by a de-identified patient presentation, or send one voice note. Use this only after the patient has been informed and consented to the AI processing and sharing.")
                                    success=True
                                    continue
                                if kind=="text":
                                    match=re.match(r"^\s*(?:DRAFT|ANALYZE)\s*[:\-]?\s*(.+)$",text,flags=re.I|re.S)
                                    if not match:
                                        _send_text(sender,"Doctor mode: first send CONSENT YES after confirming the patient's permission. Then send DRAFT: followed by a de-identified presentation, or send a voice note.")
                                        success=True
                                        continue
                                    text=match.group(1).strip()
                                    if not _consume_doctor_attestation(sender):
                                        _send_text(sender,"This case needs a fresh patient-permission attestation. Send CONSENT YES, then send the DRAFT within 15 minutes.")
                                        success=True
                                        continue
                                if not doctor_attestation_consumed and kind=="audio":
                                    doctor_attestation_consumed=True
                                if not text: raise RuntimeError("No clinical presentation was received.")
                                flags=emergency_detector(text)
                                if flags:
                                    data={"analysis":"URGENT: possible emergency red-flag phrase detected. AI analysis was skipped to avoid delaying immediate clinical assessment. This is not a diagnosis or validated triage result.",
                                          "triage":{"urgent":True,"red_flags":flags}}
                                else:
                                    data=_run_analysis(app,analyze_func,text)
                                record_id=_save_draft(save_func,text,data,"doctor_submitted",None)
                                _send_text(sender,_format_doctor_draft(record_id,None,data))
                                success=True
                                continue

                            command=text.strip().upper()
                            if command in {"STOP","UNSUBSCRIBE","CANCEL"}:
                                _set_consent(sender,False)
                                _send_text(sender,"You have opted out of RxDesk WhatsApp AI processing. No further messages will be processed automatically. Contact hospital reception for assistance.")
                                success=True
                                continue
                            if command in {"YES","START","CONSENT"}:
                                _set_consent(sender,True)
                                _send_text(sender,"Thank you. Consent recorded. You may now send your symptom description as text or a voice note. RxDesk creates a draft for doctor review only; it does not diagnose or prescribe.")
                                success=True
                                continue

                            if not _has_consent(sender):
                                flags=emergency_detector(text) if kind=="text" else []
                                if flags:
                                    _send_text(sender,"Your message may describe an emergency. Do not wait for WhatsApp or AI. Call 112 in India or go to the nearest emergency department immediately.")
                                else:
                                    _send_text(sender,"Welcome to RxDesk WhatsApp. If you continue, your text or voice note will be transcribed/processed by AI and shared with an authorised doctor for review. This is not an emergency service and no prescription is issued automatically. Reply YES to consent or STOP to opt out.")
                                success=True
                                continue

                            if not doctors:
                                _send_text(sender,"Your consent is noted, but authorised doctor WhatsApp numbers are not configured. Please contact hospital reception.")
                                success=True
                                continue
                            flags=emergency_detector(text)
                            if flags:
                                data={"analysis":"URGENT: possible emergency red-flag phrase detected. AI analysis was skipped to avoid delaying immediate clinical assessment. This is not a diagnosis or validated triage result.",
                                      "triage":{"urgent":True,"red_flags":flags}}
                            else:
                                data=_run_analysis(app,analyze_func,text)
                            record_id=_save_draft(save_func,text,data,"patient_submitted",sender)
                            priority = "URGENT" if (data.get("triage") or {}).get("urgent") else "Routine"
                            # Patient-originated alerts use an approved Utility template.
                            # Do not send full clinical narratives to doctors over WhatsApp.
                            for doctor in sorted(doctors):
                                _send_doctor_template(doctor, record_id, priority)
                            if (data.get("triage") or {}).get("urgent"):
                                _send_text(sender,"Your message has been forwarded for urgent clinician review. Automated screening may miss emergencies. For severe illness, chest pain, breathing difficulty, stroke symptoms, heavy bleeding or loss of consciousness, call 112 or go to the nearest emergency department now.")
                            else:
                                _send_text(sender,"Your message has been sent to the hospital's authorised clinical team for review. This AI draft is not a diagnosis or prescription. A doctor must assess you and approve any treatment.")
                            success=True
                        except Exception:
                            app.logger.exception("RxDesk WhatsApp processing failed; message content was not logged.")
                            try: _send_text(sender,"RxDesk could not process that message right now. Please contact hospital reception. For emergencies in India, call 112 or go to the nearest emergency department.")
                            except Exception: pass
                        finally:
                            _finish_message(message_id,success)
            return jsonify(received=True),200
        except Exception:
            app.logger.exception("RxDesk WhatsApp webhook infrastructure error.")
            return jsonify(error="Webhook temporarily unavailable."),503

    @app.get("/admin/whatsapp")
    def whatsapp_admin_status():
        auth=request.authorization
        password=_cfg("RXDESK_ADMIN_PASSWORD")
        if not password: return Response("Configure RXDESK_ADMIN_PASSWORD first.",status=503,mimetype="text/plain")
        supplied=auth.password if auth and auth.password else ""
        if not (auth and auth.username=="admin" and hmac.compare_digest(supplied,password)):
            return Response("Admin login required.",status=401,
                headers={"WWW-Authenticate":'Basic realm="RxDesk WhatsApp"'},mimetype="text/plain")
        configured=all([_cfg("RXDESK_WHATSAPP_ACCESS_TOKEN"),_cfg("RXDESK_WHATSAPP_PHONE_NUMBER_ID"),
            _cfg("RXDESK_WHATSAPP_VERIFY_TOKEN"),_cfg("RXDESK_WHATSAPP_APP_SECRET"),
            _cfg("RXDESK_WHATSAPP_CONSENT_HASH_KEY"),_doctor_numbers()])
        page="""<!doctype html><html><head><meta name="viewport" content="width=device-width">
        <title>RxDesk WhatsApp</title><style>body{font:16px system-ui;background:#f3f6fa;color:#182230;margin:0;padding:24px}
        main{max-width:760px;margin:auto;background:white;border:1px solid #dce4ed;border-radius:14px;padding:22px}
        code{background:#f1f4f8;padding:3px 6px;border-radius:5px}li{margin:9px 0}.ok{color:#087653}.warn{color:#9a5800}</style></head><body><main>
        <h1>RxDesk · WhatsApp integration</h1><p class="%s"><b>%s</b></p><p>Webhook URL: <code>/webhooks/whatsapp</code></p>
        <h2>Configured services</h2><ul><li>WhatsApp Cloud API: %s</li><li>Doctor allow-list: %s number(s)</li>
        <li>OpenAI API: %s</li><li>Encrypted clinical database: %s</li><li>Consent hash key: %s</li></ul>
        <h2>Workflow</h2><ol><li>Patient receives AI-processing notice and must reply YES.</li>
        <li>Patient text or voice note is transcribed/analysed and stored as an encrypted draft.</li>
        <li>Authorised doctor receives the draft on WhatsApp.</li><li>Doctor reviews the full record in RxDesk. Nothing is automatically signed or sent.</li>
        <li>Doctor can send DRAFT: ... or a voice note to start a doctor-submitted draft.</li></ol>
        <p>Not an emergency service or autonomous prescribing system.</p></main></body></html>""" % (
            "ok" if configured else "warn",
            "Configuration looks complete" if configured else "Configuration incomplete — add required Render environment variables",
            "configured" if _cfg("RXDESK_WHATSAPP_ACCESS_TOKEN") and _cfg("RXDESK_WHATSAPP_PHONE_NUMBER_ID") else "not configured",
            len(_doctor_numbers()),"configured" if _cfg("OPENAI_API_KEY") else "not configured",
            "configured" if _cfg("RXDESK_CLINICAL_DATABASE_URL") else "not configured",
            "configured" if _cfg("RXDESK_WHATSAPP_CONSENT_HASH_KEY") else "not configured")
        return Response(page,mimetype="text/html")
