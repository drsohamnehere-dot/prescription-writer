import json
from unittest.mock import patch

from cryptography.fernet import Fernet

import department_store


class FakeResult:
    def __init__(self, row=None):
        self.row = row

    def fetchone(self):
        return self.row


class FakeAnalysisConnection:
    def __init__(self, records):
        self.records = records

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, query, params=()):
        if "INSERT INTO rxdesk_clinical.analysis_cases" in query:
            case_id, encrypted = params
            self.records.setdefault(case_id, {"payload_ciphertext": encrypted, "run_count": 0})
            return FakeResult()
        if "SELECT payload_ciphertext" in query:
            case_id = params[0]
            record = self.records.get(case_id)
            return FakeResult((record["payload_ciphertext"],) if record else None)
        if "UPDATE rxdesk_clinical.analysis_cases" in query:
            run_count, encrypted, case_id = params
            self.records[case_id]["run_count"] = run_count
            self.records[case_id]["payload_ciphertext"] = encrypted
            return FakeResult()
        raise AssertionError("Unexpected SQL in test: " + query)


def test_analysis_runs_append_to_same_encrypted_case(monkeypatch):
    key = Fernet.generate_key()
    cipher = Fernet(key)
    records = {}
    monkeypatch.setattr(department_store, "_cipher", lambda: cipher)
    monkeypatch.setattr(department_store, "ensure_schema", lambda: None)
    monkeypatch.setattr(department_store, "_connection", lambda: FakeAnalysisConnection(records))

    case_id = "c1f3af3b-bc17-4b79-95e2-90da2b09b710"
    first = department_store.save_analysis_case({
        "analysis_case_id": case_id,
        "analysis_run_id": "e429bb9b-1c61-4ad5-8ea2-2b672fc95d13",
        "input": {"form_snapshot": [{"id": "transcript", "value": "cough"}]},
        "generated": {"analysis": "First draft"},
    })
    second = department_store.save_analysis_case({
        "analysis_case_id": case_id,
        "analysis_run_id": "a6a95db2-5e02-47d0-a9eb-1f0b7ad5b090",
        "input": {"form_snapshot": [{"id": "transcript", "value": "cough and fever"}]},
        "generated": {"analysis": "Second draft"},
    })

    stored = json.loads(cipher.decrypt(records[case_id]["payload_ciphertext"]).decode("utf-8"))
    assert first["analysis_case_id"] == case_id
    assert second["analysis_run_count"] == 2
    assert records[case_id]["run_count"] == 2
    assert len(stored["analysis_runs"]) == 2
    assert stored["analysis_runs"][0]["generated"]["analysis"] == "First draft"
    assert stored["analysis_runs"][1]["input"]["form_snapshot"][0]["value"] == "cough and fever"
