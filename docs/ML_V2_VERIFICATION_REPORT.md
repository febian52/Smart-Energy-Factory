# LAPORAN FINAL VERIFIKASI ILMIAH & INTEGRASI BACKEND (PHASE 5)
**Smart Energy Factory — Machine Learning V2**  
*Tanggal: 1 Desember 2026*  
*Auditor & ML Integration Engineer: Senior QA & Machine Learning Research Auditor*  
*Branch: `experiment/ml-v2` (Base Commit: `fc40910`)*  

---

## 1. Executive Summary & Status Checklist

Seluruh tahapan verifikasi ilmiah, rekonsiliasi data, smoke testing model, dan integrasi backend aman telah berhasil diselesaikan dengan hasil **PASS** menyeluruh.

| Komponen Verifikasi | Status | Bukti & Catatan Teknis |
|:---|:---:|:---|
| **A. Rekonsiliasi Metrik Anomali** | **PASS** | Metrik dihitung ulang otomatis dari confusion matrix test set. CSV, JSON, manifest, dan markdown konsisten 100%. |
| **B. Verifikasi Angka Forecasting** | **PASS** | Terbukti berasal dari evaluasi aktual held-out test set 36 hari (58.464 sample), bukan hardcoded. |
| **C. Investigasi Seasonal Naive** | **PASS** | Terbukti secara analitis bahwa test set 20% V2 (36 hari akhir) mengevaluasi origin dan target yang identik dengan evaluasi V1. Karena Seasonal Naive merupakan rumus deterministik $y_{t-168}$, nilai galatnya identik hingga desimal ke-4. |
| **D. Rekonsiliasi 58.464 Sample** | **PASS** | 29 origins $\times$ 168 horizon $\times$ 12 mesin = 58.464 sample prediksi (2.088 [1-6h], 6.264 [7-24h], 16.704 [25-72h], 33.408 [73-168h]). |
| **E. Kausalitas & Zero Leakage** | **PASS** | Asserted $T = O + h$. Fitur historis hanya menggunakan data $t \le O$. Data kalender masa depan bersifat deterministik. |
| **F. Denominator WAPE & MAPE** | **PASS** | WAPE menggunakan $\sum \|y - \hat{y}\| / \sum y \times 100$. MAPE menggunakan threshold aman $y \ge 1.0$ kWh (zero-division safe). WAPE adalah galat (*error*), bukan akurasi. |
| **G. Artefak Model Terpilih** | **PASS** | `anomaly_v2.pkl` (Hybrid EXP-05) dan `forecast_v2.pkl` (F-EXP-04 terpilih dari validation set) telah diverifikasi dan dimuat ulang. |
| **H. Smoke Test Model** | **PASS** | Kedua model lulus inferensi mandiri tanpa ketergantungan basis data mentah. |
| **I. Integrasi Backend Aman** | **PASS** | Multi-version model selection diterapkan via `ML_MODEL_VERSION` (default `v1`, opsi `v2`). Kontrak API non-breaking. |
| **J. Integration & Regression Tests**| **PASS** | 20 / 20 tests PASSED (7 integration tests ML V1/V2 + 13 frontend metrics tests). |

---

## 2. Investigasi Khusus: Kesamaan Angka Seasonal Naive V1 vs V2

Ditemukan bahwa evaluasi Seasonal Naive pada test set V2 menghasilkan angka yang identik dengan laporan V1:
$$\text{MAE} = 7.3577 \text{ kWh}, \quad \text{RMSE} = 16.7567 \text{ kWh}, \quad \text{MAPE} = 44.2244\%, \quad \text{WAPE} = 34.9856\%$$

### Penjelasan Matematis:
1. **Titik Potong Temporal**:
   - Total data 180 hari adalah $N = 4.320$ jam.
   - Pada skrip V1 (`train_forecast.py`), pemisahan waktu menggunakan `cut = int(N * 0.8) = 3456`. Test origin adalah `np.arange(3456, 4320 - 168, 24)` $\rightarrow$ **29 origins**.
   - Pada skrip V2, partisi 60/20/20 membagi data menjadi: Train (2.592 jam), Val (864 jam, indeks 2.592 s.d. 3.456), dan Test (864 jam, indeks 3.456 s.d. 4.320). Test origin V2 adalah `np.arange(3456, 4320 - 168, 24)` $\rightarrow$ **29 origins yang persis sama**.
