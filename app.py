import io
import os
import re
import requests
from flask import Flask, jsonify, render_template, request

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
REFERENCE_RECORDS = []
REFERENCE_STATUS = {"loaded": False, "count": 0, "filename": None, "message": "Upload your clinical reference workbook (.xlsx) to start."}

def s(value, limit=1600):
    if value is None:
        return ""
    return str(value).strip()[:limit]

def normalize(value):
    return re.sub(r"[^a-z0-9]+", " ", s(value).lower()).strip()

def tokens(value):
    stop = {"the","and","for","with","from","that","this","there","have","has","had","was","were","are","is","of","to","in","on","at","by","a","an","as","or","not","no","patient","history","since","days","day","week","weeks","month","months","year","years"}
    return {w for w in normalize(value).split() if len(w) > 2 and w not in stop}

def load_xlsx_reference(file_bytes, filename):
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        ws = wb[wb.sheetnames[0]]
        rows = ws.iter_rows(values_only=True)
        headers = [normalize(x).replace(" ", "_") for x in next(rows)]
        def pick(row, *names):
            for name in names:
                key = normalize(name).replace(" ", "_")
                if key in headers:
                    ix = headers.index(key)
                    if ix < len(row):
                        return s(row[ix])
            return ""
        records = []
        for row_number, row in enumerate(rows, start=2):
            diagnosis = pick(row, "Diagnosis")
            if not diagnosis:
                continue
            rec = {
                "source_row": row_number,
                "region": pick(row, "REGION", "Region"),
                "area": pick(row, "Area"),
                "tissue": pick(row, "Tissue"),
                "diagnosis": diagnosis,
                "symptoms": pick(row, "Symptoms"),
                "clinical": pick(row, "Clinical"),
                "investigation": pick(row, "Investigation", "Investigations"),
                "final": pick(row, "Final", "Final Diagnosis"),
                "treatment": pick(row, "Treatment", "Management"),
                "counselling": pick(row, "counselling", "Counselling"),
            }
            records.append(rec)
        wb.close()
        if not records:
            raise ValueError("No rows with a Diagnosis value were found in the first worksheet.")
        return records
    except Exception as exc:
        raise ValueError(f"Could not read workbook: {exc}") from exc

def rank_reference(query, limit=8):
    if not REFERENCE_RECORDS:
        return []
    qtokens = tokens(query)
    if not qtokens:
        return []
    scored = []
    for rec in REFERENCE_RECORDS:
        fields = [
            (rec.get("diagnosis", ""), 4.0),
            (rec.get("symptoms", ""), 3.0),
            (rec.get("clinical", ""), 2.0),
            (rec.get("final", ""), 2.0),
            (rec.get("investigation", ""), 1.2),
            (rec.get("treatment", ""), 0.7),
            (rec.get("area", ""), 0.6),
            (rec.get("region", ""), 0.4),
        ]
        score = 0.0
        matched = set()
        for value, weight in fields:
            overlap = qtokens.intersection(tokens(value))
            score += len(overlap) * weight
            matched.update(overlap)
        if score > 0:
            scored.append((score, len(matched), rec))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [
        {
            **rec,
            "match_score": round(score, 1),
            "matched_terms": sorted(qtokens.intersection(
                tokens(" ".join([rec.get("diagnosis",""),rec.get("symptoms",""),rec.get("clinical",""),rec.get("final","")]))
            ))[:12],
        }
        for score, _, rec in scored[:limit]
    ]

@app.get("/")
def home():
    return render_template("index.html")

@app.get("/health")
def health():
    return jsonify(
        status="ok",
        service="rxdesk",
        clinical_reference_loaded=REFERENCE_STATUS["loaded"],
        clinical_reference_count=REFERENCE_STATUS["count"],
    )

@app.get("/api/reference/status")
def reference_status():
    return jsonify(REFERENCE_STATUS)

@app.post("/api/reference/upload")
def upload_reference():
    global REFERENCE_RECORDS, REFERENCE_STATUS
    uploaded = request.files.get("reference_file")
    if not uploaded or not uploaded.filename:
        return jsonify(error="Choose the Common Clinical Diagnoses .xlsx workbook first."), 400
    if not uploaded.filename.lower().endswith(".xlsx"):
        return jsonify(error="Please upload an .xlsx Excel workbook."), 400
    try:
        records = load_xlsx_reference(uploaded.read(), uploaded.filename)
        REFERENCE_RECORDS = records
        REFERENCE_STATUS = {
            "loaded": True,
            "count": len(records),
            "filename": uploaded.filename,
            "message": "Workbook loaded into the current RxDesk instance. It will need re-uploading after a server restart or redeploy unless stored persistently.",
        }
        return jsonify(REFERENCE_STATUS)
    except ValueError as exc:
        return jsonify(error=str(exc)), 422

