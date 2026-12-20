#!/usr/bin/env python3
"""Pengolahan data riwayat sensor sistem peringatan dini banjir (ESP32 + Firebase).

Subperintah:
  inspect   Deteksi format CSV dan tampilkan ringkasan awal
  analyze   Bersihkan data, hitung statistik, deteksi kejadian, buat grafik + laporan
  accuracy  Uji akurasi sensor (pengukuran manual vs pembacaan sensor)
  latency   Statistik latency notifikasi

Contoh:
  python banjir.py inspect riwayat.csv
  python banjir.py analyze riwayat.csv --out hasil --siaga 30 --bahaya 50
  python banjir.py accuracy akurasi.csv --out hasil
  python banjir.py latency latency.csv --out hasil
"""
import argparse
import re
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

TZ = "Asia/Jakarta"
FIELDS = ["jarak_cm", "tinggi_air", "status"]

ALIASES = {
    "waktu": ["waktu", "timestamp", "time", "datetime", "date", "tanggal", "ts",
              "epoch", "key", "created_at", "id"],
    "sensor": ["sensor", "sensor_id", "id_sensor", "node", "device"],
    "jarak_cm": ["jarak_cm", "jarak", "distance", "distance_cm"],
    "tinggi_air": ["tinggi_air", "tinggi", "tinggi_cm", "water_level", "level", "height"],
    "status": ["status", "kondisi", "state"],
}
STATUS_ORDER = {"NORMAL": 0, "SIAGA": 1, "BAHAYA": 2}


# ----------------------------------------------------------------- pemuatan

def read_any(path):
    """Baca CSV dengan pemisah otomatis (koma, titik koma, tab); aman untuk file 1 kolom."""
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        head = f.readline()
    sep = max([",", ";", "\t"], key=head.count)
    return pd.read_csv(path, sep=sep, encoding="utf-8-sig")

def parse_time(s: pd.Series) -> pd.Series:
    """Epoch (detik/milidetik) atau teks tanggal -> datetime Asia/Jakarta."""
    num = pd.to_numeric(s, errors="coerce")
    if num.notna().mean() > 0.9:
        med = num.dropna().median()
        unit = "ms" if med > 1e11 else "s"
        t = pd.to_datetime(num, unit=unit, utc=True, errors="coerce")
        return t.dt.tz_convert(TZ)
    t = pd.to_datetime(s, errors="coerce")
    if t.dt.tz is None:
        # asumsi data teks sudah dalam WIB
        return t.dt.tz_localize(TZ, nonexistent="shift_forward", ambiguous="NaT")
    return t.dt.tz_convert(TZ)


def _find(cols, key):
    low = {c.lower().strip(): c for c in cols}
    for a in ALIASES[key]:
        if a in low:
            return low[a]
    if key == "waktu":
        # Fallback: buang keterangan dalam kurung, mis. "Waktu (Berisi Data Simulasi)" -> "waktu"
        stripped = {re.sub(r"\s*\([^)]*\)\s*", " ", c).strip().lower(): c for c in cols}
        for a in ALIASES[key]:
            if a in stripped:
                return stripped[a]
    return None


