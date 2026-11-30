import os
import requests
from flask import Flask, jsonify, render_template, request

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")

@app.get("/")
def home():
    return render_template("index.html")

@app.get("/health")
def health():
    return jsonify(status="ok", service="rxdesk")

@app.post("/api/transcribe")
def transcribe():
    if not OPENAI_API_KEY:
        return jsonify(error="Voice-to-text service is not configured. Add OPENAI_API_KEY in Render Environment."), 503
    audio = request.files.get("audio")
    if not audio:
        return jsonify(error="No audio file received. Please record again."), 400
    language = (request.form.get("language") or "en").split("-")[0].lower()
    try:
        response = requests.post(
            "https://api.openai.com/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {OPENAI_API_KEY}"},
            files={"file": (audio.filename or "recording.webm", audio.stream, audio.mimetype or "application/octet-stream")},
            data={"model": "gpt-4o-mini-transcribe", "language": language},
            timeout=120,
        )
        if not response.ok:
            return jsonify(error="Transcription provider error: " + response.text[:1200]), 502
        return jsonify(text=response.json().get("text", ""))
    except requests.RequestException as exc:
        return jsonify(error=f"Could not reach transcription service: {exc}"), 502

@app.post("/api/analyze")
def analyze():
    if not OPENAI_API_KEY:
        return jsonify(error="AI analysis is not configured. Add OPENAI_API_KEY in Render Environment."), 503
    payload = request.get_json(silent=True) or {}
    transcript = (payload.get("transcript") or "").strip()
    if not transcript:
        return jsonify(error="Add or record a patient presentation first."), 400
    context = payload.get("context") or {}
    prompt = """You assist a licensed clinician with documentation, not diagnosis or prescribing.
Use only information explicitly supplied. Do not invent findings, diagnoses, tests, or treatment.
Do not recommend or select medicines, doses, routes, frequencies, or durations.
Preserve the patient's original meaning and negations. Identify unclear/missing information as questions.
Flag potentially urgent symptoms for clinician assessment without making a diagnosis.
Return concise sections: 1) Cleaned patient narrative (retain original language where feasible; translate only if necessary and label it), 2) HPI draft using only stated facts, 3) Relevant positives, 4) Relevant negatives explicitly stated, 5) Allergies/medication/history mentioned, 6) Red flags requiring clinician assessment, 7) Missing details/questions, 8) Transcription uncertainties.
Clearly label this as an AI-generated draft requiring clinician verification."""
    user_content = "PATIENT PRESENTATION:\n" + transcript + "\n\nCLINICIAN-ENTERED CONTEXT (may be incomplete):\n" + str(context)
    try:
        response = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {OPENAI_API_KEY}", "Content-Type": "application/json"},
            json={"model": "gpt-4o-mini", "temperature": 0.2, "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": user_content}]},
            timeout=90,
        )
        if not response.ok:
            return jsonify(error="AI provider error: " + response.text[:1200]), 502
        result = response.json()["choices"][0]["message"]["content"]
        return jsonify(analysis=result)
    except (requests.RequestException, KeyError, IndexError) as exc:
        return jsonify(error=f"AI analysis failed: {exc}"), 502

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
