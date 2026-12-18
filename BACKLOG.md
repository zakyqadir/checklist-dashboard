# BACKLOG — checklist-dashboard

Dashboard Store Checklist (read-only) untuk Portal Hub, menggantikan tampilan dashboard app
Apps Script. **Bukan** pengganti app-nya: input checklist, foto temuan, dan Bank Pertanyaan tetap di GAS
(`scriptId 1mMIhbhg…`). Sumber data Supabase: `sc_audit_report`, `core_store_config`, `core_employee_master`.

Publik: `https://control.mataharijakarta.cloud/checklist` (portal proxy `/checklist/*` → `127.0.0.1:8096`,
`APP_BASE=/checklist`). Login: token SSO portal (`/checklist/sso`) atau NIK+PIN (`/checklist/login`).

| ID | Judul | Status | Catatan |
|---|---|---|---|
| **FEAT-001** | Dashboard read-only 1:1 dengan `DashboardModule.html`: filter (tipe/frekuensi/status/role/store/tanggal + 5 quick period), 4 KPI, distribusi status, panel **Performa Auditor ↔ Per Toko** (filter ALL/ACTIVE/INACTIVE, top-6 + expand, Export CSV), **Store Compliance**, **Daily Tracking Per Toko ↔ Per Staff** (4 kartu ringkas + MTD), **History** (counter + Export CSV) | ✅ Done (7 Des 2026) | renderer dipisah ke `dash.py`; state UI lewat query string; `?embed=1` menyembunyikan header app + auto-refresh 120 dtk |
| **FEAT-002** | Export CSV (performa, daily, history) | ✅ Done (7 Des 2026) | `/checklist/export/perf|daily|history` mengikuti filter aktif |
| **FEAT-003** | Bank Pertanyaan (RM-only) | ⬜ Backlog | tetap di GAS |

## Cakupan store & personil (7 Des 2026)

- **Semua store**, bukan hanya yang `is_active = true`: daftar diambil dari seluruh `core_store_config`
  (12 store) ditambah kode 3 digit yang muncul di `sc_audit`. Alasan: audit nyata ada di store yang
  ditandai nonaktif di master (mis. 655 Atrium Senen, 313 Pejaten).
- **Semua personil** dari `core_employee_master` (889 orang), tanpa filter `is_active`; tabel menampilkan
  top-6 + "Lihat Semua (N Personil)".

## Definisi angka (sama dengan dashboard GAS)

- **Rata-rata skor** = rata-rata `score_pct` (DB menyimpan 0..1 → dikali 100, dibulatkan).
- **Total walkthrough** = jumlah baris `sc_audit_report` setelah filter.
- **Defect / temuan** = Σ `total_fail`.
- **Anomali durasi < 5m** = baris dengan `pace_flag` mengandung `SUSPECT_FAST`.
- **Distribusi status** = `process_status`: Completed / Waiting Approval / Waiting Follow Up / sisanya Submitted.
- **Store compliance** = Opening/Closing pernah ada (Sudah/Belum) + jumlah Regular; Status `Active` bila regular > 0.
- **Kepatuhan MTD** = hari bulan berjalan yang punya walkthrough ÷ jumlah hari yang sudah lewat.

## Verifikasi (7 Des 2026)

- `GET /checklist/health` → `{"status":"ok","sb":true,"base":"/checklist"}`; publik lewat hub 200.
- Angka app = SQL: `count(*)` **1531**, `sum(total_fail)` **2352**, `pace_flag SUSPECT_FAST` **2**,
  `avg(score_pct)*100` **99%**, status Completed **1442** / Waiting Follow Up **86** / Waiting Approval **3**.
- SSO: `/checklist/sso?token=…&next=/checklist/?embed=1` → 303 + `sc_session`; dashboard tampil tanpa login
  di dalam portal (screenshot `Documents/portal-checklist-dashboard.png`).
- Catatan data: 2 baris `sc_audit` punya `site_code` bukan kode 3 digit → tetap dihitung di KPI (scope
  "semua store"), tapi tidak masuk tabel per store.

## Jebakan

- `score_pct` di DB **0..1**, bukan persen.
- `process_status` hanya ada di view `sc_audit_report` — wajib ikut di `select`, kalau tidak semua baris
  jatuh ke "Submitted".
- PostgREST `max-rows` 1000 → wajib pagination `Range` (lihat `sb_get`).

| FEAT-004 | SSO kuki bersama: bootstrap /login + terbit login/cp/sso + sapu logout (mds_sso.py). | Done (18 Des 2026) | e2e 8196 PASS |
