import os
import re
import json
import bz2
import base64
from functools import lru_cache
from pathlib import Path

import requests
from flask import Flask, jsonify, render_template, request

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
ROOT = Path(__file__).resolve().parent
REFERENCE_DIR = ROOT / "clinical_reference"

def _get_records(payload):
    if isinstance(payload, dict):
        records = payload.get("records") or payload.get("cases") or []
    elif isinstance(payload, list):
        records = payload
    else:
        records = []
    result = []
    for n, item in enumerate(records, 1):
        if isinstance(item, dict):
            row = {
                "diagnosis": item.get("Diagnosis") or item.get("diagnosis") or "",
                "symptoms": item.get("Symptoms") or item.get("symptoms") or "",
                "clinical": item.get("Clinical") or item.get("clinical") or "",
                "investigation": item.get("Investigation") or item.get("investigation") or "",
                "treatment": item.get("Treatment") or item.get("treatment") or "",
            }
        elif isinstance(item, (list, tuple)) and len(item) >= 5:
            row = dict(zip(("diagnosis", "symptoms", "clinical", "investigation", "treatment"), item[:5]))
        else:
            continue
        row = {k: str(v or "").strip() for k, v in row.items()}
        if any(row.values()):
            row["reference_id"] = f"WB-{n:03d}"
            result.append(row)
    return result

@lru_cache(maxsize=1)
def load_reference():
    try:
        shards = sorted(REFERENCE_DIR.glob("reference_*.bin"))
        if not shards:
            return []
        compressed = b"".join(p.read_bytes() for p in shards)
        raw = bz2.decompress(compressed)
        return _get_records(json.loads(raw.decode("utf-8")))
    except Exception as exc:
        app.logger.exception("Clinical reference could not be loaded: %s", exc)
        return []

STOPWORDS = set("""the and for with from that this then than have has had are was were patient presents present complaint complaints since about into over under after before during without with also there their his her she he they them of in on at to by a an is it as be been being or not no yes do does did can could would should will may might this these those""".split())

def _tokens(text):
    return {w for w in re.findall(r"[a-zA-Z][a-zA-Z0-9+-]{2,}", (text or "").lower()) if w not in STOPWORDS}

def search_reference(query, limit=7):
    records = load_reference()
    terms = _tokens(query)
    if not records or not terms:
        return []
    scored = []
    for rec in records:
        fields = {
            "diagnosis": _tokens(rec["diagnosis"]),
            "symptoms": _tokens(rec["symptoms"]),
            "clinical": _tokens(rec["clinical"]),
            "investigation": _tokens(rec["investigation"]),
            "treatment": _tokens(rec["treatment"]),
        }
        score = (
            5 * len(terms & fields["diagnosis"]) +
            4 * len(terms & fields["symptoms"]) +
            2 * len(terms & fields["clinical"]) +
            len(terms & fields["investigation"]) +
            len(terms & fields["treatment"])
        )
        if score:
            scored.append((score, rec))
    scored.sort(key=lambda x: (-x[0], x[1]["reference_id"]))
    return [dict(rec, match_score=score) for score, rec in scored[:limit]]

@app.get("/")
def home():
    return render_template("index.html")

@app.get("/health")
def health():
    records = load_reference()
    return jsonify(status="ok", service="rxdesk", clinical_reference_records=len(records))

@app.get("/api/reference-status")
def reference_status():
    records = load_reference()
    diagnoses = sorted({r["diagnosis"] for r in records if r["diagnosis"]})
    return jsonify(available=bool(records), records=len(records), distinct_diagnoses=len(diagnoses),
                   source="Common Clinical Diagnoses.xlsx", fields=["diagnosis", "symptoms", "clinical", "investigation", "treatment"])

@app.post("/api/transcribe")
def transcribe():
    if not OPENAI_API_KEY:
        return jsonify(error="Voice-to-text is not configured. Add OPENAI_API_KEY in Render Environment."), 503
    audio = request.files.get("audio")
    if not audio:
        return jsonify(error="No audio recording was received. Please record again."), 400
    language = (request.form.get("language") or "").strip().lower()
    # The transcription API accepts ISO-639-1 language codes; empty lets it detect the language.
    language = language[:2] if re.match(r"^[a-z]{2}([-_].*)?$", language) else ""
    try:
        files = {"file": (audio.filename or "patient-recording.webm", audio.stream, audio.mimetype or "application/octet-stream")}
        data = {"model": "gpt-transcribe"}
        if language:
            data["language"] = language
        response = requests.post(
            "https://api.openai.com/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {OPENAI_API_KEY}"},
            files=files, data=data, timeout=150
        )
        if not response.ok:
            return jsonify(error="Transcription provider error: " + response.text[:1000]), 502
        return jsonify(text=response.json().get("text", ""))
    except requests.RequestException as exc:
        app.logger.exception("Transcription request failed")
        return jsonify(error="Could not reach the transcription service. Please try again."), 502