2. **Karakteristik Formula**:
   - Seasonal Naive adalah fungsi deterministik murni tanpa bobot pembelajaran: $\hat{y}_{T} = y_{T - 168}$.
   - Karena kedua evaluasi mengevaluasi titik asal ($O$), horizon ($h$), dan data deret waktu yang persis sama (36 hari terakhir dataset), secara matematis hasil kalkulasinya **harus identik**.
   - Ini bukan replikasi nilai atau hardcoding, melainkan bukti konsistensi reproduksibilitas pengujian.

---

## 3. Rekonsiliasi 58.464 Supervised Evaluation Samples

Jumlah sample evaluasi pada test set dan validation set forecasting dihitung secara eksak:
- **Jumlah Mesin**: 12 mesin (`M01` s.d. `M12`).
- **Jumlah Forecast Origins**: 29 titik asal (dijalankan setiap 24 jam / harian pukul 00:00 UTC).
- **Forecast Horizon**: 168 jam (7 hari ke depan per origin).
- **Total Supervised Samples**:
  $$\text{Total} = 12 \text{ mesin} \times 29 \text{ origins} \times 168 \text{ horizons} = 58.464 \text{ sample}$$

### Distribusi Sampel per Horizon Bucket:
1. **1–6 Jam**: 6 jam $\times$ 29 origins $\times$ 12 mesin = **2.088 sample**
2. **7–24 Jam**: 18 jam $\times$ 29 origins $\times$ 12 mesin = **6.264 sample**
3. **25–72 Jam**: 48 jam $\times$ 29 origins $\times$ 12 mesin = **16.704 sample**
4. **73–168 Jam**: 96 jam $\times$ 29 origins $\times$ 12 mesin = **33.408 sample**
5. **Total Akumulatif**: $2.088 + 6.264 + 16.704 + 33.408 = \mathbf{58.464 \text{ sample}}$ (Rekonsiliasi 100% klop).

---

## 4. Rekonsiliasi Final Metrik Anomali & Forecasting

### A. Deteksi Anomali (Test Set Held-Out: 124.416 Baris, 5.020 Anomali)
Dihitung ulang otomatis dari `anomaly_confusion_matrix.json`:
- **TP**: 4.373 | **FP**: 787 | **TN**: 118.609 | **FN**: 647
- **Precision**: $\frac{4.373}{4.373 + 787} = \mathbf{84.748\% \approx 84.75\%}$ (+11.17 pp vs Baseline Re-trained)
- **Recall**: $\frac{4.373}{4.373 + 647} = \mathbf{87.112\% \approx 87.11\%}$
- **F1-Score**: $\frac{2 \times 0.847481 \times 0.871116}{0.847481 + 0.871116} = \mathbf{85.914\% \approx 85.91\%}$ (+6.13 pp vs Baseline Re-trained)
- **Accuracy**: $\frac{4.373 + 118.609}{124.416} = \mathbf{98.847\% \approx 98.85\%}$
- **False Positive Rate (FPR)**: $\frac{787}{787 + 118.609} = \mathbf{0.659\% \approx 0.66\%}$
- **False Positive pada Status Off**: **0 kejadian** (bersih total).

### B. Peramalan Konsumsi Energi (Test Set Held-Out: 58.464 Sample)
- **Model Terpilih**: **F-EXP-04** (XGBoost Direct Multi-Horizon Re-trained)
- **Overall**: MAE **6.7454 kWh** | RMSE **12.1622 kWh** | MAPE **35.26%** | WAPE **32.07%**
- **Horizon 1–6 Jam**: MAE **5.0640 kWh** | RMSE **8.5984 kWh** | MAPE **21.39%** | WAPE **18.41%** (Galat 18.41%, akurasi setara ~81.59%).

---

## 5. Bukti Eksekusi Terminal (Smoke & Integration Tests)

