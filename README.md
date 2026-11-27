# ERD Generator

Aplikasi web untuk mengubah skema SQL dan teks UML menjadi file `.drawio` dengan tata letak otomatis, menghasilkan kode awal proyek dari skema database, serta menyusun dokumen PRD terstruktur hingga daftar task implementasi.

Fitur utama untuk mengolah file SQL, menulis teks UML manual, menyalin kamus data, dan membuat kode awal berjalan langsung tanpa akun dan tanpa AI. Endpoint AI dan login Google bersifat opsional untuk asisten chat UML, wizard PRD, dan sinkronisasi riwayat PRD.

## Fitur Utama

### 1. Dari File SQL

Mengunggah file `.sql` (encoding UTF-8) berisi perintah `CREATE TABLE`, termasuk definisi foreign key melalui `FOREIGN KEY ... REFERENCES`, `REFERENCES` di baris kolom, maupun `ALTER TABLE ... ADD CONSTRAINT` (seperti hasil ekspor dbdiagram.io dan phpMyAdmin).

Satu kali proses menghasilkan satu file `.drawio` berisi tiga halaman:

- **ERD (Notasi Chen):** Persegi panjang untuk entitas, oval untuk atribut (primary key digarisbawahi, foreign key dicetak miring), belah ketupat untuk relasi beserta label kardinalitas `N` dan `1`. Nama relasi diambil dari nama kolom foreign key, pola pasangan tabel, atau anotasi komentar `-- @rel: nama_relasi` di kolom foreign key.
- **Class Diagram:** Satu kelas per tabel lengkap dengan atribut, method CRUD bawaan (`create`, `read`, `update`, `delete`), dan relasi antar tabel.
- **Kamus Data:** Daftar kolom per tabel (`No`, `Nama Kolom`, `Tipe Data`, `Kunci`, `Null`, `Default`, `Keterangan`). Kolom `Keterangan` diisi dari komentar `--` di samping kolom atau `COMMENT '...'`. Tersedia tombol **Salin Markdown** dan **Salin CSV** untuk laporan.

Di tab yang sama tersedia fitur **Kode awal dari skema** (deterministik, tanpa AI) untuk menghasilkan file starter code lengkap dengan pratinjau per file dan unduh `.zip`:

- **Laravel:** File migration berurutan dari tabel induk dan model Eloquent beserta relasinya.
- **Prisma:** `schema.prisma` untuk PostgreSQL, MySQL, atau SQLite.
- **SQLAlchemy:** `app/models.py` dengan sintaks SQLAlchemy 2.0 bertipe.

### 2. Dari Teks UML

Editor teks dengan nomor baris untuk membuat satu atau beberapa halaman diagram sekaligus dalam satu file `.drawio`. Setiap blok yang diawali baris `=== Nama Halaman` menjadi satu tab halaman terpisah.

Jenis diagram yang didukung:

- **Use Case:** Tata letak kiri ke kanan (Input, Proses, Output) dengan aktor utama di kiri, kotak sistem di tengah, dan aktor sekunder (`<<sekunder>>`) di kanan.
- **Sequence:** Mendukung `actor`, `boundary`, `control`, `entity`, `participant`, dan `database`, penomoran pesan otomatis, serta fragmen `alt`, `loop`, dan `opt` bersarang.
- **Activity:** Swimlane per peserta (`|Nama|`), percabangan `if`/`elseif`/`else`/`endif`, cabang paralel `fork`/`fork again`/`end fork`, dan panah loop `->`.
- **Class:** Kelas dengan atribut/method (`-` private, `+` public) serta relasi asosiasi, pewarisan (`<|--`), komposisi (`*--`), agregasi (`o--`), dan dependensi (`..>`).

Tambahan pada mode Teks UML:

- **Pelaporan error per baris:** Baris yang gagal di-parse tetap dilaporkan lengkap dengan nomor baris dan halaman tanpa menghentikan pembuatan halaman lain yang valid. Mengklik pesan error akan menyorot baris terkait di editor.
- **Perbaikan otomatis:** Penanganan heuristik berbasis aturan sintaks (`/api/fix`) untuk memperbaiki kesalahan penulisan umum dan menampilkan pratinjau perubahan sebelum diterapkan.
- **Asisten Chat AI (opsional):** Membuat atau merevisi teks UML langsung dari deskripsi bahasa alami lewat endpoint OpenAI-compatible (`/api/chat`, dibatasi 10 permintaan per jam per alamat pengunjung).

