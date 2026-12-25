---
title: AI Dosbing MVP
emoji: "\U0001F393"
colorFrom: blue
colorTo: indigo
sdk: docker
pinned: false
---

# AI Dosbing MVP

MVP AI Dosbing berbasis FastAPI dengan dashboard dan API. Versi ini menggunakan penyimpanan SQLite serta adapter pemeriksaan dan WhatsApp demo, sehingga dapat dijalankan tanpa kredensial berbayar.

## Jalankan gratis secara lokal

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
uvicorn app:app --host 0.0.0.0 --port 8000
```

Buka `http://localhost:8000`.

## Deployment gratis

Konfigurasi `render.yaml` mendukung deployment gratis pada Render. Buat Blueprint baru dari repository GitHub dan hubungkan repository ini. Untuk deployment nyata, tambahkan API WhatsApp dan OpenAI/LLM melalui environment variable pada adapter integrasi.

## API utama

- `GET /api/health`
- `POST /api/students`
- `GET /api/students`
- `POST /api/students/{student_id}/documents`
- `POST /api/reviews/{review_id}/approve`
- `POST /api/reviews/{review_id}/send`
- `GET /api/reports/daily`