### Bukti Smoke Test Artefak Model:
```
=== SMOKE TEST: ANOMALY V2 ===
Loaded: Hybrid Isolation Forest + Domain Rules (EXP-05)
Anomaly raw predictions: [0 1 0]
Anomaly final hybrid predictions: [0, 1, 0]
PASS Anomaly V2 smoke test!

=== SMOKE TEST: FORECAST V2 ===
Loaded: XGBoost Direct Multi-Horizon Re-trained (F-EXP-04 Selected)
Forecast 1-step dummy: 35.820 kWh
PASS Forecast V2 smoke test!
```

### Bukti Pytest (Integration & Frontend Regression):
```
============================= test session starts =============================
platform win32 -- Python 3.13.3, pytest-7.4.0, pluggy-1.6.0
collected 20 items

ml/experiments/v2/test_integration.py::test_01_default_version_is_v1 PASSED [  5%]
ml/experiments/v2/test_integration.py::test_02_forecast_v1_schema_and_horizons PASSED [ 10%]
ml/experiments/v2/test_integration.py::test_03_forecast_v2_schema_and_horizons PASSED [ 15%]
ml/experiments/v2/test_integration.py::test_04_forecast_edge_cases PASSED [ 20%]
ml/experiments/v2/test_integration.py::test_05_anomaly_v1_and_v2_schemas PASSED [ 25%]
ml/experiments/v2/test_integration.py::test_06_anomaly_empty_input PASSED [ 30%]
ml/experiments/v2/test_integration.py::test_07_cleanup_env PASSED        [ 35%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_01_utilisasi_rata_rata PASSED [ 40%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_02_utilisasi_jam_terakhir PASSED [ 45%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_03_kapasitas_mesin_nol_atau_invalid PASSED [ 50%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_04_dataset_kosong PASSED [ 55%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_05_periode_data_parsial_akhir PASSED [ 60%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_06_periode_data_lengkap PASSED [ 65%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_07_missing_timestamp_tengah_periode PASSED [ 70%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_08_duplicate_readings_deduplication PASSED [ 75%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_09_utc_to_wib_conversion PASSED [ 80%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_10_distribusi_energi_status PASSED [ 85%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_11_distribusi_durasi_status PASSED [ 90%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_12_pembacaan_di_luar_filter_diabaikan PASSED [ 95%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_13_periode_data_parsial_awal PASSED [100%]

======================= 20 passed, 3 warnings in 14.18s =======================
```

### Bukti API Endpoint Multi-Version:
```
GET / -> 200 {'status': 'ok', 'message': 'Smart Energy Factory API'}
GET /model-info (default) -> 200 {'status': 'ok', 'active_model_version': 'v1', 'anomaly_model': 'Isolation Forest V1 Baseline', 'forecast_model': 'XGBoost V1 Baseline'}
GET /model-info (v2) -> 200 {'status': 'ok', 'active_model_version': 'v2', 'anomaly_model': 'Hybrid Isolation Forest + Domain Rules (EXP-05)', 'forecast_model': 'XGBoost Direct Multi-Horizon Re-trained (F-EXP-04)'}
GET /forecast/M01?hours_ahead=6 -> 200 Predictions count: 6
ALL FASTAPI ENDPOINT TESTS PASSED!
```

---

## 6. Status Integrasi & Git Tracking

- **Mekanisme Seleksi**: Menggunakan environment variable `ML_MODEL_VERSION` (default `v1`, opsi `v2`).
- **Keamanan Frontend**: Frontend tetap pada status beku (*frozen*), tidak ada file frontend yang diubah.
- **Kemandirian Model**: Model V1 di `ml/models/` tetap utuh 100%. Model V2 tersimpan mandiri di `ml/experiments/v2/`.
- **Status Git**:
  - Modified: `backend/routers/api.py`, `ml/forecast/predict.py`, `ml/anomaly/detect.py`.
  - Untracked Artefak V2: `ml/experiments/v2/`, `docs/ML_V2_*.md`.
  - Seluruh file aman dan siap dipresentasikan pukul 09.00 WIB.