def load(path):
    """Kembalikan (df_long, deskripsi_format). Kolom: waktu, sensor, jarak_cm, tinggi_air, status."""
    raw = read_any(path)
    raw.columns = [str(c).strip() for c in raw.columns]
    cols = list(raw.columns)

    # 1) kolom bentuk jalur datar: sensor1.1712345678000.tinggi_air (satu baris lebar)
    pat = re.compile(r"(sensor\s*_?\d+)[./_\- ](\d{10,13})[./_\- ](jarak_cm|tinggi_air|status)",
                     re.I)
    hits = [(c, pat.search(c)) for c in cols]
    hits = [(c, m) for c, m in hits if m]
    if len(hits) >= 3:
        recs = {}
        for c, m in hits:
            sid = re.sub(r"[\s_]", "", m.group(1).lower())
            key = (sid, m.group(2))
            recs.setdefault(key, {})[m.group(3).lower()] = raw[c].dropna().iloc[0] \
                if raw[c].notna().any() else np.nan
        df = pd.DataFrame([{"sensor": k[0], "waktu": k[1], **v} for k, v in recs.items()])
        fmt = "wide-jalur-datar"
    else:
        # 2) lebar per waktu: sensor1_tinggi_air, sensor2_status, Sensor 1 (cm), Sensor 1 Status, ...
        wide_field_map = {
            "jarak_cm": "jarak_cm",
            "tinggi_air": "tinggi_air",
            "(cm)": "tinggi_air",
            "cm": "tinggi_air",
            "status": "status",
        }
        pat2 = re.compile(r"^(sensor\s*_?\d+)[./_\- ]+(jarak_cm|tinggi_air|status|\(cm\)|cm)$", re.I)
        wide = [(c, pat2.match(c)) for c in cols]
        wide = [(c, m) for c, m in wide if m]
        tcol = _find(cols, "waktu")
        if len(wide) >= 2 and tcol:
            parts = []
            sensors = sorted({re.sub(r"[\s_]", "", m.group(1).lower()) for _, m in wide})
            for sid in sensors:
                sub = pd.DataFrame({"waktu": raw[tcol], "sensor": sid})
                for c, m in wide:
                    if re.sub(r"[\s_]", "", m.group(1).lower()) == sid:
                        sub[wide_field_map[m.group(2).lower()]] = raw[c]
                parts.append(sub)
            df = pd.concat(parts, ignore_index=True)
            fmt = "wide-per-waktu"
        else:
            # 3) long: satu baris = satu pembacaan satu sensor
            m = {k: _find(cols, k) for k in ALIASES}
            if m["waktu"] is None or m["tinggi_air"] is None and m["jarak_cm"] is None:
                raise SystemExit(
                    "Format CSV tidak dikenali. Kolom ditemukan: %s\n"
                    "Perlu kolom waktu + (tinggi_air atau jarak_cm). Jalankan `inspect` dan "
                    "tanyakan pengguna cara memetakan kolomnya." % cols)
            df = pd.DataFrame({"waktu": raw[m["waktu"]]})
            df["sensor"] = raw[m["sensor"]].astype(str) if m["sensor"] else "sensor1"
            for f in FIELDS:
                df[f] = raw[m[f]] if m[f] else np.nan
            fmt = "long" + ("" if m["sensor"] else " (tanpa kolom sensor -> 'sensor1')")

    for f in FIELDS:
        if f not in df:
            df[f] = np.nan
    df["waktu"] = parse_time(df["waktu"])
    df["sensor"] = df["sensor"].astype(str).str.lower().str.replace(r"[\s_]", "", regex=True)
    df["jarak_cm"] = pd.to_numeric(df["jarak_cm"], errors="coerce")
    df["tinggi_air"] = pd.to_numeric(df["tinggi_air"], errors="coerce")
    df["status"] = df["status"].astype(str).str.strip().str.upper().replace(
        {"NAN": np.nan, "NONE": np.nan, "": np.nan})
    return df[["waktu", "sensor", "jarak_cm", "tinggi_air", "status"]], fmt


# ----------------------------------------------------------------- pembersihan
def hampel(x: pd.Series, window=7, k=5.0, floor=1.0) -> pd.Series:
    med = x.rolling(window, center=True, min_periods=3).median()
    mad = (x - med).abs().rolling(window, center=True, min_periods=3).median() * 1.4826
    return (x - med).abs() > k * mad.clip(lower=floor)


def clean(df, siaga=None, bahaya=None):
    log = {"baris_awal": len(df)}
    df = df.dropna(subset=["waktu"]).copy()
    log["waktu_tidak_valid"] = log["baris_awal"] - len(df)

    n = len(df)
    df = df.drop_duplicates(subset=["waktu", "sensor"], keep="last")
    log["duplikat"] = n - len(df)
    df = df.sort_values(["sensor", "waktu"]).reset_index(drop=True)

    df["invalid"] = (df["jarak_cm"] < 0) | (df["tinggi_air"] < 0) | \
                    (df["tinggi_air"].isna() & df["jarak_cm"].isna())
    log["pembacaan_gagal_atau_negatif"] = int(df["invalid"].sum())

    # status dari ambang bila kolom status kosong
    if siaga is not None and bahaya is not None and df["status"].isna().all():
        t = df["tinggi_air"]
        df["status"] = np.where(t >= bahaya, "BAHAYA", np.where(t >= siaga, "SIAGA", "NORMAL"))

    df["outlier"] = False
    if df["tinggi_air"].notna().any():
        for s, g in df[~df["invalid"]].groupby("sensor"):
            df.loc[g.index, "outlier"] = hampel(g["tinggi_air"]).values
    log["outlier_hampel"] = int(df["outlier"].sum())
    df["valid"] = ~(df["invalid"] | df["outlier"])
    return df, log


