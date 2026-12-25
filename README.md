# AI Dosbing prototype

Prototype AI Dosbing menyediakan backend FastAPI/SQLite dan demo frontend statis. Webhook WhatsApp Cloud API dan balasan perintah dosen tersedia setelah kredensial Meta dikonfigurasi. Analisis AI belum terhubung; endpoint review secara eksplisit menghasilkan catatan placeholder. Jangan gunakan untuk menyimpan data skripsi sensitif atau menganggap hasilnya sebagai pemeriksaan AI.

## Jalankan gratis secara lokal

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
uvicorn app:app --host 0.0.0.0 --port 8000
```

Buka `http://localhost:8000`.
Dashboard menyediakan ringkasan progres, pendaftaran mahasiswa, unggah PDF/DOCX, persetujuan dosen, dan ekspor laporan. Dokumen hanya diproses lokal pada mode development.

## Deployment demo gratis

Frontend statis dipublikasikan melalui GitHub Pages:
https://deathknight66.github.io/ai-dosbing-mvp/

Frontend demo tidak tersambung ke backend dan tidak menyimpan data secara persisten.
Tampilan demo publik disamakan dengan dashboard lokal, dengan indikator jumlah mahasiswa dan progres simulasi yang tersimpan di browser.
Konfigurasi `render.yaml` meminta paket web service gratis. Backend belum di-deploy publik dan Render mungkin tetap meminta metode pembayaran untuk membuat Blueprint. Blueprint mengaktifkan autentikasi HTTP Basic dan menghasilkan password acak; username default `admin`, sedangkan password dapat dilihat di environment service setelah dibuat. Jangan hapus perlindungan autentikasi saat backend dapat diakses publik.

Paket gratis tidak memiliki disk persisten dan dapat tertidur saat tidak aktif. Database SQLite dan dokumen unggahan dapat hilang saat restart/deploy; gunakan hanya untuk demo, bukan data bimbingan sebenarnya.

Mode lokal tanpa autentikasi hanya untuk penggunaan development di komputer sendiri. Untuk menjalankan mode terproteksi secara lokal, set `APP_ENV=production`, `AI_DOSBING_USERNAME`, dan `AI_DOSBING_PASSWORD`. `/api/health` tetap dapat diakses tanpa autentikasi untuk health check.

Nomor WhatsApp dosen disimpan hanya pada `.env` lokal yang masuk `.gitignore`; jangan menyalin nilai rahasia ke source, PRD, atau issue. Lihat [.env.example](./.env.example) untuk nama variabel. Endpoint `GET /api/settings` hanya melaporkan apakah nomor/WhatsApp Cloud API telah dikonfigurasi, tidak mengembalikan nilainya.

### Uji bot WhatsApp Cloud API

1. Di Meta for Developers buat aplikasi, tambahkan produk WhatsApp, lalu mulai dari nomor tes Meta.
2. Tambahkan nomor WhatsApp dosen sebagai penerima tes di WhatsApp API Setup dan verifikasi kode yang diterima.
3. Isi `.env` lokal dengan `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_API_VERSION` (ambil versi dari contoh cURL Meta), `WHATSAPP_VERIFY_TOKEN` (buat string acak sendiri), dan `WHATSAPP_APP_SECRET` (App Secret dari pengaturan aplikasi). Jangan commit atau kirim nilai-nilai ini.
4. Jalankan backend dan ekspos port 8000 melalui tunnel HTTPS yang Anda kendalikan. Daftarkan callback `https://<domain-tunnel>/webhooks/whatsapp` di pengaturan Webhooks Meta, gunakan verify token yang sama, lalu subscribe ke field `messages`.
5. Kirim `bantuan`, `status mahasiswa`, `laporan hari ini`, atau `laporan minggu ini` dari nomor dosen terdaftar ke nomor tes Meta. Bot hanya membalas pengirim yang cocok dengan nomor dosen pada konfigurasi lokal.

Webhook memvalidasi `X-Hub-Signature-256` memakai App Secret, memeriksa Phone Number ID, dan mengabaikan pesan duplikat. Jangan membuka dashboard/API lokal ke internet tanpa HTTPS dan autentikasi. Balasan perintah tersedia, tetapi review AI dan penerimaan lampiran skripsi via WhatsApp belum diimplementasikan. Jangan mengandalkan tunnel gratis sebagai hosting produksi.

## API utama

- `GET /api/health`
- `GET /api/settings`
- `GET /webhooks/whatsapp` (verifikasi callback Meta)
- `POST /webhooks/whatsapp` (pesan masuk terverifikasi)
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
