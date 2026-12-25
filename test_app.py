from io import BytesIO
import uuid

from docx import Document
from fastapi.testclient import TestClient

from app import app


client = TestClient(app)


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
