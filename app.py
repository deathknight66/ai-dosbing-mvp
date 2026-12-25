import base64
import binascii
import difflib
import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import sqlite3
import textwrap
import uuid
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")
DATA_DIR = Path(os.environ.get("AI_DOSBING_DATA_DIR", BASE_DIR / "data"))
UPLOAD_DIR = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "ai_dosbing.sqlite3"
DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="AI Dosbing", version="0.1.0")
logger = logging.getLogger(__name__)


@app.middleware("http")
async def protect_supervision_data(request, call_next):
    if request.url.path in {"/api/health", "/webhooks/whatsapp"}:
        return await call_next(request)

    username = os.environ.get("AI_DOSBING_USERNAME")
    password = os.environ.get("AI_DOSBING_PASSWORD")
    production = os.environ.get("APP_ENV", "development").lower() == "production"
    auth_required = production or username is not None or password is not None

    if not auth_required:
        return await call_next(request)
    if not username or not password:
        return JSONResponse(
            {"detail": "Authentication belum dikonfigurasi"},
            status_code=503,
        )

    authorization = request.headers.get("authorization", "")
    scheme, _, encoded_credentials = authorization.partition(" ")
    if scheme.lower() != "basic" or not encoded_credentials:
        return JSONResponse(
            {"detail": "Autentikasi diperlukan"},
            status_code=401,
            headers={"WWW-Authenticate": "Basic"},
        )

    try:
        credentials = base64.b64decode(encoded_credentials, validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        credentials = ""
    if not secrets.compare_digest(credentials, f"{username}:{password}"):
        return JSONResponse(
            {"detail": "Kredensial tidak valid"},
            status_code=401,
            headers={"WWW-Authenticate": "Basic"},
        )
    return await call_next(request)


def db():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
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
            CREATE TABLE IF NOT EXISTS whatsapp_inbound (
                message_id TEXT PRIMARY KEY,
                processing_status TEXT NOT NULL,
                received_at TEXT NOT NULL
            );
            """
        )


initialize_database()


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def supervisor_whatsapp_number():
    return normalize_whatsapp_number(os.environ.get("SUPERVISOR_WHATSAPP_NUMBER", ""))


def normalize_whatsapp_number(number):
    number = number.strip()
    digits = "".join(character for character in number if character in "0123456789")
    if not digits:
        return None
    if digits.startswith("0"):
        digits = "62" + digits[1:]
    if not digits.startswith("62") or not 10 <= len(digits) <= 15:
        raise ValueError("SUPERVISOR_WHATSAPP_NUMBER harus menggunakan nomor Indonesia yang valid")
    return digits


def decode_review(row):
    result = dict(row)
    result["findings"] = json.loads(result["findings"])
    return result


def date_window(days):
    end = date.today()
    start = date.fromordinal(end.toordinal() - days + 1)
    return start.isoformat(), end.isoformat()


def extract_text(file_path: Path) -> str:
    suffix = file_path.suffix.lower()
    if suffix == ".docx":
        from docx import Document

        document = Document(file_path)
        return "\n".join(paragraph.text for paragraph in document.paragraphs)
    if suffix == ".pdf":
        import fitz

        with fitz.open(file_path) as document:
            return "\n".join(page.get_text() for page in document)
    raise ValueError(f"Format {suffix or '(tanpa ekstensi)'} belum didukung untuk ekstraksi teks")


def mock_review(text: str, chapter: str):
    cleaned = text.strip()
    words = len(cleaned.split())
    findings = [{
        "location": chapter,
        "category": "review_manual",
        "finding": "Pemeriksaan AI belum terhubung; isi dokumen berhasil diekstrak.",
        "recommendation": "Tinjau ejaan, bahasa, format, sitasi, metodologi, dan konsistensi akademik secara manual.",
        "priority": "Perlu diperbaiki",
        "certainty": "Belum dinilai",
    }]
    summary = (
        f"Teks {chapter} berhasil diekstrak ({words} kata). "
        "Analisis AI belum dikonfigurasi; catatan ini adalah pengingat pemeriksaan manual, "
        "bukan temuan kesalahan otomatis."
    )
    return summary, findings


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

    pending_reviews = sum(
        row["approval_status"] == "Menunggu persetujuan dosen" for row in reviews
    )
    submitted_students = sum(
        row["status"] != "Belum mengirimkan dokumen" for row in students
    )
    student_rows = []
    for row in students:
        student_rows.append(
            f"<tr><td><strong>{html.escape(row['name'])}</strong>"
            f"<span class='subcell'>{html.escape(row['title'])}</span></td>"
            f"<td>{html.escape(row['nim'])}</td>"
            f"<td><span class='status'>{html.escape(row['status'])}</span></td></tr>"
        )
    student_rows = "".join(student_rows) or (
        "<tr><td class='empty' colspan='3'>"
        "<strong>Belum ada mahasiswa</strong>"
        "<span>Tambahkan mahasiswa bimbingan untuk mulai mencatat progres.</span>"
        "</td></tr>"
    )
    student_options = "".join(
        f"<option value='{html.escape(row['id'], quote=True)}'>"
        f"{html.escape(row['name'])} ({html.escape(row['nim'])})</option>"
        for row in students
    )

    review_row_html = []
    for row in reviews:
        actions = (
            f"<button class='button button-small' onclick=\"approveReview(event, '{row['id']}')\">"
            "Setujui</button>"
            if row["approval_status"] == "Menunggu persetujuan dosen"
            else ""
        )
        if row["approval_status"] == "Disetujui dosen":
            actions += (
                f"<button class='button button-small button-light' "
                f"onclick=\"sendFeedback(event, '{row['id']}')\">Catat demo feedback</button>"
            )
        review_row_html.append(
            f"<tr><td><strong>{html.escape(row['student_name'])}</strong>"
            f"<span class='subcell'>{html.escape(row['file_name'])}</span></td>"
            f"<td>{html.escape(row['chapter'])}</td>"
            f"<td><span class='status'>{html.escape(row['approval_status'])}</span></td>"
            f"<td><div class='actions'>"
            f"<a href='/api/reviews/{row['id']}/draft'>Draf feedback</a>"
            f"<a href='/api/reviews/{row['id']}/report?format=docx'>DOCX</a>"
            f"<a href='/api/reviews/{row['id']}/report?format=pdf'>PDF</a>"
            f"{actions}</div></td></tr>"
        )
    review_rows = "".join(review_row_html) or (
        "<tr><td class='empty' colspan='4'>"
        "<strong>Belum ada pemeriksaan</strong>"
        "<span>Hasil pemeriksaan dokumen akan tampil di sini.</span>"
        "</td></tr>"
    )

    return f"""
    <!DOCTYPE html>
    <html lang="id">
    <head>
      <meta charset="utf-8">
      <meta name="viewport" content="width=device-width, initial-scale=1">
      <meta name="theme-color" content="#123a35">
      <title>AI Dosbing — Ruang Dosen</title>
      <style>
        :root {{
          color-scheme: light;
          --ink: #192e2a;
          --muted: #687b75;
          --line: #e5ece8;
          --paper: #ffffff;
          --canvas: #f4f7f4;
          --green: #176b54;
          --green-dark: #123a35;
          --mint: #eaf4ef;
          --amber: #a15c12;
          --shadow: 0 12px 34px rgba(24, 54, 44, .06);
        }}
        * {{ box-sizing: border-box; }}
        body {{
          margin: 0; background: var(--canvas); color: var(--ink);
          font: 15px/1.55 Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
        }}
        header {{
          color: white; background: var(--green-dark);
          border-bottom: 1px solid rgba(255,255,255,.1);
        }}
        .topbar {{
          max-width: 1180px; min-height: 72px; margin: auto; padding: 14px 28px;
          display: flex; align-items: center; justify-content: space-between; gap: 20px;
        }}
        .brand {{ display: flex; align-items: center; gap: 12px; }}
        .brand-mark {{
          width: 40px; height: 40px; display: grid; place-items: center;
          border-radius: 13px; background: rgba(255,255,255,.13);
          color: #d4f1e3; font-size: 21px; font-weight: 750;
        }}
        .brand-name {{ font-size: 18px; font-weight: 750; letter-spacing: -.3px; }}
        .brand-caption {{ color: #b8d0c8; font-size: 12px; }}
        .topbar-note {{ color: #d3e2dc; font-size: 13px; }}
        main {{ max-width: 1180px; margin: auto; padding: 34px 28px 56px; }}
        .page-heading {{
          display: flex; justify-content: space-between; align-items: end;
          gap: 20px; margin-bottom: 24px;
        }}
        .eyebrow {{
          color: var(--green); font-size: 11px; font-weight: 800;
          letter-spacing: 1.4px; text-transform: uppercase;
        }}
        h1 {{ margin: 4px 0; font-size: clamp(27px, 4vw, 36px); letter-spacing: -1.2px; line-height: 1.15; }}
        .lead {{ margin: 8px 0 0; color: var(--muted); }}
        .demo-badge {{
          flex: 0 0 auto; border: 1px solid #ead7ae; border-radius: 999px;
          background: #fff8e8; color: #865510; padding: 7px 12px;
          font-size: 12px; font-weight: 700;
        }}
        .notice {{
          display: flex; gap: 12px; align-items: flex-start;
          padding: 14px 16px; margin-bottom: 20px; border: 1px solid #eadbb8;
          border-radius: 12px; background: #fffaf0; color: #73551e;
        }}
        .notice strong {{ color: #5d4213; }}
        .notice-icon {{ font-weight: 800; }}
        .stats {{
          display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px;
          margin-bottom: 20px;
        }}
        .stat, .card {{
          border: 1px solid var(--line); border-radius: 16px;
          background: var(--paper); box-shadow: var(--shadow);
        }}
        .stat {{ padding: 17px 19px; }}
        .stat-label {{ color: var(--muted); font-size: 13px; }}
        .stat-value {{ margin-top: 3px; font-size: 27px; line-height: 1.3; font-weight: 760; letter-spacing: -.7px; }}
        .workspace {{ display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 16px; }}
        .card {{ padding: 22px; min-width: 0; }}
        .section-heading {{ margin-bottom: 18px; }}
        .section-heading h2 {{ margin: 0; font-size: 18px; letter-spacing: -.25px; }}
        .section-heading p {{ margin: 4px 0 0; color: var(--muted); font-size: 13px; }}
        .field-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }}
        .field {{ display: flex; flex-direction: column; gap: 6px; min-width: 0; }}
        .field-wide {{ grid-column: 1 / -1; }}
        label {{ font-size: 12px; font-weight: 700; color: #3c514b; }}
        input, select {{
          width: 100%; min-height: 43px; padding: 10px 12px;
          border: 1px solid #dbe4df; border-radius: 9px; background: #fff;
          color: var(--ink); font: inherit; font-size: 14px;
        }}
        input[type=file] {{ padding: 7px; color: var(--muted); }}
        input:focus, select:focus {{
          outline: 3px solid rgba(23,107,84,.13); border-color: var(--green);
        }}
        .field-help {{ color: var(--muted); font-size: 11px; }}
        .button {{
          display: inline-flex; min-height: 40px; align-items: center; justify-content: center;
          gap: 8px; border: 0; border-radius: 9px; padding: 9px 15px;
          background: var(--green); color: white; font: inherit; font-size: 13px;
          font-weight: 720; cursor: pointer; transition: background .15s, transform .15s;
        }}
        .button:hover {{ background: #105940; transform: translateY(-1px); }}
        .button:focus-visible, a:focus-visible {{ outline: 3px solid #a4d9bd; outline-offset: 2px; }}
        .button:disabled {{ cursor: wait; opacity: .65; transform: none; }}
        .button-light {{ background: var(--mint); color: var(--green-dark); }}
        .button-light:hover {{ background: #d9ebe1; }}
        .button-small {{ min-height: 31px; padding: 5px 10px; font-size: 11px; }}
        .form-footer {{ display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 15px; }}
        .feedback {{ min-height: 18px; color: var(--muted); font-size: 12px; }}
        .feedback.error {{ color: #b42318; }}
        .feedback.success {{ color: var(--green); }}
        .data-card {{ margin-top: 16px; overflow: hidden; }}
        .data-card-header {{
          display: flex; align-items: center; justify-content: space-between; gap: 16px;
          padding: 19px 22px 13px;
        }}
        .data-card-header h2 {{ margin: 0; font-size: 18px; }}
        .data-card-header span {{ color: var(--muted); font-size: 12px; }}
        .table-wrap {{ overflow-x: auto; }}
        table {{ width: 100%; border-collapse: collapse; text-align: left; }}
        th {{ padding: 10px 16px; background: #f8faf8; color: #74847e; font-size: 10px; font-weight: 750; letter-spacing: .8px; text-transform: uppercase; }}
        td {{ padding: 13px 16px; border-top: 1px solid #edf1ee; vertical-align: middle; font-size: 13px; }}
        .subcell {{ display: block; max-width: 360px; overflow: hidden; color: var(--muted); font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }}
        .status {{ display: inline-block; border-radius: 999px; padding: 4px 9px; background: var(--mint); color: #285d49; font-size: 11px; font-weight: 680; }}
        .actions {{ display: flex; align-items: center; flex-wrap: wrap; gap: 7px; min-width: 190px; }}
        .actions a {{ color: var(--green); font-size: 11px; font-weight: 680; text-decoration: none; }}
        .actions a:hover {{ text-decoration: underline; }}
        .empty {{ padding: 26px 16px; color: var(--muted); text-align: center; }}
        .empty strong, .empty span {{ display: block; }}
        .empty strong {{ color: var(--ink); }}
        footer {{ padding: 18px; color: #7a8983; text-align: center; font-size: 11px; }}
        @media (max-width: 760px) {{
          .topbar {{ padding: 12px 18px; }} .topbar-note {{ display: none; }}
          main {{ padding: 26px 16px 42px; }}
          .page-heading {{ align-items: flex-start; flex-direction: column; }}
          .stats {{ gap: 9px; }} .stat {{ padding: 13px; }} .stat-value {{ font-size: 23px; }}
          .workspace {{ grid-template-columns: 1fr; }}
          .card {{ padding: 18px; }}
        }}
        @media (max-width: 450px) {{
          .stats {{ grid-template-columns: 1fr; }}
          .field-grid {{ grid-template-columns: 1fr; }}
          .field-wide {{ grid-column: auto; }}
          .data-card-header {{ align-items: flex-start; flex-direction: column; gap: 2px; }}
          th, td {{ padding: 10px 12px; }}
        }}
      </style>
    </head>
    <body>
      <header>
        <div class="topbar">
          <div class="brand">
            <div class="brand-mark" aria-hidden="true">A</div>
            <div><div class="brand-name">AI Dosbing</div><div class="brand-caption">Ruang kerja dosen pembimbing</div></div>
          </div>
          <div class="topbar-note">Bimbingan skripsi, lebih teratur.</div>
        </div>
      </header>
      <main>
        <section class="page-heading">
          <div>
            <div class="eyebrow">Dashboard pembimbing</div>
            <h1>Selamat datang, Dosen</h1>
            <p class="lead">Pantau mahasiswa dan kelola catatan bimbingan dari satu tempat.</p>
          </div>
          <span class="demo-badge">MODE PROTOTIPE</span>
        </section>
        <div class="notice" role="note">
          <span class="notice-icon" aria-hidden="true">!</span>
          <div><strong>Analisis AI dan pengiriman WhatsApp belum aktif.</strong>
          Hasil pemeriksaan adalah placeholder untuk demo. Jangan unggah dokumen sensitif.</div>
        </div>
        <section class="stats" aria-label="Ringkasan bimbingan">
          <div class="stat"><div class="stat-label">Mahasiswa bimbingan</div><div class="stat-value">{len(students)}</div></div>
          <div class="stat"><div class="stat-label">Sudah mengirim dokumen</div><div class="stat-value">{submitted_students}</div></div>
          <div class="stat"><div class="stat-label">Menunggu persetujuan</div><div class="stat-value">{pending_reviews}</div></div>
        </section>
        <div class="workspace">
          <section class="card">
            <div class="section-heading"><h2>Tambah mahasiswa</h2><p>Catat mahasiswa bimbingan baru.</p></div>
            <form onsubmit="addStudent(event)">
              <div class="field-grid">
                <div class="field"><label for="name">Nama mahasiswa</label><input id="name" name="name" placeholder="Contoh: Andi Pratama" required maxlength="120"></div>
                <div class="field"><label for="nim">NIM</label><input id="nim" name="nim" placeholder="Nomor induk mahasiswa" required maxlength="40"></div>
                <div class="field field-wide"><label for="title">Judul skripsi</label><input id="title" name="title" placeholder="Masukkan judul penelitian" required maxlength="500"></div>
              </div>
              <div class="form-footer"><span class="feedback" id="student-feedback" aria-live="polite"></span><button class="button" id="student-submit">Tambah mahasiswa</button></div>
            </form>
          </section>
          <section class="card">
            <div class="section-heading"><h2>Unggah dokumen</h2><p>Pemeriksaan demo per bab, maksimal 20 MB.</p></div>
            <form onsubmit="uploadDocument(event)">
              <div class="field-grid">
                <div class="field"><label for="student-id">Mahasiswa</label><select id="student-id" required><option value="">Pilih mahasiswa</option>{student_options}</select></div>
                <div class="field"><label for="chapter">Bab yang diperiksa</label><input id="chapter" name="chapter" placeholder="Contoh: Bab I" required maxlength="80"></div>
                <div class="field field-wide"><label for="file">Dokumen skripsi</label><input id="file" name="file" type="file" accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document" required><span class="field-help">Format yang didukung: PDF dan DOCX. PDF hasil scan belum didukung.</span></div>
              </div>
              <div class="form-footer"><span class="feedback" id="upload-feedback" aria-live="polite"></span><button class="button" id="upload-submit">Unggah &amp; periksa</button></div>
            </form>
          </section>
        </div>
        <section class="card data-card">
          <div class="data-card-header"><h2>Mahasiswa bimbingan</h2><span>{len(students)} mahasiswa terdaftar</span></div>
          <div class="table-wrap"><table><thead><tr><th>Mahasiswa</th><th>NIM</th><th>Status progres</th></tr></thead><tbody>{student_rows}</tbody></table></div>
        </section>
        <section class="card data-card">
          <div class="data-card-header"><h2>Pemeriksaan terbaru</h2><span>{len(reviews)} hasil terakhir</span></div>
          <div class="table-wrap"><table><thead><tr><th>Mahasiswa &amp; dokumen</th><th>Bab</th><th>Persetujuan</th><th>Aksi</th></tr></thead><tbody>{review_rows}</tbody></table></div>
        </section>
      </main>
      <footer>AI Dosbing · Prototipe awal untuk uji alur bimbingan</footer>
      <script>
        async function submitForm(url, options, button, feedback) {{
          button.disabled = true;
          feedback.className = 'feedback';
          feedback.textContent = 'Sedang diproses…';
          try {{
            const response = await fetch(url, options);
            const result = await response.json().catch(() => ({{}}));
            if (!response.ok) {{
              const detail = result.detail || 'Permintaan gagal. Periksa isian dan coba lagi.';
              throw new Error(detail);
            }}
            return result;
          }} catch (error) {{
            feedback.className = 'feedback error';
            feedback.textContent = error.message || 'Tidak dapat terhubung ke server.';
            button.disabled = false;
            return null;
          }}
        }}
        async function addStudent(event) {{
          event.preventDefault();
          const button = document.getElementById('student-submit');
          const feedback = document.getElementById('student-feedback');
          const result = await submitForm('/api/students', {{
            method:'POST',
            headers:{{'Content-Type':'application/json'}},
            body:JSON.stringify({{
              name:document.getElementById('name').value,
              nim:document.getElementById('nim').value,
              title:document.getElementById('title').value
            }})
          }}, button, feedback);
          if(result) {{
            feedback.className = 'feedback success';
            feedback.textContent = 'Mahasiswa berhasil ditambahkan.';
            setTimeout(() => location.reload(), 350);
          }}
        }}
        async function uploadDocument(event) {{
          event.preventDefault();
          const button = document.getElementById('upload-submit');
          const feedback = document.getElementById('upload-feedback');
          const selectedFile = document.getElementById('file').files[0];
          if (!selectedFile) {{
            feedback.className = 'feedback error';
            feedback.textContent = 'Pilih dokumen PDF atau DOCX.';
            return;
          }}
          if (selectedFile.size > 20 * 1024 * 1024) {{
            feedback.className = 'feedback error';
            feedback.textContent = 'Ukuran dokumen melebihi batas 20 MB.';
            return;
          }}
          if (!/\\.(pdf|docx)$/i.test(selectedFile.name)) {{
            feedback.className = 'feedback error';
            feedback.textContent = 'Format tidak didukung. Pilih file PDF atau DOCX.';
            return;
          }}
          const form = new FormData();
          form.append('chapter', document.getElementById('chapter').value);
          form.append('file', selectedFile);
          const studentId = document.getElementById('student-id').value;
          const result = await submitForm('/api/students/' + encodeURIComponent(studentId) + '/documents', {{
            method:'POST', body:form
          }}, button, feedback);
          if(result) {{
            feedback.className = 'feedback success';
            feedback.textContent = 'Dokumen diproses; memuat hasil pemeriksaan demo…';
            setTimeout(() => location.reload(), 500);
          }}
        }}
        async function approveReview(event, id) {{
          if(!confirm('Setujui catatan revisi ini?')) return;
          const button = event.currentTarget;
          button.disabled = true;
          try {{
            const response = await fetch('/api/reviews/' + encodeURIComponent(id) + '/approve', {{method:'POST'}});
            const result = await response.json().catch(() => ({{}}));
            if(!response.ok) throw new Error(result.detail || 'Persetujuan gagal.');
            location.reload();
          }} catch(error) {{
            button.disabled = false;
            alert(error.message || 'Tidak dapat menghubungi server.');
          }}
        }}
        async function sendFeedback(event, id) {{
          if(!confirm('Catat pengiriman demo? Pesan WhatsApp sungguhan tidak dikirim.')) return;
          const button = event.currentTarget;
          button.disabled = true;
          try {{
            const response = await fetch('/api/reviews/' + encodeURIComponent(id) + '/send', {{method:'POST'}});
            const result = await response.json().catch(() => ({{}}));
            if(!response.ok) throw new Error(result.detail || 'Tidak dapat mencatat feedback.');
            alert(result.status || 'Selesai.');
            location.reload();
          }} catch(error) {{
            button.disabled = false;
            alert(error.message || 'Tidak dapat menghubungi server.');
          }}
        }}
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
    if suffix not in {".pdf", ".docx"}:
        raise HTTPException(400, "Format yang dapat diproses saat ini hanya PDF dan DOCX")

    document_id = str(uuid.uuid4())
    stored_name = f"{document_id}{suffix}"
    stored_path = UPLOAD_DIR / stored_name
    content = await file.read()
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(413, "Ukuran dokumen maksimum 20 MB")
    stored_path.write_bytes(content)

    try:
        text = extract_text(stored_path)
    except (ValueError, RuntimeError, OSError, zipfile.BadZipFile, KeyError) as error:
        stored_path.unlink(missing_ok=True)
        raise HTTPException(422, f"Dokumen tidak dapat dibaca: {error}") from error
    if not text.strip():
        stored_path.unlink(missing_ok=True)
        raise HTTPException(422, "Dokumen tidak berisi teks yang dapat diekstrak")

    with db() as connection:
        latest = connection.execute(
            "SELECT COALESCE(MAX(version), 0) FROM documents WHERE student_id = ? AND chapter = ?",
            (student_id, chapter),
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

    summary, findings = mock_review(text, chapter)
    review_id = str(uuid.uuid4())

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
        if review["feedback_sent"]:
            raise HTTPException(409, "Feedback yang sudah dikirim tidak dapat diubah")
        connection.execute(
            "UPDATE review_results SET approval_status = ? WHERE id = ?",
            ("Disetujui dosen", review_id),
        )
        document = connection.execute(
            "SELECT student_id FROM documents WHERE id = ?", (review["document_id"],)
        ).fetchone()
        connection.execute(
            "UPDATE students SET status = ? WHERE id = ?",
            ("Revisi siap dikirim", document["student_id"]),
        )
        connection.execute(
            "INSERT INTO supervision_logs VALUES (?, ?, ?, ?, ?)",
            (
                str(uuid.uuid4()),
                document["student_id"],
                "review_approved",
                "Disetujui dosen",
                date.today().isoformat(),
            ),
        )
    return {"status": "Disetujui dosen"}


@app.get("/api/reviews")
def list_reviews(status: str = ""):
    query = """
        SELECT r.*, d.student_id, d.chapter, d.file_name, d.version, s.name AS student_name
        FROM review_results r
        JOIN documents d ON d.id = r.document_id
        JOIN students s ON s.id = d.student_id
    """
    parameters = ()
    if status:
        query += " WHERE r.approval_status = ?"
        parameters = (status,)
    query += " ORDER BY r.created_at DESC"
    with db() as connection:
        rows = connection.execute(query, parameters).fetchall()
    return [decode_review(row) for row in rows]


@app.get("/api/reviews/{review_id}")
def get_review(review_id: str):
    with db() as connection:
        row = connection.execute(
            """
            SELECT r.*, d.student_id, d.chapter, d.file_name, d.version, d.uploaded_at,
                   s.name AS student_name, s.nim, s.title AS thesis_title, s.status AS student_status
            FROM review_results r
            JOIN documents d ON d.id = r.document_id
            JOIN students s ON s.id = d.student_id
            WHERE r.id = ?
            """,
            (review_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Hasil pemeriksaan tidak ditemukan")
    return decode_review(row)


@app.patch("/api/reviews/{review_id}")
def edit_review(review_id: str, payload: dict):
    findings = payload.get("findings")
    if not isinstance(findings, list) or any(not isinstance(item, dict) for item in findings):
        raise HTTPException(400, "findings harus berupa daftar objek")
    with db() as connection:
        review = connection.execute(
            "SELECT * FROM review_results WHERE id = ?", (review_id,)
        ).fetchone()
        if not review:
            raise HTTPException(404, "Hasil pemeriksaan tidak ditemukan")
        if review["feedback_sent"]:
            raise HTTPException(409, "Feedback yang sudah dikirim tidak dapat diubah")
        connection.execute(
            "UPDATE review_results SET findings = ?, approval_status = ? WHERE id = ?",
            (json.dumps(findings, ensure_ascii=False), "Menunggu persetujuan dosen", review_id),
        )
    return {"status": "Menunggu persetujuan dosen", "findings": findings}


@app.get("/api/reviews/{review_id}/draft")
def feedback_draft(review_id: str):
    review = get_review(review_id)
    findings = review["findings"]
    lines = [
        f"Halo {review['student_name']}, berikut catatan bimbingan untuk {review['chapter']}:",
        "",
    ]
    if findings:
        for index, finding in enumerate(findings, start=1):
            lines.append(
                f"{index}. [{finding.get('priority', 'Catatan')}] "
                f"{finding.get('location', review['chapter'])}: "
                f"{finding.get('recommendation', finding.get('finding', 'Mohon ditinjau.'))}"
            )
    else:
        lines.append("Belum ada catatan revisi.")
    lines.extend(["", "Silakan tinjau dan kirimkan kembali dokumen revisi."])
    return {
        "draft": "\n".join(lines),
        "approval_status": review["approval_status"],
        "approval_required": review["approval_status"] != "Disetujui dosen",
    }


@app.get("/api/reviews/{review_id}/report")
def export_review_report(review_id: str, format: str = "docx"):
    if format not in {"docx", "pdf"}:
        raise HTTPException(400, "Format laporan yang didukung: docx atau pdf")
    review = get_review(review_id)
    title = f"Laporan pemeriksaan - {review['student_name']} - {review['chapter']}"
    lines = [
        title,
        f"NIM: {review['nim']}",
        f"Judul: {review['thesis_title']}",
        f"Dokumen: {review['file_name']} (revisi ke-{review['version']})",
        f"Tanggal pemeriksaan: {review['created_at']}",
        "",
        review["summary"],
        "",
        "Temuan dan rekomendasi:",
    ]
    for index, finding in enumerate(review["findings"], start=1):
        lines.append(
            f"{index}. [{finding.get('priority', 'Catatan')}] "
            f"{finding.get('location', review['chapter'])} - {finding.get('category', 'umum')}"
        )
        lines.append(f"   Temuan: {finding.get('finding', '')}")
        lines.append(f"   Rekomendasi: {finding.get('recommendation', '')}")

    if format == "docx":
        from docx import Document
        from io import BytesIO

        document = Document()
        document.add_heading(title, 0)
        for line in lines[1:]:
            document.add_paragraph(line)
        output = BytesIO()
        document.save(output)
        media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        extension = "docx"
        content = output.getvalue()
    else:
        import fitz

        output = fitz.open()
        wrapped_lines = []
        for line in lines:
            wrapped_lines.extend(textwrap.wrap(line, width=88) or [""])
        for offset in range(0, len(wrapped_lines), 48):
            page = output.new_page()
            page.insert_text(
                (48, 52),
                "\n".join(wrapped_lines[offset:offset + 48]),
                fontsize=10,
                lineheight=1.35,
            )
        content = output.tobytes()
        output.close()
        media_type = "application/pdf"
        extension = "pdf"

    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="review-{review_id}.{extension}"'},
    )


@app.get("/api/students/{student_id}/history")
def student_history(student_id: str):
    with db() as connection:
        student = connection.execute(
            "SELECT * FROM students WHERE id = ?", (student_id,)
        ).fetchone()
        if not student:
            raise HTTPException(404, "Mahasiswa tidak ditemukan")
        rows = connection.execute(
            """
            SELECT d.id AS document_id, d.chapter, d.file_name, d.version, d.status AS document_status,
                   d.uploaded_at, r.id AS review_id, r.summary, r.findings,
                   r.approval_status, r.feedback_sent, r.created_at AS reviewed_at
            FROM documents d
            LEFT JOIN review_results r ON r.document_id = d.id
            WHERE d.student_id = ?
            ORDER BY d.chapter, d.version DESC
            """,
            (student_id,),
        ).fetchall()
    history = []
    for row in rows:
        item = dict(row)
        if item["findings"] is not None:
            item["findings"] = json.loads(item["findings"])
        history.append(item)
    return {"student": dict(student), "documents": history}


@app.patch("/api/students/{student_id}/status")
def update_student_status(student_id: str, payload: dict):
    allowed_statuses = {
        "Belum mengirimkan dokumen",
        "Dokumen diterima",
        "Sedang diperiksa AI",
        "Menunggu persetujuan dosen",
        "Revisi siap dikirim",
        "Revisi dikirim ke mahasiswa",
        "Mahasiswa sedang mengerjakan revisi",
        "Revisi diterima kembali",
        "Revisi selesai",
        "Menunggu evaluasi dosen",
    }
    status = str(payload.get("status", "")).strip()
    if status not in allowed_statuses:
        raise HTTPException(400, "Status bimbingan tidak valid")
    with db() as connection:
        student = connection.execute(
            "SELECT id FROM students WHERE id = ?", (student_id,)
        ).fetchone()
        if not student:
            raise HTTPException(404, "Mahasiswa tidak ditemukan")
        connection.execute(
            "UPDATE students SET status = ? WHERE id = ?", (status, student_id)
        )
        connection.execute(
            "INSERT INTO supervision_logs VALUES (?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), student_id, "status_changed", status, date.today().isoformat()),
        )
    return {"student_id": student_id, "status": status}


@app.get("/api/students/{student_id}/compare")
def compare_revisions(student_id: str, chapter: str):
    with db() as connection:
        student = connection.execute(
            "SELECT id FROM students WHERE id = ?", (student_id,)
        ).fetchone()
        if not student:
            raise HTTPException(404, "Mahasiswa tidak ditemukan")
        rows = connection.execute(
            """
            SELECT * FROM documents WHERE student_id = ? AND chapter = ?
            ORDER BY version DESC LIMIT 2
            """,
            (student_id, chapter),
        ).fetchall()
    if len(rows) < 2:
        raise HTTPException(409, "Perlu minimal dua revisi pada bab yang sama")
    newer, older = rows[0], rows[1]
    newer_text = extract_text(Path(newer["file_path"]))
    older_text = extract_text(Path(older["file_path"]))
    diff = list(
        difflib.unified_diff(
            older_text.splitlines(),
            newer_text.splitlines(),
            fromfile=f"Revisi {older['version']}",
            tofile=f"Revisi {newer['version']}",
            lineterm="",
        )
    )
    return {
        "chapter": chapter,
        "older_version": older["version"],
        "newer_version": newer["version"],
        "diff": diff,
    }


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
    return {
        "status": "Tercatat di demo; integrasi WhatsApp belum dikonfigurasi",
        "delivered": False,
    }


@app.get("/api/reports/daily")
def daily_report():
    today = date.today().isoformat()
    with db() as connection:
        total = connection.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        waiting = connection.execute(
            "SELECT COUNT(*) FROM students WHERE status LIKE '%persetujuan%'"
        ).fetchone()[0]
        submitted = connection.execute(
            "SELECT COUNT(*) FROM documents WHERE substr(uploaded_at, 1, 10) = ?",
            (today,),
        ).fetchone()[0]
        reviewed = connection.execute(
            "SELECT COUNT(*) FROM review_results WHERE substr(created_at, 1, 10) = ?",
            (today,),
        ).fetchone()[0]
        sent = connection.execute(
            "SELECT COUNT(*) FROM supervision_logs WHERE activity_type = 'feedback_sent' AND activity_date = ?",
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
        f"- Mahasiswa mengirim dokumen hari ini: {submitted}.",
        f"- Dokumen diperiksa hari ini: {reviewed}.",
        f"- Feedback tercatat dikirim hari ini: {sent}.",
        f"- Menunggu persetujuan dosen: {waiting}.",
    ]
    for index, row in enumerate(activities, start=1):
        chapter = row["chapter"] or "-"
        revision = row["version"] or "-"
        lines.append(f"{index}. {row['name']} - {chapter} - Revisi ke-{revision} - Status: {row['status']}")
    return {
        "date": today,
        "totals": {
            "students": total,
            "documents_submitted": submitted,
            "documents_reviewed": reviewed,
            "feedback_sent": sent,
            "awaiting_approval": waiting,
        },
        "report": "\n".join(lines),
    }


@app.get("/api/reports/weekly")
def weekly_report():
    start, end = date_window(7)
    with db() as connection:
        total_students = connection.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        documents = connection.execute(
            "SELECT COUNT(*) FROM documents WHERE substr(uploaded_at, 1, 10) BETWEEN ? AND ?",
            (start, end),
        ).fetchone()[0]
        reviews = connection.execute(
            "SELECT COUNT(*) FROM review_results WHERE substr(created_at, 1, 10) BETWEEN ? AND ?",
            (start, end),
        ).fetchone()[0]
        awaiting = connection.execute(
            "SELECT COUNT(*) FROM review_results WHERE approval_status = 'Menunggu persetujuan dosen' "
            "AND substr(created_at, 1, 10) BETWEEN ? AND ?",
            (start, end),
        ).fetchone()[0]
        sent = connection.execute(
            "SELECT COUNT(*) FROM supervision_logs WHERE activity_type = 'feedback_sent' "
            "AND activity_date BETWEEN ? AND ?",
            (start, end),
        ).fetchone()[0]
    return {
        "period": {"start": start, "end": end},
        "totals": {
            "students": total_students,
            "documents_submitted": documents,
            "documents_reviewed": reviews,
            "awaiting_approval": awaiting,
            "feedback_sent": sent,
        },
    }


def handle_supervisor_message(message_text):
    cleaned_message = " ".join(message_text.split())
    normalized = cleaned_message.lower()
    if normalized in {"halo", "hai", "help", "bantuan", "menu"}:
        return (
            "AI Dosbing siap menerima perintah.\n"
            "- status mahasiswa\n"
            "- mahasiswa belum revisi\n"
            "- laporan hari ini\n"
            "- laporan minggu ini\n"
            "- riwayat NAMA\n"
            "Unggah dokumen melalui dashboard lokal; analisis AI belum aktif."
        )
    if normalized == "status mahasiswa":
        students = list_students()
        if not students:
            return "Belum ada mahasiswa terdaftar."
        return "\n".join(
            f"{student['name']} — {student['status']}" for student in students
        )
    if normalized == "mahasiswa belum revisi":
        students = [
            student for student in list_students()
            if student["status"] in {
                "Belum mengirimkan dokumen",
                "Mahasiswa sedang mengerjakan revisi",
            }
        ]
        if not students:
            return "Tidak ada mahasiswa berstatus belum mengirim revisi."
        return "\n".join(
            f"{student['name']} — {student['status']}" for student in students
        )
    if normalized in {"laporan hari ini", "laporan hari ini?"}:
        return daily_report()["report"]
    if normalized in {"laporan minggu ini", "laporan mingguan"}:
        report = weekly_report()
        totals = report["totals"]
        return (
            f"Laporan {report['period']['start']} sampai {report['period']['end']}\n"
            f"Total mahasiswa: {totals['students']}\n"
            f"Dokumen masuk: {totals['documents_submitted']}\n"
            f"Dokumen diperiksa: {totals['documents_reviewed']}\n"
            f"Menunggu persetujuan: {totals['awaiting_approval']}\n"
            f"Feedback tercatat dikirim: {totals['feedback_sent']}"
        )

    for prefix in ("riwayat ", "revisi terakhir "):
        if normalized.startswith(prefix):
            student_name = cleaned_message[len(prefix):].strip()
            if not student_name:
                return "Sertakan nama mahasiswa, contoh: riwayat Andi."
            with db() as connection:
                row = connection.execute(
                    """
                    SELECT r.summary, d.chapter, d.version
                    FROM students s
                    JOIN documents d ON d.student_id = s.id
                    JOIN review_results r ON r.document_id = d.id
                    WHERE s.name = ? COLLATE NOCASE
                    ORDER BY r.created_at DESC LIMIT 1
                    """,
                    (student_name,),
                ).fetchone()
            if not row:
                return f"Belum ada hasil pemeriksaan untuk {student_name}."
            return (
                f"{row['chapter']} — revisi ke-{row['version']}\n"
                f"{row['summary']}"
            )

    if normalized.startswith(("periksa ", "cek bab ")):
        return (
            "Penerimaan dokumen langsung melalui WhatsApp belum tersedia. "
            "Silakan unggah PDF/DOCX melalui dashboard; hasil pemeriksaan saat ini "
            "belum menggunakan AI."
        )
    return "Perintah belum dikenali. Kirim 'bantuan' untuk melihat perintah yang tersedia."


def claim_whatsapp_message(message_id):
    with db() as connection:
        cursor = connection.execute(
            """
            INSERT OR IGNORE INTO whatsapp_inbound
                (message_id, processing_status, received_at)
            VALUES (?, 'processing', ?)
            """,
            (message_id, now_iso()),
        )
        if cursor.rowcount == 1:
            return True
        row = connection.execute(
            "SELECT processing_status FROM whatsapp_inbound WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        if row and row["processing_status"] == "failed":
            connection.execute(
                "UPDATE whatsapp_inbound SET processing_status = 'processing', received_at = ? "
                "WHERE message_id = ?",
                (now_iso(), message_id),
            )
            return True
    return False


def set_whatsapp_message_status(message_id, status):
    with db() as connection:
        connection.execute(
            "UPDATE whatsapp_inbound SET processing_status = ? WHERE message_id = ?",
            (status, message_id),
        )


async def send_whatsapp_text(to, body, reply_to=None):
    access_token = os.environ.get("WHATSAPP_ACCESS_TOKEN", "").strip()
    phone_number_id = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    api_version = os.environ.get("WHATSAPP_API_VERSION", "").strip()
    if not access_token or not phone_number_id or not api_version:
        raise HTTPException(503, "WhatsApp Cloud API belum dikonfigurasi")
    if not phone_number_id.isascii() or not phone_number_id.isdecimal():
        raise HTTPException(503, "WHATSAPP_PHONE_NUMBER_ID tidak valid")
    if not re.fullmatch(r"v[0-9]+\.[0-9]+", api_version):
        raise HTTPException(503, "WHATSAPP_API_VERSION tidak valid")
    if len(body) > 4000:
        body = body[:3980] + "\n… respons dipotong."

    message = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "text",
        "text": {"preview_url": False, "body": body},
    }
    if reply_to:
        message["context"] = {"message_id": reply_to}
    url = (
        f"https://graph.facebook.com/{api_version}/"
        f"{phone_number_id}/messages"
    )
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(
                url,
                headers={"Authorization": f"Bearer {access_token}"},
                json=message,
            )
    except httpx.RequestError as error:
        logger.warning("WhatsApp Cloud API request failed: %s", type(error).__name__)
        raise HTTPException(502, "Gagal menghubungi WhatsApp Cloud API") from error

    if not response.is_success:
        logger.error("WhatsApp Cloud API returned HTTP %s", response.status_code)
        raise HTTPException(502, "WhatsApp Cloud API menolak pengiriman pesan")
    try:
        result = response.json()
    except ValueError as error:
        raise HTTPException(502, "Respons WhatsApp Cloud API tidak valid") from error
    messages = result.get("messages", [])
    if not messages or not messages[0].get("id"):
        raise HTTPException(502, "WhatsApp Cloud API tidak mengonfirmasi pesan")
    return messages[0]["id"]


@app.get("/webhooks/whatsapp", response_class=PlainTextResponse)
def verify_whatsapp_webhook(
    mode: str | None = Query(default=None, alias="hub.mode"),
    verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    challenge: str | None = Query(default=None, alias="hub.challenge"),
):
    expected_token = os.environ.get("WHATSAPP_VERIFY_TOKEN", "")
    if not expected_token:
        raise HTTPException(503, "WHATSAPP_VERIFY_TOKEN belum dikonfigurasi")
    if (
        mode != "subscribe"
        or not verify_token
        or not secrets.compare_digest(verify_token, expected_token)
        or challenge is None
    ):
        raise HTTPException(403, "Verifikasi webhook ditolak")
    return challenge


@app.post("/webhooks/whatsapp")
async def receive_whatsapp_webhook(request: Request):
    app_secret = os.environ.get("WHATSAPP_APP_SECRET", "").strip()
    supervisor_number = supervisor_whatsapp_number()
    phone_number_id = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    if not app_secret:
        raise HTTPException(503, "WHATSAPP_APP_SECRET belum dikonfigurasi")
    if not supervisor_number or not phone_number_id:
        raise HTTPException(503, "Nomor dosen dan Phone Number ID belum dikonfigurasi")

    body = await request.body()
    if len(body) > 1_000_000:
        raise HTTPException(413, "Payload webhook terlalu besar")
    signature = request.headers.get("x-hub-signature-256", "")
    expected_signature = "sha256=" + hmac.new(
        app_secret.encode("utf-8"), body, hashlib.sha256
    ).hexdigest()
    if not secrets.compare_digest(signature, expected_signature):
        raise HTTPException(401, "Tanda tangan webhook tidak valid")

    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise HTTPException(400, "Payload webhook bukan JSON valid") from error
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        raise HTTPException(400, "Objek webhook tidak didukung")

    replied = ignored = duplicates = 0
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            if change.get("field") != "messages":
                continue
            value = change.get("value", {})
            metadata = value.get("metadata", {})
            if metadata.get("phone_number_id") != phone_number_id:
                raise HTTPException(403, "Webhook berasal dari nomor bisnis yang tidak cocok")
            for message in value.get("messages", []):
                message_id = message.get("id")
                if not message_id:
                    ignored += 1
                    continue
                try:
                    sender = normalize_whatsapp_number(message.get("from", ""))
                except ValueError:
                    sender = None
                if sender != supervisor_number:
                    ignored += 1
                    continue
                if not claim_whatsapp_message(message_id):
                    duplicates += 1
                    continue

                if message.get("type") == "text":
                    incoming_text = message.get("text", {}).get("body", "")
                else:
                    incoming_text = ""
                if not incoming_text:
                    reply = (
                        "Jenis pesan ini belum didukung. Kirim perintah teks atau "
                        "bantuan untuk melihat menu."
                    )
                else:
                    reply = handle_supervisor_message(incoming_text)
                try:
                    await send_whatsapp_text(sender, reply, reply_to=message_id)
                except HTTPException:
                    set_whatsapp_message_status(message_id, "failed")
                    raise
                set_whatsapp_message_status(message_id, "sent")
                replied += 1

    return {
        "status": "ok",
        "replied": replied,
        "ignored": ignored,
        "duplicates": duplicates,
    }


@app.get("/api/health")
def health():
    return {"status": "ok", "timestamp": now_iso()}


@app.get("/api/settings")
def settings():
    return {
        "supervisor_whatsapp_configured": supervisor_whatsapp_number() is not None,
        "whatsapp_cloud_api_configured": bool(
            os.environ.get("WHATSAPP_ACCESS_TOKEN")
            and os.environ.get("WHATSAPP_PHONE_NUMBER_ID")
            and os.environ.get("WHATSAPP_API_VERSION")
        ),
        "whatsapp_webhook_configured": bool(
            os.environ.get("WHATSAPP_APP_SECRET")
            and os.environ.get("WHATSAPP_VERIFY_TOKEN")
        ),
    }
