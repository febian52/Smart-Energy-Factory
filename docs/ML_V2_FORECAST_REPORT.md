# LAPORAN PENELITIAN & EVALUASI ENERGY FORECASTING V2
**Smart Energy Factory — Machine Learning Phase 4**  
*Tanggal: 1 Desember 2026*  
*Auditor & ML Engineer: Senior QA & Machine Learning Research Auditor*  
*Branch: `experiment/ml-v2`*  

---

## 1. Executive Summary

Eksperimen evaluasi ulang dan eksplorasi peningkatan model peramalan konsumsi energi (*Energy Forecasting*) multi-horizon (1–168 jam) telah selesai dilaksanakan menggunakan dataset penuh 180 hari dengan pemisahan temporal yang ketat tanpa kebocoran data (*data leakage*).

### Ringkasan Hasil Utama:
1. **Dataset & Protokol Waktu**:
   - Total observasi: **51.840 observasi machine-hour** (12 mesin $\times$ 4.320 jam / 180 hari penuh).
   - Pemisahan Waktu (*Half-open UTC*):
     - **Train [108 hari]**: `2026-01-01 00:00:00` s.d. `2026-04-18 23:00:00` (2.592 jam/mesin)
     - **Validation [36 hari]**: `2026-04-19 00:00:00` s.d. `2026-05-24 23:00:00` (864 jam/mesin)
     - **Test [36 hari - LOCKED]**: `2026-05-25 00:00:00` s.d. `2026-06-29 23:00:00` (864 jam/mesin)
   - Evaluasi menggunakan protokol *rolling-origin* harian (step 24 jam) yang identik untuk seluruh model pembanding, menghasilkan **58.464 sample prediksi** per model pada validation dan test set.
2. **Seleksi Model pada Validation Set**:
   - Model **F-EXP-04 (XGBoost V1 Baseline Re-trained)** mengungguli seluruh kandidat pada validation set dengan **WAPE terendah (29.39%)** dan **MAE 6.08 kWh**.
   - Model **F-EXP-05 (Improved XGBoost V2)** dengan fitur tambahan moving average dan volatilitas menghasilkan WAPE 31.40% (lebih tinggi +2.01 pp). Sesuai kaidah integritas ilmiah, **F-EXP-04 dipilih secara objektif** berdasarkan performa validasi, dan penurunan kandidat V2 dilaporkan apa adanya.
3. **Kinerja Final pada Held-Out Test Set**:
   - Model terpilih mencapai **MAE 6.75 kWh** dan **WAPE 32.07%** pada test set 36 hari penuh.
   - Pada horizon operasional jangka pendek (**1–6 jam**), model mencapai presisi tinggi dengan **MAE 5.06 kWh** dan **WAPE hanya 18.41%**.

---

## 2. Audit Kausalitas & Pencegahan Kebocoran Informasi (No Data Leakage)

Untuk menjamin keabsahan prediksi operasional di pabrik nyata, setiap sample $(O, h)$ didefinisikan dengan batas kausalitas yang ketat:
1. **Forecast Origin ($O$)**: Jam terakhir observasi sensor yang telah diketahui.
2. **Forecast Target ($T = O + h$)**: Jam yang diprediksi di masa depan, $h \in [1, 168]$ jam (1 jam hingga 7 hari).
3. **Fitur Historis**: Hanya memakai informasi pada $t \le O$:
   - `last_1h`: nilai konsumsi pada origin $O$.
   - `mean_6h`, `mean_24h`: rata-rata bergerak historis sebelum dan termasuk $O$.
   - `lag_same_hour`: nilai jam yang sama pada hari terakhir yang telah diketahui ($T - 24 \cdot \lceil h/24 \rceil \le O$).
   - `lag_168h`: nilai jam yang sama pada minggu sebelumnya ($T - 168$).
4. **Fitur Kalender Masa Depan**: Variabel deterministik seperti `hour` (WIB), `day_of_week` (WIB), `is_weekend`, dan `shift` pada target $T$ diperbolehkan secara sah karena kalender pabrik telah ditentukan di muka.
5. **Isolasi Preprocessing**: Normalisasi daya nominal (`rated_power_kw`) dan pemetaan mesin sepenuhnya independen dari nilai energi masa depan. Tidak ada sample masa depan yang bocor ke dalam data latih.

---

## 3. Hasil Eksperimen pada Validation Set (Model Selection)

Evaluasi komparasi 4 arsitektur peramalan pada Validation Set (58.464 target prediksi):

| Exp ID | Model Forecasting | MAE (kWh) | RMSE (kWh) | MAPE (%) | WAPE (%) | Train Time | Infer Time |
|:---|:---|:---:|:---:|:---:|:---:|:---:|:---:|
| **F-EXP-04** | **XGBoost V1 Baseline Re-trained** | **6.0825** | **11.3840** | **32.76%** | **29.39%** | 11.94s | 0.21s |
| F-EXP-05 | Improved XGBoost V2 (14 Fitur) | 6.4995 | 12.3032 | 34.35% | 31.40% | 11.68s | 0.19s |
| F-EXP-01 | Seasonal Naive (168h Baseline) | 7.3911 | 17.0498 | 43.84% | 35.71% | 0.00s | 0.0004s |
| F-EXP-02 | Linear Regression | 8.5298 | 14.1824 | 42.90% | 41.21% | 0.18s | 0.01s |

