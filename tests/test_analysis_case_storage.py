import app as rxdesk


class FakeAIResponse:
    ok = True

    def json(self):
        return {"choices": [{"message": {"content": "AI-GENERATED CLINICAL SUPPORT DRAFT — TEST ONLY"}}]}


def test_analysis_endpoint_requires_clinical_storage_key(monkeypatch):
    monkeypatch.setattr(rxdesk, "RXDESK_CLINICAL_WRITE_TOKEN", "test-clinical-key")
    monkeypatch.setattr(rxdesk, "_save_analytics_event", lambda *args, **kwargs: None)
    client = rxdesk.app.test_client()

    response = client.post(
        "/api/analyze",
        json={"transcript": "fictional patient with cough for two days"},
    )

    assert response.status_code == 401
    assert "clinical storage access key" in response.get_json()["error"].lower()


def test_analysis_saves_full_form_snapshot_and_generated_output(monkeypatch):
    monkeypatch.setattr(rxdesk, "RXDESK_CLINICAL_WRITE_TOKEN", "test-clinical-key")
    monkeypatch.setattr(rxdesk, "OPENAI_API_KEY", "test-provider-key")
    monkeypatch.setattr(rxdesk, "_save_analytics_event", lambda *args, **kwargs: None)
    monkeypatch.setattr(rxdesk.requests, "post", lambda *args, **kwargs: FakeAIResponse())

    captured = {}

    def fake_save_case(payload):
        captured.update(payload)
        return {
            "analysis_case_id": payload["analysis_case_id"],
            "analysis_run_count": 1,
            "stored": True,
        }

    monkeypatch.setattr(rxdesk, "save_analysis_case", fake_save_case)
    client = rxdesk.app.test_client()
    case_id = "c1f3af3b-bc17-4b79-95e2-90da2b09b710"
    run_id = "e429bb9b-1c61-4ad5-8ea2-2b672fc95d13"
    form_snapshot = [
        {"id": "pname", "label": "Patient name", "value": "Fictional Test Patient"},
        {"id": "transcript", "label": "Patient presentation", "value": "Cough for two days"},
        {"id": "bp", "label": "Blood pressure", "value": "120/80"},
    ]

    response = client.post(
        "/api/analyze",
        headers={"X-RxDesk-Clinical-Token": "test-clinical-key"},
        json={
            "analysis_case_id": case_id,
            "analysis_run_id": run_id,
            "transcript": "Cough for two days",
            "presentation": "Cough for two days",
            "features": {"symptoms": "cough", "signs": "", "history": ""},
            "context": {"patient_details": {"age": "45", "sex": "Female"}},
            "patient_history": {"allergies": "none known"},
            "case_snapshot": form_snapshot,
        },
    )

    assert response.status_code == 200
    data = response.get_json()
    assert data["case_saved"] is True
    assert data["analysis_case_id"] == case_id
    assert data["analysis_run_count"] == 1
    assert captured["input"]["presentation"] == "Cough for two days"
    assert captured["input"]["form_snapshot"] == form_snapshot
    assert captured["input"]["patient_history"]["allergies"] == "none known"
    assert captured["generated"]["analysis"] == "AI-GENERATED CLINICAL SUPPORT DRAFT — TEST ONLY"
    assert captured["generated"]["triage"]["urgent"] is False
