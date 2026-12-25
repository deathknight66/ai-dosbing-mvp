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
Konfigurasi `render.yaml` meminta paket web service gratis. Backend belum di-deploy publik dan Render mungkin tetap meminta metode pembayaran untuk membuat Blueprint. Blueprint mengaktifkan autentikasi HTTP Basic dan menghasilkan password acak; username default `admin`, sedangkan password dapat dilihat di environment service setelah dibuat. Jangan hapus perlindungan autentikasi saat backend dapat diakses publik.

Paket gratis tidak memiliki disk persisten dan dapat tertidur saat tidak aktif. Database SQLite dan dokumen unggahan dapat hilang saat restart/deploy; gunakan hanya untuk demo, bukan data bimbingan sebenarnya.

Mode lokal tanpa autentikasi hanya untuk penggunaan development di komputer sendiri. Untuk menjalankan mode terproteksi secara lokal, set `APP_ENV=production`, `AI_DOSBING_USERNAME`, dan `AI_DOSBING_PASSWORD`. `/api/health` tetap dapat diakses tanpa autentikasi untuk health check.

Nomor WhatsApp dosen disimpan hanya pada `.env` lokal yang masuk `.gitignore`; jangan menyalin nilai rahasia ke source, PRD, atau issue. Lihat [.env.example](./.env.example) untuk nama variabel. Endpoint `GET /api/settings` hanya melaporkan apakah nomor/WhatsApp Cloud API telah dikonfigurasi, tidak mengembalikan nilainya. Nomor dosen saja belum mengaktifkan pengiriman: token Meta, Phone Number ID, webhook, dan nomor kontak mahasiswa masih diperlukan.

## API utama

- `GET /api/health`
- `GET /api/settings`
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