@app.post("/api/transcribe")
def transcribe():
    if not OPENAI_API_KEY:
        return jsonify(error="Voice-to-text is not configured. Add OPENAI_API_KEY in Render Environment."), 503
    audio = request.files.get("audio")
    if not audio:
        return jsonify(error="No audio file received. Please record again."), 400
    language = (request.form.get("language") or "en").split("-")[0].lower()
    try:
        response = requests.post(
            "https://api.openai.com/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {OPENAI_API_KEY}"},
            files={"file": (audio.filename or "recording.webm", audio.stream, audio.mimetype or "application/octet-stream")},
            data=[("model", "gpt-transcribe"), ("languages", language)],
            timeout=120,
        )
        if not response.ok:
            return jsonify(error="Transcription provider error: " + response.text[:1000]), 502
        return jsonify(text=response.json().get("text", ""))
    except requests.RequestException as exc:
        return jsonify(error=f"Could not reach transcription service: {exc}"), 502

@app.post("/api/analyze")
def analyze():
    if not OPENAI_API_KEY:
        return jsonify(error="AI analysis is not configured. Add OPENAI_API_KEY in Render Environment."), 503
    payload = request.get_json(silent=True) or {}
    transcript = s(payload.get("transcript"), 12000)
    if not transcript:
        return jsonify(error="Record or type the patient's presentation first."), 400
    context = payload.get("context") or {}
    query_text = transcript + " " + s(context, 6000)
    matches = rank_reference(query_text, limit=8)
    source_text = []
    for item in matches:
        source_text.append(
            "WORKBOOK SOURCE ROW {row} | Diagnosis: {diagnosis} | Region: {region} | Area: {area}\n"
            "Symptoms: {symptoms}\nClinical: {clinical}\nInvestigations: {investigation}\n"
            "Final: {final}\nTreatment reference: {treatment}\nCounselling: {counselling}".format(**item)
        )
    reference_context = "\n\n".join(source_text) if source_text else "No matching workbook rows were retrieved. Do not claim workbook support."
    system_prompt = """You are a clinician-facing clinical decision-support and documentation assistant.
You are not a doctor, diagnostic authority, or autonomous prescriber. Produce a careful DRAFT for a qualified clinician to review.

Use the patient's stated facts only. Preserve negations and uncertainty. Do not invent examination findings, test results, allergies, age, sex, pregnancy status, or medication history.
Give a ranked differential diagnosis (usually 3-5 where appropriate), not a definitive diagnosis. For each candidate, state why it fits, what is missing or argues against it, and what finding/test would help distinguish it.
Clearly separate likely diagnoses from dangerous must-not-miss diagnoses. Include focused questions, examination points and red flags. Explain why each investigation is useful.
Medication discussion must be a clinician-facing reference only: mention medicine names only if they appear in the uploaded workbook's retrieved Treatment text. Never invent a medicine. Never provide patient-specific dose, route, frequency, duration or quantity. Explicitly state that current guidelines, allergy status, age/weight, pregnancy, renal/hepatic function, comorbidities and interactions must be checked before prescribing. State when the history alone is insufficient.
Identify emergency red flags and recommend urgent in-person assessment where clinically warranted. If an emergency is possible, put this first.
Give focused follow-up questions and focused physical examination points.
Suggest appropriate investigations with a reason; distinguish urgent from non-urgent.
Discuss management and medication options only as clinician-review considerations. Do NOT issue a ready-to-sign prescription or instruct the patient to self-medicate. Do NOT invent a dose, frequency, route or duration. Do not infer that a medicine is safe for this patient. Explicitly call out missing safety checks (allergy, age/weight, pregnancy/lactation, renal/hepatic function, comorbidities, current medications, interactions, vitals and relevant labs).
When mentioning a drug or treatment from the uploaded workbook, cite the exact workbook source row. Workbook treatment text is a reference from the user's file, not proof of current guideline compliance. If the workbook does not support a medication option, say so and label any general clinical consideration as model-generated and requiring independent guideline verification.
Never force a match: say when workbook matches are weak or unrelated.
Use these headings:
1. Patient narrative (cleaned, without changing meaning)
2. Problem representation
3. Ranked differential diagnosis
4. Red flags / urgency
5. Questions still to ask
6. Focused examination
7. Investigations to consider
8. Management and medication considerations (doctor review only)
9. Workbook matches and limitations
10. Critical safety checks before prescribing

Clearly mark the entire output: AI-GENERATED CLINICAL SUPPORT DRAFT — NOT A DIAGNOSIS OR PRESCRIPTION."""
    user_content = (
        "PATIENT PRESENTATION / TRANSCRIPT:\n" + transcript +
        "\n\nCLINICIAN-ENTERED CONTEXT:\n" + str(context) +
        "\n\nRETRIEVED ROWS FROM THE UPLOADED COMMON CLINICAL DIAGNOSES WORKBOOK:\n" + reference_context
    )
    try:
        response = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {OPENAI_API_KEY}", "Content-Type": "application/json"},
            json={
                "model": "gpt-4o-mini",
                "temperature": 0.2,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
            },
            timeout=90,
        )
        if not response.ok:
            return jsonify(error="AI provider error: " + response.text[:1000]), 502
        analysis = response.json()["choices"][0]["message"]["content"]
        return jsonify(analysis=analysis, matches=matches, reference_status=REFERENCE_STATUS)
    except (requests.RequestException, KeyError, IndexError) as exc:
        return jsonify(error=f"AI analysis failed: {exc}"), 502

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