# ----------------------------------------------------------------- analisis
def infer_interval(df):
    d = df.groupby("sensor")["waktu"].diff().dt.total_seconds().dropna()
    d = d[(d > 0) & (d < 600)]
    return float(d.median()) if len(d) else 30.0


def summary_sensor(df):
    v = df[df["valid"]]
    rows = []
    for s, g in v.groupby("sensor"):
        t = g["tinggi_air"].dropna()
        st = g["status"].value_counts(normalize=True) * 100
        rows.append({
            "sensor": s, "n_data": len(g), "rata2_cm": t.mean(), "std_cm": t.std(),
            "min_cm": t.min(), "median_cm": t.median(), "p95_cm": t.quantile(.95),
            "maks_cm": t.max(),
            "NORMAL_%": st.get("NORMAL", 0.0), "SIAGA_%": st.get("SIAGA", 0.0),
            "BAHAYA_%": st.get("BAHAYA", 0.0),
        })
    return pd.DataFrame(rows).round(2)


def summary_harian(df):
    v = df[df["valid"]].copy()
    v["tanggal"] = v["waktu"].dt.date
    g = v.groupby(["tanggal", "sensor"])
    out = g["tinggi_air"].agg(n_data="count", rata2_cm="mean", min_cm="min", maks_cm="max")
    out["n_SIAGA"] = g["status"].apply(lambda x: (x == "SIAGA").sum())
    out["n_BAHAYA"] = g["status"].apply(lambda x: (x == "BAHAYA").sum())
    return out.reset_index().round(2)


def kejadian(df, interval):
    """Episode berurutan dengan status != NORMAL (toleransi celah 3x interval)."""
    tol = pd.Timedelta(seconds=interval * 3)
    rows = []
    for s, g in df[df["valid"] & df["status"].isin(["SIAGA", "BAHAYA"])].groupby("sensor"):
        g = g.sort_values("waktu")
        ep = (g["waktu"].diff() > tol).cumsum()
        for _, e in g.groupby(ep):
            rows.append({
                "sensor": s, "mulai": e["waktu"].iloc[0], "selesai": e["waktu"].iloc[-1],
                "durasi_menit": round((e["waktu"].iloc[-1] - e["waktu"].iloc[0])
                                      .total_seconds() / 60, 1),
                "status_tertinggi": max(e["status"], key=lambda x: STATUS_ORDER[x]),
                "puncak_cm": e["tinggi_air"].max(),
            })
    cols = ["sensor", "mulai", "selesai", "durasi_menit", "status_tertinggi", "puncak_cm"]
    return pd.DataFrame(rows, columns=cols).sort_values("mulai") if rows else pd.DataFrame(columns=cols)


def kelengkapan(df, interval):
    """Kelengkapan data per sensor per hari, uptime, dan daftar celah (gap)."""
    gap_thr = interval * 3
    exp_per_day = 86400 / interval
    d = df.copy()
    d["tanggal"] = d["waktu"].dt.date
    harian = d.groupby(["tanggal", "sensor"]).size().rename("n_data").reset_index()
    harian["kelengkapan_%"] = (harian["n_data"] / exp_per_day * 100).clip(upper=100).round(1)

    gaps, uptime = [], []
    for s, g in d.groupby("sensor"):
        g = g.sort_values("waktu")
        dt = g["waktu"].diff().dt.total_seconds()
        span = (g["waktu"].iloc[-1] - g["waktu"].iloc[0]).total_seconds()
        down = dt[dt > gap_thr].sum() - gap_thr * (dt > gap_thr).sum()
        uptime.append({"sensor": s, "mulai": g["waktu"].iloc[0], "akhir": g["waktu"].iloc[-1],
                       "rentang_jam": round(span / 3600, 1), "n_data": len(g),
                       "n_diharapkan": int(span / interval) + 1,
                       "kelengkapan_%": round(min(100, len(g) / (span / interval + 1) * 100), 1),
                       "uptime_%": round(100 * (1 - max(down, 0) / span), 2) if span else 100.0})
        for i in g.index[dt.reindex(g.index) > gap_thr]:
            j = g.index.get_loc(i)
            gaps.append({"sensor": s, "dari": g["waktu"].iloc[j - 1], "sampai": g["waktu"].iloc[j],
                         "durasi_menit": round(dt[i] / 60, 1)})
    gaps = pd.DataFrame(gaps, columns=["sensor", "dari", "sampai", "durasi_menit"])
    if len(gaps):
        gaps = gaps.sort_values("durasi_menit", ascending=False)
    return harian, pd.DataFrame(uptime), gaps


