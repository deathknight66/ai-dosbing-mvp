from fastapi.testclient import TestClient

from app import app


client = TestClient(app)


def test_health():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_student_and_feedback_flow():
    student = client.post(
        "/api/students",
        json={"name": "Tester Flow", "nim": "TEST-" + __import__("uuid").uuid4().hex[:8], "title": "Judul Uji"},
    )
    assert student.status_code == 200
    student_id = student.json()["id"]

    upload = client.post(
        f"/api/students/{student_id}/documents",
        data={"chapter": "Bab I"},
        files={"file": ("skripsi.docx", b"Dokumen uji"),},
    )
    assert upload.status_code == 200
    review_id = upload.json()["review_id"]

    approval = client.post(f"/api/reviews/{review_id}/approve")
    assert approval.status_code == 200

    send = client.post(f"/api/reviews/{review_id}/send")
    assert send.status_code == 200
