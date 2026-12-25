import os
import sqlite3
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "ai_dosbing.sqlite3"
DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="AI Dosbing", version="0.1.0")


def db():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database():
    with db() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS students (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                nim TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY,
                student_id TEXT NOT NULL,
                chapter TEXT NOT NULL,
                file_name TEXT NOT NULL,
                file_path TEXT NOT NULL,
                version INTEGER NOT NULL,
                status TEXT NOT NULL,
                uploaded_at TEXT NOT NULL,
                FOREIGN KEY(student_id) REFERENCES students(id)
            );
            CREATE TABLE IF NOT EXISTS review_results (
                id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL,
                summary TEXT NOT NULL,
                findings TEXT NOT NULL,
                approval_status TEXT NOT NULL,
                feedback_sent INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY(document_id) REFERENCES documents(id)
            );
            CREATE TABLE IF NOT EXISTS supervision_logs (
                id TEXT PRIMARY KEY,
                student_id TEXT NOT NULL,
                activity_type TEXT NOT NULL,
                status TEXT NOT NULL,
                activity_date TEXT NOT NULL,
                FOREIGN KEY(student_id) REFERENCES students(id)
            );
            """
        )


initialize_database()


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def extract_text(file_path: Path, file_name: str) -> str:
    suffix = file_path.suffix.lower()
    if suffix == ".docx":
        try:
            from docx import Document

            document = Document(file_path)
            return "\n".join(paragraph.text for paragraph in document.paragraphs)
        except Exception:
            return ""
    if suffix == ".pdf":
        try:
            import fitz

            document = fitz.open(file_path)
            return "\n".join(page.get_text() for page in document)
        except Exception:
            return ""
    return file_name


def mock_review(text: str, chapter: str):
    cleaned = text.strip()
    sample = cleaned[:900] if cleaned else "Dokumen tidak dapat diekstrak."
    words = len(cleaned.split())
    findings = [
        {
            "location": "Halaman/area belum tersedia",
            "category": "ekstraksi",
            "finding": "Pastikan dokumen dapat dibaca dan teks tersimpan dengan benar.",
            "recommendation": "Gunakan dokumen PDF/DOCX dengan teks yang dapat diseleksi.",
            "priority": "Wajib",
        },
        {
            "location": chapter,
            "category": "struktur",
            "finding": "Perlu verifikasi bahwa rumusan masalah, tujuan, metode, dan kesimpulan konsisten.",
            "recommendation": "Lakukan pemeriksaan konteks akademik dan tandai ketidakpastian untuk dosen.",
            "priority": "Perlu diperbaiki",
        },
    ]
    if words == 0:
        findings[0]["priority"] = "Wajib"
    summary = (
        f"Pemeriksaan awal {chapter} selesai pada mode MVP. "
        f"Jumlah perkiraan kata: {words}. Hasil berikut adalah demonstrasi dan "
        "harus diverifikasi dosen sebelum dikirim."
    )
    return summary, findings, sample


@app.get("/", response_class=HTMLResponse)
def dashboard():
    with db() as connection:
        students = connection.execute(
            "SELECT * FROM students ORDER BY created_at DESC"
        ).fetchall()
        reviews = connection.execute(
            """
            SELECT r.*, d.chapter, d.file_name, s.name AS student_name
            FROM review_results r
            JOIN documents d ON d.id = r.document_id
            JOIN students s ON s.id = d.student_id
            ORDER BY r.created_at DESC LIMIT 20
            """
        ).fetchall()

    student_rows = "".join(
        f"<tr><td>{row['name']}</td><td>{row['nim']}</td><td>{row['status']}</td></tr>"
        for row in students
    ) or "<tr><td colspan='3'>Belum ada mahasiswa</td></tr>"

    review_rows = "".join(
        f"<tr><td>{row['student_name']}</td><td>{row['chapter']}</td>"
        f"<td>{row['approval_status']}</td><td>{'Ya' if row['feedback_sent'] else 'Belum'}</td></tr>"
        for row in reviews
    ) or "<tr><td colspan='4'>Belum ada pemeriksaan</td></tr>"

    return f"""
    <!doctype html>
    <html lang="id">
    <head>
      <meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
      <title>AI Dosbing MVP</title>
      <style>
        body {{ font-family: Arial, sans-serif; margin: 0; background: #f4f7fb; color: #172033; }}
        header {{ background: #153b66; color: white; padding: 22px 32px; }}
        main {{ max-width: 1100px; margin: auto; padding: 24px; }}
        .grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
        .card {{ background: white; border-radius: 10px; padding: 18px; box-shadow: 0 2px 10px #dbe3ef; }}
        table {{ width: 100%; border-collapse: collapse; }} th, td {{ text-align: left; padding: 10px; border-bottom: 1px solid #e8edf4; }}
        input, button {{ padding: 10px; margin: 4px 2px; }} button {{ background: #153b66; color: white; border: 0; border-radius: 5px; cursor: pointer; }}
        @media (max-width: 700px) {{ .grid {{ grid-template-columns: 1fr; }} }}
      </style>
    </head>
    <body>
      <header><h1>AI Dosbing</h1><div>Asisten bimbingan skripsi berbasis WhatsApp (MVP demo)</div></header>
      <main>
        <div class="grid">
          <section class="card"><h2>Tambah mahasiswa</h2>
            <form onsubmit="addStudent(event)">
              <input id="name" placeholder="Nama" required>
              <input id="nim" placeholder="NIM" required>
              <input id="title" placeholder="Judul skripsi" required>
              <button>Daftar</button>
            </form>
          </section>
          <section class="card"><h2>Unggah dokumen</h2>
            <form onsubmit="uploadDocument(event)">
              <input id="student-id" placeholder="ID mahasiswa" required>
              <input id="chapter" placeholder="Bab I" required>
              <input id="file" type="file" accept=".pdf,.doc,.docx" required>
              <button>Periksa</button>
            </form>
          </section>
        </div>
        <section class="card" style="margin-top:16px"><h2>Mahasiswa</h2>
          <table><thead><tr><th>Nama</th><th>NIM</th><th>Status</th></tr></thead><tbody>{student_rows}</tbody></table>
        </section>
        <section class="card" style="margin-top:16px"><h2>Pemeriksaan terbaru</h2>
          <table><thead><tr><th>Mahasiswa</th><th>Bab</th><th>Persetujuan</th><th>Feedback dikirim</th></tr></thead><tbody>{review_rows}</tbody></table>
        </section>
      </main>
      <script>
        async function addStudent(event) {{
          event.preventDefault();
          const response = await fetch('/api/students', {{method:'POST', headers:{'{'}'Content-Type':'application/json'{'}'}, body:JSON.stringify({{'name':name.value,'nim':nim.value,'title':title.value}})}});
          if(response.ok) location.reload(); else alert(await response.text());
        }}
        async function uploadDocument(event) {{
          event.preventDefault();
          const form = new FormData();
          form.append('chapter', chapter.value);
          form.append('file', file.files[0]);
          const response = await fetch('/api/students/' + studentIdValue() + '/documents', {{method:'POST', body:form}});
          if(response.ok) location.reload(); else alert(await response.text());
        }}
        function studentIdValue() {{ return document.getElementById('student-id').value; }}
      </script>
    </body>
    </html>
    """


@app.post("/api/students")
def create_student(payload: dict):
    name = str(payload.get("name", "")).strip()
    nim = str(payload.get("nim", "")).strip()
    title = str(payload.get("title", "")).strip()
    if not name or not nim or not title:
        raise HTTPException(400, "name, nim, dan title wajib diisi")
    student_id = str(uuid.uuid4())
    try:
        with db() as connection:
            connection.execute(
                "INSERT INTO students VALUES (?, ?, ?, ?, ?, ?)",
                (student_id, name, nim, title, "Belum mengirimkan dokumen", now_iso()),
            )
    except sqlite3.IntegrityError:
        raise HTTPException(409, "NIM sudah terdaftar")
    return {"id": student_id, "name": name, "nim": nim, "title": title}


@app.get("/api/students")
def list_students():
    with db() as connection:
        rows = connection.execute("SELECT * FROM students ORDER BY created_at DESC").fetchall()
    return [dict(row) for row in rows]


@app.post("/api/students/{student_id}/documents")
async def upload_document(
    student_id: str,
    chapter: str = Form(...),
    file: UploadFile = File(...),
):
    with db() as connection:
        student = connection.execute("SELECT * FROM students WHERE id = ?", (student_id,)).fetchone()
    if not student:
        raise HTTPException(404, "Mahasiswa tidak ditemukan")

    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in {".pdf", ".docx", ".doc"}:
        raise HTTPException(400, "Format wajib PDF, DOCX, atau DOC")

    document_id = str(uuid.uuid4())
    stored_name = f"{document_id}{suffix}"
    stored_path = UPLOAD_DIR / stored_name
    content = await file.read()
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(413, "Ukuran dokumen maksimum 20 MB")
    stored_path.write_bytes(content)

    with db() as connection:
        latest = connection.execute(
            "SELECT COALESCE(MAX(version), 0) FROM documents WHERE student_id = ?",
            (student_id,),
        ).fetchone()[0]
        version = latest + 1
        connection.execute(
            "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                document_id,
                student_id,
                chapter,
                file.filename or stored_name,
                str(stored_path),
                version,
                "Sedang diperiksa AI",
                now_iso(),
            ),
        )
        connection.execute(
            "UPDATE students SET status = ? WHERE id = ?",
            ("Sedang diperiksa AI", student_id),
        )
        connection.execute(
            "INSERT INTO supervision_logs VALUES (?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), student_id, "document_uploaded", "Sedang diperiksa AI", date.today().isoformat()),
        )

    text = extract_text(stored_path, file.filename or "")
    summary, findings, _ = mock_review(text, chapter)
    review_id = str(uuid.uuid4())
    import json

    with db() as connection:
        connection.execute(
            "INSERT INTO review_results VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                review_id,
                document_id,
                summary,
                json.dumps(findings),
                "Menunggu persetujuan dosen",
                0,
                now_iso(),
            ),
        )
        connection.execute(
            "UPDATE documents SET status = ? WHERE id = ?",
            ("Menunggu persetujuan dosen", document_id),
        )
        connection.execute(
            "UPDATE students SET status = ? WHERE id = ?",
            ("Menunggu persetujuan dosen", student_id),
        )

    return {
        "review_id": review_id,
        "document_id": document_id,
        "summary": summary,
        "findings": findings,
    }


@app.post("/api/reviews/{review_id}/approve")
def approve_review(review_id: str):
    with db() as connection:
        review = connection.execute(
            "SELECT * FROM review_results WHERE id = ?", (review_id,)
        ).fetchone()
        if not review:
            raise HTTPException(404, "Hasil pemeriksaan tidak ditemukan")
        connection.execute(
            "UPDATE review_results SET approval_status = ? WHERE id = ?",
            ("Disetujui dosen", review_id),
        )
    return {"status": "Disetujui dosen"}


@app.post("/api/reviews/{review_id}/send")
def send_feedback(review_id: str):
    with db() as connection:
        review = connection.execute(
            "SELECT * FROM review_results WHERE id = ?", (review_id,)
        ).fetchone()
        if not review:
            raise HTTPException(404, "Hasil pemeriksaan tidak ditemukan")
        if review["approval_status"] != "Disetujui dosen":
            raise HTTPException(409, "Feedback membutuhkan persetujuan dosen")
        document = connection.execute(
            "SELECT * FROM documents WHERE id = ?", (review["document_id"],)
        ).fetchone()
        connection.execute(
            "UPDATE review_results SET feedback_sent = 1, approval_status = ? WHERE id = ?",
            ("Disetujui dosen - dikirim", review_id),
        )
        connection.execute(
            "UPDATE documents SET status = ? WHERE id = ?",
            ("Revisi dikirim ke mahasiswa", review["document_id"]),
        )
        connection.execute(
            "UPDATE students SET status = ? WHERE id = ?",
            ("Revisi dikirim ke mahasiswa", document["student_id"]),
        )
        connection.execute(
            "INSERT INTO supervision_logs VALUES (?, ?, ?, ?, ?)",
            (
                str(uuid.uuid4()),
                document["student_id"],
                "feedback_sent",
                "Revisi dikirim ke mahasiswa",
                date.today().isoformat(),
            ),
        )
    return {"status": "Terkirim (adapter WhatsApp demo)"}


@app.get("/api/reports/daily")
def daily_report():
    today = date.today().isoformat()
    with db() as connection:
        total = connection.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        waiting = connection.execute(
            "SELECT COUNT(*) FROM students WHERE status LIKE '%persetujuan%'"
        ).fetchone()[0]
        submitted = connection.execute(
            "SELECT COUNT(*) FROM supervision_logs WHERE activity_date = ?",
            (today,),
        ).fetchone()[0]
        activities = connection.execute(
            """
            SELECT s.name, d.chapter, d.version, s.status
            FROM students s
            LEFT JOIN documents d ON d.id = (
                SELECT id FROM documents WHERE student_id = s.id ORDER BY uploaded_at DESC LIMIT 1
            )
            ORDER BY s.created_at DESC
            """
        ).fetchall()

    lines = [
        "**LAPORAN HARIAN BIMBINGAN SKRIPSI**",
        f"Tanggal: {today}",
        "",
        "**Ringkasan aktivitas:**",
        f"- Total mahasiswa bimbingan: {total}.",
        f"- Aktivitas tercatat hari ini: {submitted}.",
        f"- Menunggu persetujuan dosen: {waiting}.",
    ]
    for index, row in enumerate(activities, start=1):
        chapter = row["chapter"] or "-"
        revision = row["version"] or "-"
        lines.append(f"{index}. {row['name']} - {chapter} - Revisi ke-{revision} - Status: {row['status']}")
    return {"report": "\n".join(lines)}


@app.get("/api/health")
def health():
    return {"status": "ok", "timestamp": now_iso()}