@app.post("/api/analyze")
def analyze():
    if not OPENAI_API_KEY:
        return jsonify(error="AI analysis is not configured. Add OPENAI_API_KEY in Render Environment."), 503
    payload = request.get_json(silent=True) or {}
    transcript = str(payload.get("transcript") or "").strip()
    if not transcript:
        return jsonify(error="Record or type the patient's presentation first."), 400
    context = payload.get("context") or {}
    context_text = json.dumps(context, ensure_ascii=False)[:9000]
    query = transcript + " " + context_text
    matches = search_reference(query, limit=7)
    source_block = []
    for rec in matches:
        source_block.append({
            "reference_id": rec["reference_id"],
            "diagnosis": rec["diagnosis"],
            "symptoms": rec["symptoms"],
            "clinical": rec["clinical"],
            "investigation": rec["investigation"],
            "treatment": rec["treatment"]
        })
    system_prompt = """You are a clinician-facing clinical decision-support assistant for documentation and diagnostic reasoning.
This is not an autonomous diagnostic or prescribing system. A qualified treating clinician must examine the patient, verify all facts, and approve any final plan.

Use the PATIENT PRESENTATION and the RETRIEVED WORKBOOK RECORDS below.
The workbook is a user-supplied clinical reference, not a verified or necessarily current guideline. Preserve its wording and distinguish source content from your medical reasoning.
Never claim that a workbook entry supports information it does not contain. Cite workbook material only by its reference_id, and only when it truly supports the statement.

Return a JSON object with exactly these keys:
{
 "case_summary": "short factual summary without invented facts",
 "hpi_draft": "structured HPI using only stated facts; preserve negations",
 "differentials": [
   {"diagnosis":"candidate diagnosis", "priority":"higher / intermediate / lower consideration", "supporting_findings":["facts from presentation"], "against_or_missing":["contradictory or not-yet-asked facts"], "reasoning":"why it is considered", "workbook_refs":["WB-001"]}
 ],
 "questions_to_ask": ["focused missing history questions"],
 "red_flags": [{"finding":"...","why_it_matters":"...","urgency":"emergency assessment / prompt assessment / clarify"}],
 "investigations": [{"test":"...","reason":"...","source":"workbook / clinical reasoning","workbook_refs":["WB-001"]}],
 "medication_options": [{"medicine_or_class":"...","what_workbook_says":"faithful, concise extraction of relevant treatment reference","workbook_refs":["WB-001"],"safety_checks":["allergies, contraindications, interactions, pregnancy, renal/hepatic status, age, weight or other relevant checks"]}],
 "management_notes": ["non-prescriptive clinician considerations"],
 "uncertainties": ["transcription or source limitations"]
}

Clinical reasoning rules:
- Provide up to 5 plausible differentials, ranked qualitatively, not numerical probabilities. Do not state a definitive diagnosis from history alone.
- Include dangerous time-critical possibilities when warranted by the reported symptoms; tell the clinician to assess urgently when appropriate.
- Do not invent vital signs, examination findings, duration, risk factors, tests or negative symptoms. Missing is not the same as absent.
- Investigations may be proposed as general clinical reasoning, but label that source accurately. If the workbook has a relevant investigation, cite its record.
- MEDICATIONS: Only mention medicine names/classes when they are explicitly present in a retrieved workbook treatment field. Do not invent a drug or class. Do not give patient-specific dose, route, frequency, duration or quantity. If no relevant medicine is in the source, return an empty medication_options array and explain that no relevant medication entry was found. Highlight clinician checks and guideline verification.
- Do not produce a ready-to-sign prescription.
- Use cautious, concise clinical language. If the presentation suggests an emergency, prioritise triage and immediate assessment over routine differential lists.
"""
    user_content = (
        "PATIENT PRESENTATION (may be transcribed; preserve original meaning):\n" + transcript +
        "\n\nOPTIONAL CLINICIAN CONTEXT (unverified unless clinician confirms):\n" + context_text +
        "\n\nRETRIEVED WORKBOOK RECORDS (only relevant records selected by keyword matching):\n" +
        json.dumps(source_block, ensure_ascii=False)
    )
    try:
        response = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {OPENAI_API_KEY}", "Content-Type": "application/json"},
            json={"model": "gpt-4o-mini", "temperature": 0.2,
                  "response_format": {"type": "json_object"},
                  "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_content}]},
            timeout=120
        )
        if not response.ok:
            app.logger.error("AI analysis provider returned %s: %s", response.status_code, response.text[:1000])
            return jsonify(error="AI analysis provider error. Check the Render logs and API account configuration."), 502
        text = response.json()["choices"][0]["message"]["content"]
        try:
            analysis = json.loads(text)
        except (TypeError, json.JSONDecodeError):
            analysis = {"case_summary": text, "differentials": [], "questions_to_ask": [],
                        "red_flags": [], "investigations": [], "medication_options": [],
                        "management_notes": [], "uncertainties": ["AI response was not valid JSON; clinician must review."]}
        return jsonify(analysis=analysis, reference_matches=matches, reference_count=len(load_reference()))
    except (requests.RequestException, KeyError, IndexError, ValueError):
        app.logger.exception("AI analysis request failed")
        return jsonify(error="AI analysis failed. Please retry or review the Render logs."), 502

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
