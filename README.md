# AI Dosbing prototype

Prototype AI Dosbing menyediakan backend FastAPI/SQLite dan demo frontend statis. Analisis AI dan pengiriman WhatsApp belum terhubung; endpoint review saat ini secara eksplisit menghasilkan catatan placeholder. Jangan gunakan untuk menyimpan data skripsi sensitif atau menganggap hasilnya sebagai pemeriksaan AI.

## Jalankan gratis secara lokal

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
uvicorn app:app --host 0.0.0.0 --port 8000
```

Buka `http://localhost:8000`.

## Deployment demo gratis

Frontend statis dipublikasikan melalui GitHub Pages:
https://deathknight66.github.io/ai-dosbing-mvp/

Frontend demo tidak tersambung ke backend dan tidak menyimpan data secara persisten.
Konfigurasi `render.yaml` tersedia, tetapi Render meminta metode pembayaran untuk membuat Blueprint pada akun saat ini. Backend belum di-deploy publik. Sebelum produksi, gunakan hosting Python dengan penyimpanan persisten dan konfigurasi layanan WhatsApp/LLM melalui environment variables.

## API utama

- `GET /api/health`
- `POST /api/students`
- `GET /api/students`
- `POST /api/students/{student_id}/documents`
- `GET /api/students/{student_id}/history`
- `GET /api/students/{student_id}/compare?chapter=Bab%20I`
- `PATCH /api/students/{student_id}/status`
- `GET /api/reviews`
- `GET /api/reviews/{review_id}`
- `PATCH /api/reviews/{review_id}`
- `GET /api/reviews/{review_id}/draft`
- `GET /api/reviews/{review_id}/report?format=docx|pdf`
- `POST /api/reviews/{review_id}/approve`
- `POST /api/reviews/{review_id}/send`
- `GET /api/reports/daily`
- `GET /api/reports/weekly`