### 3. Pembuat PRD & Paket Diagram

Tab **PRD** memandu penyusunan dokumen PRD dari ide awal hingga daftar task implementasi:

1. **Input ide & referensi:** Deskripsi ide, bahasa dokumen (`Bahasa Indonesia` atau `English`), serta referensi opsional berupa aturan bisnis dan file `.sql` lama.
2. **Pertanyaan klarifikasi:** Lima pertanyaan untuk memperjelas kebutuhan, lengkap dengan opsi jawaban cepat.
3. **Pilihan teknologi:** Template stack (`Starter Next.js`, `React + FastAPI`, `Laravel + MySQL`, `Flutter + Supabase`, atau atur sendiri), tingkat keahlian (`pemula`, `menengah`, `pro`), dan budget infra (`zero cost`, `free tier`, `paid`).
4. **Struktur fitur & rencana teknis:** Pemetaan fitur per fase (Fase 1 sebagai MVP), user journey, teks use case, arsitektur, skema SQL DDL, spesifikasi API, serta pemeriksaan konsistensi antar-bagian (`prd_consistency.py`) agar fitur, use case, tabel, endpoint, dan task saling terhubung.
5. **Atomic tasks & ekspor:** Daftar task berurutan sesuai dependensi, lengkap dengan **Keterlacakan Fitur**. Hasil dapat diekspor sebagai `PRD.md`, disalin sebagai Markdown, diubah menjadi **prompt untuk AI coding agent** (`/api/prd/prompts`), dibuatkan **kode awal** dari DDL-nya, atau digabungkan menjadi **paket diagram lengkap** `.drawio` (ERD, Class Diagram, Kamus Data, Use Case, plus Sequence dan Activity per fitur Fase 1, maksimal 5 fitur).

### 4. Pratinjau, Ekspor, dan Riwayat

- **Pratinjau & ekspor diagram:** Pratinjau tiap halaman memakai viewer resmi draw.io (memerlukan koneksi internet), tombol **Unduh .drawio**, tautan **Buka di draw.io** (`app.diagrams.net`), serta ekspor gambar **PNG 2x**, **PNG 3x**, dan **SVG** langsung di browser.
- **Riwayat PRD:** Tanpa login, draf dan riwayat PRD tersimpan di `localStorage` browser (hingga 10 versi terakhir). Dengan **Masuk dengan Google** (opsional), draf tersimpan otomatis ke database akun (hingga 50 versi per PRD) dan bisa dibuka lintas perangkat, disertai opsi keluar dan hapus akun permanen (`/privacy.html`).
- **Tampilan & panduan:** Tema terang/gelap mengikuti preferensi perangkat atau pilihan pengguna, disertai tab **Panduan** dan panduan interaktif.

## Tech Stack

| Bagian | Teknologi |
|---|---|
| Frontend | React 19, Vite 8, Tailwind CSS 3, Axios, Lucide React |
| Backend | Python, FastAPI 0.115, Uvicorn 0.30, httpx, python-multipart |
| Database (opsional untuk riwayat PRD) | PostgreSQL (`psycopg[binary]` 3.3.5, misalnya Neon) atau SQLite lokal (`api/.local.db`) |
| Autentikasi (opsional) | Google OAuth 2.0 (ID token + cookie session bertanda tangan HMAC-SHA256) |
| Pengujian & Linting | pytest 8.3, ESLint 9 |
| Deployment | Vercel (SPA Vite + Python Serverless Function di `/api/index.py`) |

## Struktur Proyek

