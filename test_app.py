import asyncio
from io import BytesIO
import hashlib
import hmac
import json
import uuid

from docx import Document
from fastapi.testclient import TestClient
import pytest

import app as app_module
from app import app


client = TestClient(app)


@pytest.fixture(autouse=True)
def isolate_database(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "DB_PATH", tmp_path / "test.sqlite3")
    monkeypatch.setattr(app_module, "UPLOAD_DIR", tmp_path / "uploads")
    app_module.UPLOAD_DIR.mkdir()
    app_module.initialize_database()


def make_docx(text):
    document = Document()
    document.add_paragraph(text)
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def create_student():
    response = client.post(
        "/api/students",
        json={
            "name": "Tester Flow",
            "nim": "TEST-" + uuid.uuid4().hex[:8],
            "title": "Judul Uji",
        },
    )
    assert response.status_code == 200
    return response.json()


def upload(student_id, text):
    response = client.post(
        f"/api/students/{student_id}/documents",
        data={"chapter": "Bab I"},
        files={"file": ("skripsi.docx", make_docx(text))},
    )
    assert response.status_code == 200
    return response.json()


def test_health():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_settings_report_whatsapp_configuration_without_exposing_number(monkeypatch):
    number = "081234567890"
    monkeypatch.setenv("SUPERVISOR_WHATSAPP_NUMBER", number)
    response = client.get("/api/settings")
    assert response.status_code == 200
    assert response.json()["supervisor_whatsapp_configured"] is True
    assert number not in response.text
    assert "6281234567890" not in response.text


def test_whatsapp_webhook_verification_and_signed_command(monkeypatch):
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "test-verify-token")
    verified = client.get(
        "/webhooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "test-verify-token",
            "hub.challenge": "challenge-value",
        },
    )
    assert verified.status_code == 200
    assert verified.text == "challenge-value"

    denied = client.get(
        "/webhooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong-token",
            "hub.challenge": "challenge-value",
        },
    )
    assert denied.status_code == 403

    app_secret = "test-meta-app-secret"
    monkeypatch.setenv("WHATSAPP_APP_SECRET", app_secret)
    monkeypatch.setenv("SUPERVISOR_WHATSAPP_NUMBER", "081234567890")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "test-phone-number-id")
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "test-access-token")
    monkeypatch.setenv("WHATSAPP_API_VERSION", "v25.0")
    sent = []

    async def fake_send(to, body, reply_to=None):
        sent.append((to, body, reply_to))
        return "outgoing-test-id"

    monkeypatch.setattr("app.send_whatsapp_text", fake_send)
    message_id = "wamid.test-command-" + uuid.uuid4().hex
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{
            "changes": [{
                "field": "messages",
                "value": {
                    "metadata": {"phone_number_id": "test-phone-number-id"},
                    "messages": [{
                        "from": "6281234567890",
                        "id": message_id,
                        "type": "text",
                        "text": {"body": "bantuan"},
                    }],
                },
            }],
        }],
    }
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(
        app_secret.encode(), body, hashlib.sha256
    ).hexdigest()

    response = client.post(
        "/webhooks/whatsapp",
        content=body,
        headers={"X-Hub-Signature-256": signature},
    )
    assert response.status_code == 200
    assert response.json()["replied"] == 1
    assert sent[0][0] == "6281234567890"
    assert "status mahasiswa" in sent[0][1]
    assert sent[0][2] == message_id

    duplicate = client.post(
        "/webhooks/whatsapp",
        content=body,
        headers={"X-Hub-Signature-256": signature},
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicates"] == 1
    assert len(sent) == 1

    unauthorized_payload = {
        **payload,
        "entry": [{
            "changes": [{
                "field": "messages",
                "value": {
                    "metadata": {"phone_number_id": "test-phone-number-id"},
                    "messages": [{
                        "from": "6281111111111",
                        "id": "wamid.unauthorized-sender",
                        "type": "text",
                        "text": {"body": "laporan hari ini"},
                    }],
                },
            }],
        }],
    }
    unauthorized_body = json.dumps(unauthorized_payload).encode()
    unauthorized_signature = "sha256=" + hmac.new(
        app_secret.encode(), unauthorized_body, hashlib.sha256
    ).hexdigest()
    unauthorized = client.post(
        "/webhooks/whatsapp",
        content=unauthorized_body,
        headers={"X-Hub-Signature-256": unauthorized_signature},
    )
    assert unauthorized.status_code == 200
    assert unauthorized.json()["ignored"] == 1
    assert len(sent) == 1

    invalid_signature = client.post(
        "/webhooks/whatsapp",
        content=body,
        headers={"X-Hub-Signature-256": "sha256=invalid"},
    )
    assert invalid_signature.status_code == 401


def test_whatsapp_sender_uses_configured_cloud_api(monkeypatch):
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "private-test-token")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "1234567890")
    monkeypatch.setenv("WHATSAPP_API_VERSION", "v25.0")
    captured = {}

    class FakeResponse:
        is_success = True

        @staticmethod
        def json():
            return {"messages": [{"id": "wamid.outgoing-test"}]}

    class FakeAsyncClient:
        def __init__(self, timeout):
            captured["timeout"] = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, headers, json):
            captured.update({"url": url, "headers": headers, "payload": json})
            return FakeResponse()

    monkeypatch.setattr(app_module.httpx, "AsyncClient", FakeAsyncClient)
    message_id = asyncio.run(
        app_module.send_whatsapp_text(
            "6281234567890",
            "Balasan uji",
            reply_to="wamid.incoming-test",
        )
    )
    assert message_id == "wamid.outgoing-test"
    assert captured["url"].endswith("/v25.0/1234567890/messages")
    assert captured["headers"]["Authorization"] == "Bearer private-test-token"
    assert captured["payload"]["context"]["message_id"] == "wamid.incoming-test"
    assert captured["payload"]["text"]["body"] == "Balasan uji"


