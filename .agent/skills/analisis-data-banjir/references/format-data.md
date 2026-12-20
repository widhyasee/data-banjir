# Format data & kerangka laporan

## Struktur Firebase proyek ini
```
sensor1|sensor2|sensor3 : { jarak_cm, status }          # data terbaru (ditimpa tiap ±3 detik)
history/{sensorId}/{epoch_ms} : { jarak_cm, tinggi_air, status }   # riwayat tiap 30 detik
pengaturan : { batas_siaga, batas_bahaya, tinggi sensor ke dasar per sensor }
```
- `tinggi_air = tinggi_sensor_ke_dasar − jarak_cm`, minimum 0.
- `status`: NORMAL < SIAGA < BAHAYA berdasarkan `batas_siaga` / `batas_bahaya`.
- Pembacaan gagal sensor bernilai `-1` pada jarak (dilewati di riwayat oleh firmware).
- Kunci waktu = epoch milidetik (UTC). Jumlah entri ideal 7 hari per sensor = 2 × 60 × 24 × 7 = 20.160.

## Kerangka subbab 4.2.5 "Hasil Pengumpulan Data dan Analisis"
1. Deskripsi data (periode, jumlah data, interval, sensor) dan pembersihan data (tabel dari `laporan.md` §1).
2. Statistik tinggi air per sensor + grafik tinggi air (§2, `grafik_tinggi_air.png`).
3. Kejadian SIAGA/BAHAYA (§4). Jika tidak ada banjir nyata, tulis sebagai keterbatasan dan sebut hasil simulasi bila ada.
4. Keandalan sistem: kelengkapan data, uptime, celah (§5).
5. Akurasi sensor (`accuracy`) dan latency notifikasi (`latency`) bila datanya ada.
6. Pembahasan: kaitkan dengan tujuan penelitian (pemantauan real-time, integrasi Firebase–Telegram), tulis keterbatasan secara jujur.