def laju_kenaikan(df, interval):
    rows = []
    for s, g in df[df["valid"]].groupby("sensor"):
        g = g.sort_values("waktu")
        dt = g["waktu"].diff().dt.total_seconds() / 60
        dh = g["tinggi_air"].diff()
        ok = dt.between(0.01, interval * 2 / 60 + 1e-9)
        r = (dh / dt)[ok]
        if len(r):
            rows.append({"sensor": s, "laju_naik_maks_cm_per_menit": round(r.max(), 2),
                         "laju_turun_maks_cm_per_menit": round(r.min(), 2)})
    return pd.DataFrame(rows)


# ----------------------------------------------------------------- grafik
def plot_all(df, harian_ket, out, siaga, bahaya):
    figs = []
    v = df[df["valid"]]
    sensors = sorted(v["sensor"].unique())

    fig, axes = plt.subplots(len(sensors), 1, figsize=(11, 2.8 * len(sensors)), sharex=True,
                             squeeze=False)
    for ax, s in zip(axes[:, 0], sensors):
        g = v[v["sensor"] == s]
        ax.plot(g["waktu"], g["tinggi_air"], lw=.8, color="#1f77b4")
        if siaga is not None:
            ax.axhline(siaga, color="orange", ls="--", lw=1, label=f"Siaga ({siaga} cm)")
        if bahaya is not None:
            ax.axhline(bahaya, color="red", ls="--", lw=1, label=f"Bahaya ({bahaya} cm)")
        ax.set_ylabel("Tinggi air (cm)")
        ax.set_title(s, loc="left", fontsize=10)
        ax.grid(alpha=.3)
        if siaga is not None or bahaya is not None:
            ax.legend(loc="upper right", fontsize=8)
    axes[-1, 0].set_xlabel("Waktu (WIB)")
    fig.suptitle("Tinggi air per sensor")
    fig.tight_layout()
    p = out / "grafik_tinggi_air.png"; fig.savefig(p, dpi=150); plt.close(fig); figs.append(p)

    h = harian_ket
    if len(h):
        pv = h.pivot(index="tanggal", columns="sensor", values="maks_cm")
        ax = pv.plot(kind="bar", figsize=(10, 4))
        ax.set_ylabel("Tinggi air maks (cm)"); ax.set_xlabel("Tanggal")
        ax.set_title("Tinggi air maksimum harian"); ax.grid(axis="y", alpha=.3)
        plt.xticks(rotation=45); plt.tight_layout()
        p = out / "grafik_maks_harian.png"; plt.savefig(p, dpi=150); plt.close(); figs.append(p)

    st = v.groupby("sensor")["status"].value_counts(normalize=True).unstack(fill_value=0) * 100
    st = st.reindex(columns=[c for c in ["NORMAL", "SIAGA", "BAHAYA"] if c in st.columns])
    if len(st.columns):
        ax = st.plot(kind="bar", stacked=True, figsize=(7, 4),
                     color={"NORMAL": "#2ca02c", "SIAGA": "orange", "BAHAYA": "red"})
        ax.set_ylabel("Persentase data (%)"); ax.set_title("Distribusi status per sensor")
        plt.xticks(rotation=0); plt.tight_layout()
        p = out / "grafik_status.png"; plt.savefig(p, dpi=150); plt.close(); figs.append(p)
    return figs


# ----------------------------------------------------------------- laporan
def md_table(d: pd.DataFrame) -> str:
    if d is None or d.empty:
        return "_(tidak ada data)_\n"
    d = d.copy()
    for c in d.columns:
        if pd.api.types.is_datetime64_any_dtype(d[c]):
            d[c] = d[c].dt.strftime("%d-%m-%Y %H:%M:%S")
    head = "| " + " | ".join(map(str, d.columns)) + " |\n"
    sep = "|" + "---|" * len(d.columns) + "\n"
    body = "".join("| " + " | ".join(str(x) for x in r) + " |\n" for r in d.values)
    return head + sep + body