def test_production_requires_configured_http_basic_auth(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("AI_DOSBING_USERNAME", raising=False)
    monkeypatch.delenv("AI_DOSBING_PASSWORD", raising=False)

    assert client.get("/api/health").status_code == 200
    assert client.get("/api/students").status_code == 503

    monkeypatch.setenv("AI_DOSBING_USERNAME", "supervisor")
    monkeypatch.setenv("AI_DOSBING_PASSWORD", "test-secret")
    assert client.get("/api/students").status_code == 401
    assert client.get("/", auth=("supervisor", "wrong-secret")).status_code == 401
    assert client.get("/api/students", auth=("supervisor", "test-secret")).status_code == 200


def test_upload_approval_draft_and_send_flow():
    student = create_student()
    review = upload(student["id"], "Teks skripsi versi satu.")

    draft = client.get(f"/api/reviews/{review['review_id']}/draft")
    assert draft.status_code == 200
    assert draft.json()["approval_required"] is True

    blocked_send = client.post(f"/api/reviews/{review['review_id']}/send")
    assert blocked_send.status_code == 409

    approval = client.post(f"/api/reviews/{review['review_id']}/approve")
    assert approval.status_code == 200

    send = client.post(f"/api/reviews/{review['review_id']}/send")
    assert send.status_code == 200
    assert send.json()["delivered"] is False

    history = client.get(f"/api/students/{student['id']}/history")
    assert history.status_code == 200
    assert history.json()["documents"][0]["feedback_sent"] == 1


def test_revision_history_comparison_and_reports():
    student = create_student()
    upload(student["id"], "Teks versi pertama.")
    upload(student["id"], "Teks versi kedua sudah diperbaiki.")

    comparison = client.get(
        f"/api/students/{student['id']}/compare", params={"chapter": "Bab I"}
    )
    assert comparison.status_code == 200
    assert comparison.json()["older_version"] == 1
    assert comparison.json()["newer_version"] == 2
    assert any("diperbaiki" in line for line in comparison.json()["diff"])

    assert client.get("/api/reports/daily").status_code == 200
    assert client.get("/api/reports/weekly").status_code == 200


def test_invalid_documents_and_status_are_rejected():
    student = create_student()
    invalid_docx = client.post(
        f"/api/students/{student['id']}/documents",
        data={"chapter": "Bab I"},
        files={"file": ("bad.docx", b"not a valid docx")},
    )
    assert invalid_docx.status_code == 422

    invalid_status = client.patch(
        f"/api/students/{student['id']}/status",
        json={"status": "Selesai tanpa jejak"},
    )
    assert invalid_status.status_code == 400


def test_report_export_and_review_edit():
    student = create_student()
    review = upload(student["id"], "Teks untuk laporan.")
    review_id = review["review_id"]

    edited = client.patch(
        f"/api/reviews/{review_id}",
        json={"findings": [{"location": "Bab I", "finding": "Catatan dosen"}]},
    )
    assert edited.status_code == 200
    assert client.get(f"/api/reviews/{review_id}/report?format=docx").status_code == 200
    assert client.get(f"/api/reviews/{review_id}/report?format=pdf").status_code == 200


def test_dashboard_escapes_student_input_and_exposes_review_actions():
    response = client.post(
        "/api/students",
        json={
            "name": "<script>alert(1)</script>",
            "nim": "TEST-" + uuid.uuid4().hex[:8],
            "title": "Judul Uji",
        },
    )
    assert response.status_code == 200
    page = client.get("/")
    assert page.status_code == 200
    assert "<script>alert(1)</script>" not in page.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page.text
    assert 'id="student-id"' in page.text
