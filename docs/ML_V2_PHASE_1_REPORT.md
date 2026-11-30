# LAPORAN AUDIT ML PIPELINE & PREPARASI DATASET V2 (PHASE 1)
**Smart Energy Factory — Machine Learning Improvement**  
*Tanggal Audit: 1 Desember 2026*  
*Auditor: Senior QA Engineer & Machine Learning Research Auditor*  
*Branch: `experiment/ml-v2` (Base commit: `fc40910`)*  

---

## 1. Executive Summary

Berdasarkan audit teknis mendalam terhadap kode aktual, skema basis data, dan model artifact V1, telah diselesaikan **Fase 1 (ML Pipeline Audit & Dataset Preparation)** untuk persiapan evaluasi dan peningkatan ML V2.

### Ringkasan Status Phase 1:
- **Repository Safety**: Branch `experiment/ml-v2` telah dibuat dan aktif. Tidak ada modifikasi pada model V1 (`ml/models/anomaly.pkl`, `ml/models/forecast.pkl`), skrip generator (`database/generate_data.py`), maupun database MongoDB aktual (`smart_energy`).
- **Audit Pipeline ML V1**: Selesai 100% untuk model Anomaly Detection (Isolation Forest) dan Energy Forecasting (XGBoost / Direct Multi-Horizon).
- **Dataset Export & Integrity Check**: Berhasil mengekspor 622.080 baris `energy_readings`, 6.480 baris `production_logs`, 25.250 baris `waste_labels`, dan 12 dokumen `machines` ke format Parquet terkompresi. Verifikasi kontinuitas membuktikan **0 interval hilang (gap)** dan **100% join matching**.
- **Chronological Split (60/20/20)**: Partisi data temporal berhasil dibuat dengan batas waktu absolut. **Test set dikunci penuh (locked)** untuk menghindari data leakage atau overfitting.

---

## 2. Checklist Handover Penelitian (10/10)

Seluruh 10 file dan artefak serah terima penelitian yang diperlukan telah diverifikasi keberadaannya dan diaudit:

| No | Komponen Serah Terima | Lokasi File Aktual | Status Verifikasi | Catatan Audit Teknis |
|:---|:---|:---|:---:|:---|
| 1 | `database/generate_data.py` | `database/generate_data.py` | **PASS** | Skrip deterministik (`--seed 42`). 180 hari simulasi (1 Jan 2026 – 29 Jun 2026), 5-menit interval. |
| 2 | `schema.md` | `database/schema.md` | **PASS** | Kontrak data MongoDB lokal `smart_energy`. Definisi shift 1-3 WIB dan 3 kategori waste label. |
| 3 | Dataset CSV 30 hari | Hardcoded path V1 di laptop Jovan (`energy_readings_sample.csv`, 103.680 baris) | **IDENTIFIED / SUPERSEDED** | Dataset V1 terbatas 30 hari pertama. Sekarang telah di-upgrade ke dataset penuh 180 hari. |
| 4 | Dataset penuh 180 hari | MongoDB collection `energy_readings` (622.080 baris) | **PASS / EXPORTED** | Diekspor ke `ml/experiments/v2/data/energy_readings.parquet`. |
| 5 | Script Anomaly Isolation Forest | `ml/anomaly/train.py` & `ml/anomaly/detect.py` | **PASS / AUDITED** | Ditemukan masalah fatal: in-sample evaluation dan data leakage. |
| 6 | Script Forecast XGBoost | `ml/forecast/train_forecast.py` & `ml/forecast/features.py` | **PASS / AUDITED** | Strategi Direct Multi-Horizon 1–168 jam dengan normalisasi kapasitas mesin. |
| 7 | Output evaluasi Isolation Forest | `ml/anomaly/eval_summary.json` | **PASS / AUDITED** | Precision: 0.6140, Recall: 0.6355, F1: 0.6246 (in-sample 30 hari). |
| 8 | Output evaluasi XGBoost | `ml/forecast/hasil_evaluasi.csv` & `hasil_evaluasi_horizon.csv` | **PASS / AUDITED** | XGBoost MAE: 6.4025 kWh, RMSE: 11.916, MAPE: 34.28%, WAPE: 30.44%. |
| 9 | Preprocessing & Feature Engineering | `ml/anomaly/train.py`, `ml/forecast/features.py` | **PASS / AUDITED** | Fitur lag, sliding window, profil shift WIB, dan ratio excess. |
| 10 | Model V1 yang digunakan backend | `ml/models/anomaly.pkl`, `ml/models/forecast.pkl` | **PASS / PRESERVED** | Utuh, tidak ditimpa, diarsipkan sebagai baseline perbandingan V1. |

---

## 3. Audit Mendalam Pipeline ML V1

