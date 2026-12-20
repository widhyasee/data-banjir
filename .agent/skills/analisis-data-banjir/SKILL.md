---
name: analisis-data-banjir
description: Mengolah dan menganalisis file CSV riwayat sensor sistem peringatan dini banjir berbasis IoT (ESP32 + sensor ultrasonik + Firebase) menggunakan Python. Gunakan skill ini setiap kali pengguna menyebut CSV riwayat/history sensor, data ketinggian air, status NORMAL/SIAGA/BAHAYA, data Firebase, uji akurasi sensor, latency notifikasi, uptime/kelengkapan data, atau meminta bahan Bab 4 / hasil pengujian skripsi banjir, walaupun tidak menyebut kata "analisis" secara eksplisit.
---

# Analisis Data Riwayat Sensor Banjir

Skill ini mengolah CSV hasil ekspor Firebase `history` (3 sensor ultrasonik, pencatatan tiap ±30 detik)
menjadi statistik, deteksi kejadian, grafik, dan laporan siap pakai untuk skripsi.
Semua pekerjaan dilakukan oleh satu skrip: `scripts/banjir.py` (pandas + matplotlib).

## Aturan utama
1. **Jangan menulis ulang logika analisis.** Panggil `scripts/banjir.py`. Ubah/extend skrip hanya jika pengguna meminta analisis yang belum ada.
2. **Jangan pernah memodifikasi CSV asli.** Semua keluaran ke folder `hasil/` (atau `--out` pilihan pengguna).
3. **Jangan mengarang angka.** Setiap angka di jawaban/laporan harus berasal dari keluaran skrip. Jika data tidak ada (mis. tidak ada kejadian SIAGA), katakan apa adanya.
4. Waktu dilaporkan dalam **WIB (Asia/Jakarta)**. Epoch Firebase (ms/detik) dikonversi otomatis.

## Alur kerja

### Langkah 0 – Pastikan lingkungan siap
```bash
python -c "import pandas, matplotlib, numpy" || pip install pandas matplotlib numpy
```

### Langkah 1 – Inspeksi format (selalu dulu)
```bash
python scripts/banjir.py inspect <file.csv>
```
Periksa: format terdeteksi, jumlah sensor, rentang waktu, interval median, nilai kosong, distribusi status.
Format yang dikenali otomatis: `long` (satu baris = satu pembacaan satu sensor), `wide-per-waktu`
(kolom `sensor1_tinggi_air`, `sensor2_status`, ...), dan `wide-jalur-datar` (`sensor1.<epoch>.tinggi_air`).
Jika skrip gagal mengenali kolom, **tanyakan ke pengguna** arti kolomnya; jangan menebak.
Lihat `references/format-data.md` untuk struktur data Firebase proyek ini.

### Langkah 2 – Kumpulkan parameter (tanya hanya yang belum diketahui)
- Ambang **siaga** dan **bahaya** (cm). Jika kolom `status` sudah ada di CSV, ambang hanya dipakai untuk garis di grafik; jika kosong, skrip menghitung status dari ambang.
- Interval pencatatan (default: terdeteksi otomatis, biasanya 30 detik).

### Langkah 3 – Analisis penuh
```bash
python scripts/banjir.py analyze <file.csv> --out hasil --siaga <cm> --bahaya <cm>
```
Keluaran di `hasil/`:
| Berkas | Isi |
|---|---|
| `laporan.md` | Laporan ringkas berbahasa Indonesia (tabel + grafik) |
| `data_bersih.csv` | Data dengan flag `invalid`, `outlier`, `valid` |
| `ringkasan_sensor.csv` | Mean, std, min, median, p95, maks, % status per sensor |
| `ringkasan_harian.csv` | Statistik per hari per sensor, jumlah SIAGA/BAHAYA |
| `kejadian_siaga_bahaya.csv` | Episode SIAGA/BAHAYA: mulai, selesai, durasi, puncak |
| `kelengkapan_harian.csv`, `uptime.csv`, `celah_data.csv` | Keandalan sistem: kelengkapan, uptime, celah data |
| `grafik_*.png` | Tinggi air, maks harian, distribusi status |

Pembersihan: baris waktu tak valid dan duplikat dibuang; pembacaan gagal (`-1`), negatif, dan outlier
(filter Hampel per sensor) **hanya ditandai**, tidak dihapus dari `data_bersih.csv`; statistik memakai baris `valid`.
Peringatan: lonjakan banjir yang nyata bisa terdeteksi sebagai outlier. Selalu laporkan jumlah outlier
dan cek apakah ada outlier yang berada dalam episode SIAGA/BAHAYA sebelum menyimpulkan.

### Langkah 4 – Analisis tambahan (hanya bila pengguna punya datanya)
```bash
# CSV dengan kolom pengukuran manual & pembacaan sensor (opsional kolom id sensor)
python scripts/banjir.py accuracy akurasi.csv --out hasil [--manual KOL --sensor-col KOL]
# CSV latency (satu kolom angka, atau dua kolom waktu kirim & waktu diterima)
python scripts/banjir.py latency latency.csv --out hasil [--col KOL]
```
Akurasi menghasilkan bias, MAE, RMSE, MAPE, korelasi r, dan scatter plot terhadap garis ideal.

### Langkah 5 – Laporkan ke pengguna
Ringkas dalam bahasa Indonesia: periode data, jumlah data valid vs dibuang, temuan utama
(puncak tinggi air, jumlah & durasi kejadian, uptime/kelengkapan, celah terpanjang),
dan **keterbatasan** (mis. tidak ada kejadian banjir nyata, celah data, outlier).
Sebutkan path berkas keluaran. Bila diminta teks skripsi, ikuti `references/format-data.md`
bagian "Kerangka subbab 4.2.5" dan hanya gunakan angka dari keluaran skrip.

## Pemecahan masalah
- `Format CSV tidak dikenali` → jalankan `inspect`, lihat daftar kolom, tanyakan pemetaan ke pengguna.
- Waktu bergeser 7 jam → epoch dianggap UTC dan dikonversi ke WIB; teks tanggal tanpa zona dianggap sudah WIB.
- Semua status NORMAL padahal ada air tinggi → cek ambang batas dan satuan (cm); jangan mengubah data.
- Kelengkapan rendah → lihat `celah_data.csv` (biasanya WiFi/listrik putus), bukan error skrip.
