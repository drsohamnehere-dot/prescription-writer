import hashlib
import hmac

from whatsapp_integration import _digits, _format_doctor_draft, _verify_signature


def test_digits_normalizes_international_number():
    assert _digits("+91 98765-43210") == "919876543210"


def test_webhook_signature_requires_meta_secret(monkeypatch):
    monkeypatch.setenv("RXDESK_WHATSAPP_APP_SECRET", "test-secret")
    body = b'{"object":"whatsapp_business_account"}'
    digest = hmac.new(b"test-secret", body, hashlib.sha256).hexdigest()
    assert _verify_signature(body, "sha256=" + digest)
    assert not _verify_signature(body, "sha256=incorrect")


def test_doctor_message_is_clearly_marked_as_unsigned_draft():
    text = _format_doctor_draft(
        "00000000-0000-4000-8000-000000000000",
        "919876543210",
        {"analysis": "Clinical review text", "triage": {"urgent": False, "red_flags": []}},
    )
    assert "NOT A PRESCRIPTION" in text
    assert "NOT SIGNED" in text
    assert "Clinical review text" in text


def test_doctor_template_contains_reference_priority_and_secure_link(monkeypatch):
    from whatsapp_integration import _send_doctor_template
    import whatsapp_integration

    captured = {}

    class FakeResponse:
        ok = True

    def fake_post(url, headers, json, timeout):
        captured["url"] = url
        captured["payload"] = json
        return FakeResponse()

    monkeypatch.setenv("RXDESK_WHATSAPP_ACCESS_TOKEN", "test-token")
    monkeypatch.setenv("RXDESK_WHATSAPP_PHONE_NUMBER_ID", "123456789")
    monkeypatch.setenv("RXDESK_WHATSAPP_DOCTOR_TEMPLATE_NAME", "rxdesk_new_draft")
    monkeypatch.setenv("RXDESK_WHATSAPP_DOCTOR_TEMPLATE_LANGUAGE", "en")
    monkeypatch.setattr(whatsapp_integration.requests, "post", fake_post)

    _send_doctor_template("+91 98765 43210", "record-123", "URGENT")

    body = captured["payload"]["template"]["components"][0]["parameters"]
    assert [x["text"] for x in body] == [
        "record-123",
        "URGENT",
        "https://prescription-writer.onrender.com/admin/prescriptions/record-123",
    ]