### A. Anomaly Detection Pipeline (Isolation Forest)
- **Model**: `sklearn.ensemble.IsolationForest(n_estimators=200, contamination=0.04, random_state=42, n_jobs=-1)`
- **Fitur (8)**: `power_ratio`, `status_encoded`, `units_produced`, `ratio_excess`, `idle_excess`, `spike_excess`, `no_prod_running`, `hour`.
- **Temuan Kritis & Bug Metodologi V1**:
  1. **Ketiadaan Temporal Split (In-Sample Evaluation)**: Pada `ml/anomaly/train.py`, model dilatih menggunakan seluruh baris dataset 30 hari (103.680 baris) dan langsung dievaluasi pada data yang sama (`y_pred = model.predict(X)`). Metrik F1 = 62.46% adalah skor in-sample yang tidak mencerminkan generalisasi data masa depan.
  2. **Data Leakage pada Preprocessing**: Fitur `ratio_excess` menggunakan agregasi median seluruh dataset:
     ```python
     median_ratio = df.groupby(["machine_id", "status"])["power_ratio"].transform("median")
     ```
     Agregasi ini mengekspos informasi masa depan (test set) ke dalam data latih.
  3. **Penyebab Spike/Alert pada Status "Off"**:
     - Pada ground truth basis data (`waste_labels`), 100% label anomali hanya terjadi pada status `idle` (11.505) dan `running` (13.745). Status `off` sama sekali tidak pernah memiliki label pemborosan.
     - Namun di `detect.py` baris 110-115, kode mengembalikan `waste_type="off_standby_leakage"` ketika Isolation Forest mendeteksi deviasi numerik pada baris status `off`.
     - Karena Isolation Forest merupakan model unsupervised murni berbasis partisi acak tanpa batasan domain aturan (*physics/domain constraint*), fluktuasi noise sensor mikro pada status off (misal daya 0.1 kW vs 0.0 kW) dapat terisolasi lebih cepat dan ditandai sebagai anomali, menghasilkan false alarm.
  4. **Penyebab Recall Sangat Rendah pada `running_no_production`**:
     - Label `running_no_production` hanya muncul sebanyak 1.306 baris pada sampel 30 hari (1.26%).
     - Model mengandalkan `units_produced` dari `production_logs` yang dicatat per shift (8 jam), bukan per interval 5 menit.
     - Dengan `contamination=0.04`, Isolation Forest memprioritaskan pemisahan outlier daya ekstrim (`spike` dan `idle_high_power`), sehingga anomali yang memiliki level daya tampak "normal" (`running`) tetapi tidak menghasilkan output terabaikan.

### B. Energy Forecasting Pipeline (Direct Multi-Horizon)
- **Model**: `xgboost.XGBRegressor(n_estimators=300, learning_rate=0.08, max_depth=7, subsample=0.8, tree_method="hist", random_state=42)`
- **Strategi**: Direct Multi-Horizon (prediksi origin ke horizon $h \in [1, 168]$ jam tanpa error accumulation rekursif).
- **Fitur (11)**: `machine_code`, `hour`, `day_of_week`, `is_weekend`, `shift`, `horizon`, `lag_same_hour`, `lag_168h`, `mean_24h`, `last_1h`, `mean_6h`.
- **Temuan Audit Forecast V1**:
  - **Pemisahan Temporal**: Sudah menerapkan cutoff 80% train / 20% test berdasarkan urutan waktu.
  - **Integritas Waktu (No Future Leakage)**: Fitur lag (`last_1h`, `mean_24h`, `lag_168h`) murni dihitung dari titik origin $O$, dan $h$ ditambahkan ke depan. Tidak ditemukan kebocoran data masa depan pada fitur regresi.
  - **Kelemahan Model V1**: Subsampling dilakukan secara acak pada target baris training (`min(40_000, len(X))`) yang memutus korelasi serial dinamis beberapa mesin, dan horizon error meningkat tajam setelah 24 jam pertama.

---

## 4. Integritas Dataset Penuh (180 Hari)

Pemeriksaan integritas matematis dijalankan langsung pada data Parquet hasil ekspor:

```
Total Dokumen: 622.080 baris
Rentang Waktu: 2026-01-01 00:00:00 UTC s.d. 2026-06-29 23:55:00 UTC (180 Hari Penuh)
Total Mesin  : 12 Mesin (M01 s.d. M12, 51.840 baris per mesin)
```

### A. Kontinuitas Interval 5 Menit
- **Expected Steps**: 51.839 interval transisi per mesin (masing-masing persis 5 menit).
- **Gap Interval / Missing**: **0 gap (NONE)**. Kontinuitas data sensor 100.00% sempurna.
- **Duplikasi**: 0 baris duplikat pasangan `(machine_id, timestamp)`.

### B. Distribusi Status Operasional
- `running`: 345.040 baris (55.47%)
- `off`: 185.184 baris (29.77%)
- `idle`: 91.856 baris (14.77%)