def cmd_inspect(a):
    df, fmt = load(a.csv)
    print(f"Format terdeteksi : {fmt}")
    print(f"Jumlah baris      : {len(df)}")
    print(f"Sensor            : {sorted(df['sensor'].unique())}")
    print(f"Rentang waktu     : {df['waktu'].min()}  ->  {df['waktu'].max()}")
    print(f"Interval median   : {infer_interval(df):.0f} detik")
    print("Nilai kosong      :", df.isna().sum().to_dict())
    print("Status            :", df['status'].value_counts(dropna=False).to_dict())
    print(df.describe(include='all').T.to_string())
    print("\nContoh 5 baris:\n", df.head().to_string())


def cmd_analyze(a):
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    df, fmt = load(a.csv)
    df, log = clean(df, a.siaga, a.bahaya)
    interval = a.interval or infer_interval(df)

    ss = summary_sensor(df); sh = summary_harian(df)
    kj = kejadian(df, interval)
    kh, up, gp = kelengkapan(df, interval)
    lj = laju_kenaikan(df, interval)

    df.to_csv(out / "data_bersih.csv", index=False)
    ss.to_csv(out / "ringkasan_sensor.csv", index=False)
    sh.to_csv(out / "ringkasan_harian.csv", index=False)
    kj.to_csv(out / "kejadian_siaga_bahaya.csv", index=False)
    kh.to_csv(out / "kelengkapan_harian.csv", index=False)
    up.to_csv(out / "uptime.csv", index=False)
    gp.to_csv(out / "celah_data.csv", index=False)
    figs = plot_all(df, sh, out, a.siaga, a.bahaya)

    n_valid = int(df["valid"].sum())
    r = [f"# Hasil Analisis Data Riwayat Sensor\n",
         f"- Berkas: `{a.csv}` (format: {fmt})",
         f"- Periode: {df['waktu'].min():%d-%m-%Y %H:%M} s.d. {df['waktu'].max():%d-%m-%Y %H:%M} WIB "
         f"({(df['waktu'].max() - df['waktu'].min()).total_seconds() / 86400:.1f} hari)",
         f"- Interval pencatatan (median): {interval:.0f} detik",
         f"- Ambang batas: siaga={a.siaga}, bahaya={a.bahaya} (cm)\n",
         "## 1. Pembersihan data\n",
         f"| Langkah | Jumlah |\n|---|---|",
         f"| Baris awal | {log['baris_awal']} |",
         f"| Waktu tidak valid (dibuang) | {log['waktu_tidak_valid']} |",
         f"| Duplikat (dibuang) | {log['duplikat']} |",
         f"| Pembacaan gagal / negatif (ditandai) | {log['pembacaan_gagal_atau_negatif']} |",
         f"| Outlier Hampel (ditandai) | {log['outlier_hampel']} |",
         f"| **Data valid dipakai analisis** | **{n_valid}** |\n",
         "## 2. Statistik tinggi air per sensor\n", md_table(ss),
         "## 3. Ringkasan harian\n", md_table(sh),
         "## 4. Kejadian SIAGA / BAHAYA\n", md_table(kj),
         "## 5. Keandalan sistem (kelengkapan data & uptime)\n", md_table(up),
         "Celah data terpanjang (> 3x interval):\n", md_table(gp.head(10)),
         "## 6. Laju perubahan tinggi air\n", md_table(lj),
         "## 7. Grafik\n"] + [f"![{p.stem}]({p.name})\n" for p in figs]
    (out / "laporan.md").write_text("\n".join(r), encoding="utf-8")
    print(f"Selesai. Output di: {out.resolve()}")
    for p in sorted(out.iterdir()):
        print("  -", p.name)


def _pick(cols, names):
    low = {c.lower(): c for c in cols}
    for n in names:
        for k, c in low.items():
            if n in k:
                return c
    return None


