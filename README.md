# RxDesk — Prescription Writer AI

A clinician-supervised prescription workspace with multilingual voice capture, editable transcription, clinical reference search, and printable prescriptions.

## Safety
This is a prototype, not a validated diagnostic or prescribing system. Voice transcripts and catalogue matches are prompts for clinician review only. It must not autonomously diagnose or prescribe medicines, doses, or durations. Verify the transcript, allergies, vitals, examination, diagnosis, interactions, contraindications, and current local guidance before signing.

## Deployment
Python Flask app. Build: `pip install -r requirements.txt`. Start: `gunicorn app:app`. Health check: `/health`.

## Voice input
Microphone transcription uses the browser Web Speech API where supported. Browser and language support vary. Review all names, numbers, negations, allergies, and medication details. Do not enter real patient data until privacy, security, consent, and institutional governance reviews are complete.