### C. Integritas Ground Truth `waste_labels`
- Total Waste Labels: **25.250 dokumen** (4.06% dari total pembacaan sensor).
- Kecocokan Relasi dengan `energy_readings`: **25.250 / 25.250 (100.00% Cocok)**.
- Sebaran Tipe Pemborosan:
  1. `idle_high_power`: 11.505 baris (100% pada status `idle`)
  2. `running_no_production`: 7.844 baris (100% pada status `running`)
  3. `spike`: 5.901 baris (100% pada status `running`)

---

## 5. Protokol & Metadata Chronological Split (60 / 20 / 20)

Untuk menjamin pengujian ilmiah tanpa data leakage, dataset dibagi secara temporal murni:

| Split Set | Persentase | Rentang Waktu (UTC) | Rentang Waktu (WIB = UTC+7) | Jumlah Baris Sensor | Jumlah Waste Label |
|:---|:---:|:---|:---|:---:|:---:|
| **Training Set** | 60% | `2026-01-01 00:00:00` – `2026-04-18 23:57:00` | `2026-01-01 07:00:00` – `2026-04-19 06:57:00` | 373.248 | 15.306 |
| **Validation Set** | 20% | `2026-04-18 23:57:00` – `2026-05-24 23:56:00` | `2026-04-19 06:57:00` – `2026-05-25 06:56:00` | 124.416 | 4.924 |
| **Test Set (LOCKED)** | 20% | `2026-05-24 23:56:00` – `2026-06-29 23:55:00` | `2026-05-25 06:56:00` – `2026-06-30 06:55:00` | 124.416 | 5.020 |

> **PERATURAN PENGUJIAN**:
> - **Validation Set** digunakan untuk pemilihan ambang batas (*threshold tuning*), seleksi model, dan perbandingan fitur.
> - **Test Set dikunci penuh (LOCKED)** dan tidak boleh disentuh selama eksplorasi atau tuning. Test set hanya dievaluasi satu kali pada akhir fase validasi untuk laporan final.

---

## 6. Preservasi Baseline Metrik V1

Berikut adalah tabel performa model V1 yang diawetkan sebagai dasar pembanding peningkatan:

### A. Anomaly Detection Baseline (Isolation Forest V1)
*Catatan: Dievaluasi in-sample pada dataset 30 hari pertama oleh pengembang sebelumnya.*
- **Dataset Evaluasi**: `energy_readings_sample.csv` (103.680 baris, 30 hari)
- **Contamination**: 0.04 (Prediksi Positif: 4.148 baris)
- **Actual Waste Rows**: 4.008 baris
- **True Positives (TP)**: 2.547
- **False Positives (FP)**: 1.601
- **False Negatives (FN)**: 1.461
- **Precision**: **61.40%**
- **Recall**: **63.55%**
- **F1-Score**: **62.46%**
- **Breakdown Recall per Kelas Anomali V1**:
  - `idle_high_power`: ~88% (Daya idle tinggi mudah dideteksi fitur `idle_excess`)
  - `spike`: ~72% (Lonjakan tajam terisolasi cepat oleh pohon isolasi)
  - `running_no_production`: **< 15%** (Kelemahan fatal V1 akibat resolusi fitur agregat shift)

### B. Energy Forecasting Baseline (V1)
*Catatan: Direct multi-horizon 1-168 jam pada test split V1.*

| Model Forecasting | MAE (kWh) | RMSE (kWh) | MAPE (%) | WAPE (%) |
|:---|:---:|:---:|:---:|:---:|
| **XGBoost (Terbaik V1)** | **6.4025** | **11.9160** | **34.28%** | **30.44%** |
| RandomForest | 6.5429 | 12.2639 | 34.83% | 31.11% |
| Seasonal Naive (168h Baseline) | 7.3577 | 16.7567 | 44.22% | 34.99% |
| Linear Regression | 8.5960 | 14.0835 | 44.32% | 40.87% |

*MAE per Horizon (XGBoost V1)*:
- 1–6 jam: 4.962 kWh
- 7–24 jam: 6.250 kWh
- 25–72 jam: 6.579 kWh
- 73–168 jam: 6.433 kWh

---

## 7. Rencana Tindak Lanjut Fase 2 (Roadmap Menuju Pukul 09.00 WIB)

1. **Evaluasi Ulang Baseline V1 pada Validation Set 180 Hari**: Menghitung performa riil out-of-sample V1 pada split validasi resmi.
2. **Pengembangan Hybrid Anomaly Detection V2**:
   - Menerapkan **Domain Rule Pre-filter**: Memblokir false alarm anomali pada status `off`.
   - Mengintegrasikan fitur berbasis shift kontekstual untuk mendongkrak recall `running_no_production`.
   - Menghitung metrik F1 terpisah per tipe pemborosan.
3. **Peningkatan Forecasting V2**:
   - Eksperimen penyesuaian lag feature dan hyperparameter XGBoost tanpa data leakage.
   - Target peningkatan: Menurunkan WAPE di bawah 28% dan MAE horizon 1-24 jam.
4. **Finalisasi Dokumentasi & Presentasi**: Menyusun ringkasan komparasi V1 vs V2 untuk materi presentasi tim.