def cmd_accuracy(a):
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    d = read_any(a.csv)
    cm = a.manual or _pick(d.columns, ["manual", "penggaris", "aktual", "actual", "referensi"])
    cs = a.sensor_col or _pick(d.columns, ["sensor", "terbaca", "pembacaan", "ukur_sensor"])
    if not cm or not cs or cm == cs:
        raise SystemExit(f"Kolom tidak ketemu. Ada: {list(d.columns)}. Gunakan --manual dan --sensor-col.")
    gcol = _pick([c for c in d.columns if c not in (cm, cs)], ["id", "nama", "sensor"])
    d["_err"] = pd.to_numeric(d[cs], errors="coerce") - pd.to_numeric(d[cm], errors="coerce")
    d["_man"] = pd.to_numeric(d[cm], errors="coerce")
    d = d.dropna(subset=["_err", "_man"])

    def stats(g):
        e, m = g["_err"], g["_man"]
        ss_res = (e ** 2).sum(); ss_tot = ((g[cs].astype(float) - g[cs].astype(float).mean()) ** 2).sum()
        return pd.Series({
            "n": len(g), "bias_cm": e.mean(), "MAE_cm": e.abs().mean(),
            "RMSE_cm": np.sqrt((e ** 2).mean()),
            "MAPE_%": (e.abs() / m.replace(0, np.nan)).mean() * 100,
            "r": np.corrcoef(g[cm].astype(float), g[cs].astype(float))[0, 1] if len(g) > 2 else np.nan,
            "akurasi_%": 100 - (e.abs() / m.replace(0, np.nan)).mean() * 100})

    res = d.groupby(gcol).apply(stats, include_groups=False).round(3) if gcol else pd.DataFrame()
    tot = stats(d).round(3).to_frame("KESELURUHAN").T
    res = pd.concat([res, tot]) if len(res) else tot
    res.to_csv(out / "akurasi_sensor.csv")
    fig, ax = plt.subplots(figsize=(5, 5))
    ax.scatter(d["_man"], d[cs].astype(float), s=18)
    lim = [min(d["_man"].min(), d[cs].min()), max(d["_man"].max(), d[cs].max())]
    ax.plot(lim, lim, "r--", lw=1, label="Ideal (y = x)")
    ax.set_xlabel("Pengukuran manual (cm)"); ax.set_ylabel("Pembacaan sensor (cm)")
    ax.set_title("Akurasi sensor"); ax.legend(); ax.grid(alpha=.3)
    fig.tight_layout(); fig.savefig(out / "grafik_akurasi.png", dpi=150)
    print(md_table(res.reset_index()))
    print(f"Tersimpan di {out.resolve()}")


def cmd_latency(a):
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    d = read_any(a.csv)
    c = a.col or _pick(d.columns, ["latency", "latensi", "delay", "selisih", "detik"])
    if c:
        x = pd.to_numeric(d[c], errors="coerce").dropna()
    else:
        t0 = _pick(d.columns, ["trigger", "kirim", "mulai"]); t1 = _pick(d.columns, ["terima", "diterima", "received"])
        if not t0 or not t1:
            raise SystemExit(f"Kolom latency tidak ketemu. Ada: {list(d.columns)}. Gunakan --col.")
        x = (pd.to_datetime(d[t1]) - pd.to_datetime(d[t0])).dt.total_seconds().dropna()
    res = pd.DataFrame([{"n": len(x), "rata2": x.mean(), "min": x.min(), "maks": x.max(),
                         "std": x.std(), "median": x.median(), "p95": x.quantile(.95)}]).round(3)
    res.to_csv(out / "latency.csv", index=False)
    fig, ax = plt.subplots(figsize=(7, 3.5))
    ax.plot(range(1, len(x) + 1), x.values, marker="o")
    ax.axhline(x.mean(), color="r", ls="--", label=f"Rata-rata {x.mean():.2f}")
    ax.set_xlabel("Percobaan ke-"); ax.set_ylabel("Latency (satuan sesuai CSV)")
    ax.legend(); ax.grid(alpha=.3); fig.tight_layout(); fig.savefig(out / "grafik_latency.png", dpi=150)
    print(md_table(res)); print(f"Tersimpan di {out.resolve()}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("inspect"); s.add_argument("csv"); s.set_defaults(f=cmd_inspect)
    s = sub.add_parser("analyze"); s.add_argument("csv"); s.add_argument("--out", default="hasil")
    s.add_argument("--siaga", type=float); s.add_argument("--bahaya", type=float)
    s.add_argument("--interval", type=float, help="detik; default: dideteksi otomatis")
    s.set_defaults(f=cmd_analyze)
    s = sub.add_parser("accuracy"); s.add_argument("csv"); s.add_argument("--out", default="hasil")
    s.add_argument("--manual"); s.add_argument("--sensor-col"); s.set_defaults(f=cmd_accuracy)
    s = sub.add_parser("latency"); s.add_argument("csv"); s.add_argument("--out", default="hasil")
    s.add_argument("--col"); s.set_defaults(f=cmd_latency)
    a = p.parse_args(); a.f(a)


if __name__ == "__main__":
    sys.exit(main())