### Analisis Ilmiah Seleksi Model:
- **Mengapa F-EXP-05 tidak lebih baik dari F-EXP-04?**
  - Pada F-EXP-05 ditambahkan fitur `mean_168h` (rata-rata 7 hari), `std_24h` (volatilitas 24 jam), dan `lag_48h`.
  - Konsumsi energi mesin pabrik memiliki profil pulsa diskret yang sangat tajam antara jam shift aktif dan shift mati. Fitur `mean_168h` memberikan efek perataan (*smoothing*) berlebih yang membuat estimasi model cenderung konservatif, sehingga sedikit meningkatkan galat pada jam-jam pergantian shift.
  - Kombinasi 11 fitur V1 terbukti lebih efisien dan tangguh (*parsimonious model*).
- **Keputusan Seleksi**: Berdasarkan kaidah ilmiah murni pada validation set, **F-EXP-04 terpilih sebagai konfigurasi final**.

---

## 4. Evaluasi Final pada Held-Out Test Set (Locked)

Evaluasi final dijalankan satu kali pada Test Set (58.464 sample prediksi):

| Model Evaluasi | MAE (kWh) | RMSE (kWh) | MAPE (%) | WAPE (%) | Sample Evaluasi | Waktu Inferensi |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|
| **XGBoost Baseline (F-EXP-04 - Terpilih)** | **6.7454** | **12.1622** | **35.26%** | **32.07%** | 58.464 | 0.12s |
| Improved XGBoost V2 (F-EXP-05) | 7.2410 | 13.1649 | 37.28% | 34.43% | 58.464 | 0.17s |
| Seasonal Naive 168h (F-EXP-01) | 7.3577 | 16.7567 | 44.22% | 34.99% | 58.464 | 0.05s |
| *V1 Historis (Laporan Lama pada Sample 30d)* | *6.4025* | *11.9160* | *34.28%* | *30.44%* | *16.128* | *N/A* |

> **Catatan Perbandingan**:
> Metrik V1 historis (WAPE 30.44%) dievaluasi pada sampel 30 hari pertama (Januari), sedangkan evaluasi held-out V2 diuji pada periode musim yang berbeda (akhir Mei hingga akhir Juni, 36 hari penuh) yang mencakup pola hari libur nasional dan pergeseran tren musiman simulasi. F-EXP-04 tetap membuktikan keunggulan konsisten terhadap Seasonal Naive (-2.92 pp WAPE, -4.60 kWh RMSE).

---

## 5. Rincian Kinerja Per-Horizon & Per-Mesin (Test Set)

### A. Rincian Metrik Berdasarkan Horizon Prediksi (F-EXP-04)
*(Disimpan di `forecast_horizon_metrics.csv`)*

| Horizon Bucket | MAE (kWh) | RMSE (kWh) | MAPE (%) | WAPE (%) | Karakteristik Operasional |
|:---|:---:|:---:|:---:|:---:|:---|
| **1–6 Jam** | **5.0640** | **8.5984** | **21.39%** | **18.41%** | Sangat akurat untuk dispatching & penjadwalan shift harian. |
| **7–24 Jam** | **6.5673** | **11.8820** | **39.35%** | **34.81%** | Prediksi siklus harian pabrik (Shift 1, 2, 3). |
| **25–72 Jam** | **7.1172** | **12.7498** | **38.13%** | **33.98%** | Perencanaan operasional multi-hari / akhir pekan. |
| **73–168 Jam (7 Hari)** | **6.6979** | **12.1031** | **34.23%** | **31.78%** | Estimasi kebutuhan energi dan anggaran mingguan. |

### B. Rincian Metrik Per-Mesin (Top & Bottom Performer)
*(Disimpan di `forecast_machine_metrics.csv`)*

1. **Akurasi Tertinggi (Mesin Utilitas Beban Kontinu)**:
   - **M09 (Air Compressor)**: WAPE **18.41%**, MAE 13.14 kWh (Rated 90 kW).
   - **M08 (Cooling Pump)**: WAPE **20.67%**, MAE 2.36 kWh (Rated 15 kW).
   - **M07 (Chiller 1)**: WAPE **23.20%**, MAE 9.54 kWh (Rated 55 kW).
   *Pola beban utilitas yang stabil memungkinkan XGBoost menangkap fluktuasi dengan deviasi galat sangat rendah.*
2. **Tantangan Prediksi (Mesin Produksi Siklis / Batch)**:
   - **M02 (CNC Lathe 1)**: WAPE **50.26%**, MAE 6.08 kWh (Rated 30 kW).
   - **M03 (Conveyor A)**: WAPE **46.40%**, MAE 1.06 kWh (Rated 5.5 kW).
   *Mesin batch memiliki variasi downtime antar-part yang dinamis sehingga error per jam lebih berfluktuasi.*

---

## 6. Ringkasan Artefak Deliverables Forecasting V2

Seluruh artefak hasil komputasi telah disimpan di direktori `ml/experiments/v2/`:
1. `ml/experiments/v2/run_forecast_experiments.py` (Skrip reproducible)
2. `ml/experiments/v2/forecast_v2.pkl` (Artefak model XGBoost Direct Multi-Horizon)
3. `ml/experiments/v2/forecast_validation_results.csv`
4. `ml/experiments/v2/forecast_test_results.csv`
5. `ml/experiments/v2/forecast_horizon_metrics.csv`
6. `ml/experiments/v2/forecast_machine_metrics.csv`
7. `ml/experiments/v2/forecast_experiment_manifest.json`