```text
.
├── api/                     # Backend FastAPI, parser SQL, generator draw.io, builder UML, PRD, auth & db
│   ├── index.py             # Entry point FastAPI dan definisi endpoint /api/*
│   ├── sql_parser.py        # Parser CREATE TABLE, ALTER TABLE, FK, dan komentar kolom
│   ├── generator.py         # Generator ERD notasi Chen (.drawio)
│   ├── class_diagram.py     # Generator Class Diagram dari SQL maupun teks UML
│   ├── data_dictionary.py   # Generator Kamus Data (.drawio, Markdown, CSV)
│   ├── codegen.py           # Generator kode awal Laravel, Prisma, dan SQLAlchemy
│   ├── uml.py               # Router multi-halaman teks UML (===) dan link app.diagrams.net
│   ├── usecase.py           # Parser & layout Use Case Diagram
│   ├── sequence.py          # Parser & layout Sequence Diagram
│   ├── activity.py          # Parser & layout Activity Diagram
│   ├── fixer.py             # Perbaikan sintaks teks UML berbasis aturan
│   ├── chat.py              # Klien endpoint OpenAI-compatible & rate limiter
│   ├── prd.py               # Generator PRD 3 tahap dan renderer Markdown
│   ├── prd_diagrams.py      # Pembangun paket diagram lengkap dari PRD
│   ├── prd_prompts.py       # Pembuat prompt implementasi untuk AI coding agent
│   ├── prd_consistency.py   # Pemeriksa keterlacakan antara fitur, use case, tabel, API, dan task
│   ├── auth.py              # Alur login Google OAuth 2.0 dan cookie sesi
│   ├── db.py                # Abstraksi penyimpanan SQLite lokal / PostgreSQL
│   ├── requirements.txt     # Dependensi Python untuk Vercel Serverless Function
│   └── test_*.py            # Suite pengujian pytest dan file sampel .sql
├── src/                     # Aplikasi frontend React + Vite
│   ├── App.jsx              # Shell utama dan navigasi 4 tab (File SQL, Teks UML, PRD, Panduan)
│   ├── drawio.js            # Helper URL app.diagrams.net, unduh file, dan parser error
│   ├── exportImage.js       # Ekspor halaman diagram ke PNG 2x/3x dan SVG
│   ├── viewer.js            # Loader script viewer resmi draw.io
│   ├── examples.js          # Contoh bawaan dan ringkasan sintaks tiap jenis UML
│   ├── account.js           # Manajemen status akun dan sinkronisasi draf lokal
│   └── components/          # Komponen UI (SqlMode, UmlTextMode, PrdMode, GuideMode, dll.)
├── examples/yabun/          # Contoh teks UML (activity, class, sequence) dan hasil .drawio
├── public/                  # Aset statis termasuk favicon.svg dan privacy.html
├── .env.example             # Template variabel environment backend
├── package.json             # Konfigurasi dan skrip frontend
├── requirements.txt         # Dependensi Python untuk lingkungan lokal
├── vercel.json              # Aturan rewrite /api/(.*) ke /api/index.py
└── vite.config.js           # Konfigurasi Vite dan proxy /api ke backend lokal
```

## Menjalankan Secara Lokal

### Prasyarat

- Node.js dan npm
- Python 3 (disarankan 3.11 atau lebih baru)

### 1. Clone Repositori

```bash
git clone https://github.com/rikzandompay/Web-Erd-Generate-NoteChain-.git
cd Web-Erd-Generate-NoteChain-
```

### 2. Siapkan Environment (Opsional)

Lewati langkah ini jika hanya ingin memakai fitur File SQL, Teks UML manual, Kamus Data, dan Kode Awal. Jika ingin mengaktifkan fitur Chat AI, PRD Generator, atau Login Google:

```bash
cp .env.example .env
```

Isi nilai variabel yang dibutuhkan di `.env` (lihat bagian Variabel Environment di bawah). Backend membaca file `.env` secara otomatis saat dijalankan di lokal.

### 3. Jalankan Backend (FastAPI)

Buat virtual environment Python, pasang dependensi, lalu jalankan Uvicorn dari dalam folder `api/`:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cd api
uvicorn index:app --reload --port 8000
```

Di Windows (PowerShell), aktifkan virtualenv dengan `.venv\Scripts\Activate.ps1`.

### 4. Jalankan Frontend (Vite)

Buka terminal baru di root proyek:

```bash
npm install
npm run dev
```

Buka `http://localhost:5173`. Selama development, Vite meneruskan permintaan `/api/*` ke `http://localhost:8000` (dapat diubah lewat variabel environment `API_PROXY`).

## Variabel Environment

Lihat `.env.example` untuk daftar lengkapnya. Semua variabel bersifat opsional sesuai fitur yang diaktifkan:

| Variabel | Kegunaan | Keterangan |
|---|---|---|
| `AI_BASE_URL` | Endpoint OpenAI-compatible (termasuk `/v1`) | Bawaan: `http://localhost:20128/v1` (misalnya 9Router lokal) |
| `AI_API_KEY` | API key penyedia AI (Bearer token) | Boleh kosong jika endpoint lokal tidak meminta key |
| `AI_MODEL` | Nama model untuk Chat UML dan PRD | Wajib diisi jika fitur AI digunakan |
| `PRD_AI_BASE_URL`, `PRD_AI_API_KEY`, `PRD_AI_MODEL` | Override endpoint/model khusus generator PRD | Opsional; jika `PRD_AI_MODEL` kosong, PRD memakai setelan `AI_*` |
| `PRD_AI_MODEL_PEMULA`, `PRD_AI_MODEL_MENENGAH`, `PRD_AI_MODEL_PRO` | Model PRD per tingkat keahlian | Opsional; hanya dipakai bila `PRD_AI_MODEL` diisi |
| `DATABASE_URL` (atau `POSTGRES_URL`) | URL koneksi PostgreSQL untuk riwayat PRD | Di lokal boleh kosong (otomatis memakai SQLite `api/.local.db`). Wajib di Vercel |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Kredensial OAuth Web Application dari Google Cloud Console | Redirect URI lokal: `http://localhost:5173/api/auth/google/callback` |
| `SESSION_SECRET` | Kunci penanda tangan cookie sesi (minimal 32 karakter acak) | Buat dengan `python3 -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `APP_URL` | URL dasar publik aplikasi | Opsional; dipakai jika header host reverse proxy perlu ditimpa |

## Ringkasan Endpoint API

| Endpoint | Metode | Fungsi |
|---|---|---|
| `/api/generate` | `POST` | Unggah `.sql` dan unduh `.drawio` (ERD, Class Diagram, Kamus Data) |
| `/api/dictionary` | `POST` | Ekstrak kamus data dari `.sql` dalam format Markdown dan CSV |
| `/api/code`, `/api/code/zip` | `POST` | Buat kode awal Laravel, Prisma, atau SQLAlchemy (JSON pratinjau atau `.zip`) |
| `/api/uml` | `POST` | Konversi teks UML multi-halaman (`===`) menjadi JSON berisi XML `.drawio` dan error baris |
| `/api/fix` | `POST` | Terapkan perbaikan sintaks otomatis berbasis aturan pada teks UML |
| `/api/chat` | `POST` | Hasilkan atau revisi teks UML dari deskripsi bahasa alami dengan model AI |
| `/api/prd/questions`, `/api/prd/idea`, `/api/prd/plan`, `/api/prd/tasks` | `POST` | Tahapan wizard PRD berbasis AI |
| `/api/prd/diagrams` | `POST` | Gabungkan seluruh diagram PRD (ERD, Class, Kamus Data, Use Case, Sequence, Activity) ke satu `.drawio` |
| `/api/prd/markdown`, `/api/prd/prompts` | `POST` | Render dokumen `PRD.md` dan prompt untuk AI coding agent |
| `/api/auth/google/login`, `/api/auth/google/callback`, `/api/auth/me`, `/api/auth/logout`, `/api/account` | `GET` / `POST` / `DELETE` | Login Google, informasi sesi, keluar, dan hapus akun permanen |
| `/api/plans`, `/api/plans/{plan_id}`, `/api/plans/{plan_id}/versions` | `GET` / `POST` / `PUT` / `DELETE` | Simpan, muat, perbarui, hapus PRD, dan kelola versi PRD milik akun |

## Pengujian dan Build

Jalankan test backend dari dalam folder `api/`:

```bash
cd api
pytest
```

Untuk build produksi dan pemeriksaan lint frontend dari root proyek:

```bash
npm run build
npm run lint
```

## Deploy ke Vercel

Repositori sudah menyertakan `vercel.json` yang meneruskan seluruh rute `/api/(.*)` ke `/api/index.py` serta `api/requirements.txt` untuk runtime Python Vercel.

1. Hubungkan repositori ke proyek Vercel (preset framework Vite).
2. Jika mengaktifkan fitur AI, isi `AI_BASE_URL`, `AI_API_KEY`, dan `AI_MODEL` di **Project Settings > Environment Variables**.
3. Jika mengaktifkan login Google dan riwayat PRD, tambahkan database PostgreSQL (misalnya Neon melalui tab Storage sehingga `DATABASE_URL` terisi otomatis), isi `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, dan `SESSION_SECRET`, lalu daftarkan `https://<domain-anda>/api/auth/google/callback` di Google Cloud Console.
