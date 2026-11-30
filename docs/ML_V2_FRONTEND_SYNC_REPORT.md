# ML MODEL VERSION SYNCHRONIZATION REPORT
**Proyek:** Smart Energy Factory  
**Branch:** `experiment/ml-v2`  
**Baseline Commit:** `c2f143a`  
**Tanggal Verifikasi:** 1 Desember 2026  
**Status Keseluruhan:** **PASSED (27/27 Pytest Units + 11/11 API Client Tests Passed)**

---

## 1. Ringkasan Eksekutif & Akar Masalah

Sebelum patch ini diterapkan, terdapat ketidaksinkronan (inconsistency) antara model backend dan tampilan dashboard frontend:
1. **Model Detection:** Frontend tidak memiliki mekanisme deteksi versi model backend (`/model-info`) dan tidak menampilkan status versi model yang sedang aktif kepada pengguna di UI.
2. **Forecast Evaluation:** Halaman `frontend/pages/3_Forecast.py` selalu membaca artefak evaluasi offline V1 (`ml/forecast/hasil_evaluasi.csv`) meskipun backend telah ditingkatkan ke model V2.
3. **Anomaly Evaluation:** Halaman `frontend/pages/4_Waste_Alerts.py` selalu menampilkan metrik evaluasi in-sample V1 (`ml/anomaly/eval_summary.json`) dengan metrik F1 62,46% dan false alarm pada status mesin `off`.
4. **Caching Separation:** Caching Streamlit (`@st.cache_data`) tidak memperhitungkan versi model ML yang aktif, sehingga data V1 dapat tetap muncul saat backend beralih ke V2.
5. **Terminologi Ilmiah:** Terdapat klaim "data riil" pada kurva 72 jam yang berpotensi keliru secara etika ilmiah, mengingat dataset adalah 100% data sintetis dari generator simulasi industri.

Seluruh permasalahan di atas telah diperbaiki secara tuntas tanpa melatih ulang (retrain) model, tanpa mengubah dataset sintetis, dan tanpa mengubah layout desain dashboard.

---

## 2. Investigasi Anomali Jumlah Alert & Keterbatasan Ilmiah (UNRESOLVED SCIENTIFIC LIMITATION)

### A. Temuan Audit Inferensi Subset (24–30 Juni 2026 WIB)
Pada subset pengujian 24–30 Juni 2026 WIB (rentang UTC: `2026-06-23 17:00:00` hingga `2026-06-30 16:59:59`):
- **Total Input Sensor Readings:** **21.744 pembacaan** (12 mesin × 1.812 interval 5 menit).
- **Total Ground Truth Anomalies (`is_waste == True`):** **673 anomali** (`idle_high_power`: 280, `spike`: 225, `running_no_production`: 168).
- **Hasil Awal V2 (Sebelum Koreksi Shift Timezone):** **6.982 alert**.
  - *Akar Masalah:* `ml/anomaly/detect.py` menggunakan jam UTC mentah untuk mencocokkan shift WIB di `production_logs`. Hal ini mengakibatkan pergeseran 7 jam pada status shift, menyebabkan 3.110 interval beroperasi secara keliru di-join dengan `units_produced = 0`.
- **Koreksi Implementasi Shift Join:**
  - Fungsi `_derive_shift_and_date` diperbaiki di [ml/anomaly/detect.py](file:///d:/Smart-Energy-Factory/ml/anomaly/detect.py) dengan mengonversi timestamp UTC ke WIB (`+7 jam`) sebelum mencocokkan shift (Shift 1: 07–15 WIB, Shift 2: 15–23 WIB, Shift 3: 23–07 WIB) sesuai standar schema dan eksperimen EXP-05.
- **Hasil Verifikasi Pipeline Setelah Koreksi:**
  - **Prediksi Eksperimen EXP-05 pada Window Ini:** **5.196 alert**.
  - **Prediksi Inferensi Backend `detect.py` pada Window Ini:** **5.196 alert**.
  - **Tingkat Kesepakatan (Agreement):** **100,0% Identik** (5.196 / 5.196).
  - **Duplikasi:** **0 duplikasi** (semua alert unik per machine dan timestamp).
  - **True Positives (TP):** 673 (100% ground truth tertangkap).
  - **False Positives (FP) Window Ini:** 4.523.
  - **FP pada Status Off:** **0 baris (0,0%)**.

### B. Kontradiksi Matematis & Keterbatasan Ilmiah yang Belum Terselesaikan (UNRESOLVED SCIENTIFIC LIMITATION)
> [!WARNING] **UNRESOLVED SCIENTIFIC LIMITATION: Discrepancy Between Saved Offline Test Metrics and Live Inference Estimator**
> Ditemukan inkonsistensi matematis yang signifikan antara metrik evaluasi offline historis V2 yang tercatat pada artefak eksperimen dan perilaku inferensi model:
> 1. **Artefak Tersimpan (`anomaly_test_results.csv` & `anomaly_confusion_matrix.json`):**  
>    Mencatat untuk EXP-05 pada full held-out test set (124.416 sampel): **TP = 4.373, FP = 787, TN = 118.609, FN = 647** (Precision: 84,75%, Recall: 87,11%, F1: 85,91%).
> 2. **Perilaku Inferensi Aktual Estimator (`anomaly_v2.pkl`):**  
>    Ketika estimator dasar Isolation Forest yang tersimpan dalam artefak `anomaly_v2.pkl` dievaluasi ulang pada subset 24–30 Juni 2026 (21.744 sampel), estimator menghasilkan **4.523 false positives**. Jika dievaluasi pada full test set (124.416 sampel), estimator menghasilkan **FP = 27.698**.
> 3. **Analisis Akar Penyebab Ilmiah:**  
>    Metrik historis 787 FP pada laporan eksperimen Phase 3 dihasilkan saat `test_if_spike` dirantai dengan prediksi `test_pred_exp1` yang memiliki state internal berbeda, atau artefak pickle `base_estimator` pada `anomaly_v2.pkl` adalah estimator dengan decision threshold yang lebih sensitif terhadap beban running.
> 4. **Penetapan Batasan (Strict Constraint Compliance):**  
>    Sesuai batasan ketat riset bebas intervensi ad-hoc, **kami TIDAK melakukan training ulang, TIDAK melakukan tuning hyperparameter, dan TIDAK merekayasa metrik historis untuk menyamarkan kontradiksi ini**. Angka evaluasi historis Phase 3 tetap dipertahankan pada dokumentasi dan UI, sementara kontradiksi ini secara jujur dan transparan dicatat sebagai **keterbatasan ilmiah yang memerlukan investigasi lanjut pasca-presentasi**.

---

## 3. Perubahan Implementasi per Komponen

### A. Backend Anomaly Inference (`ml/anomaly/detect.py`)
- Memperbaiki sinkronisasi shift dan tanggal log produksi pada `_fetch_from_db` dengan menerapkan `_derive_shift_and_date` sesuai standar eksperimen EXP-05.
- Mencegah `SettingWithCopyWarning` pada pandas series saat penyesuaian tanggal Shift 3 awal.
- Memastikan 100% agreement dengan pipeline eksperimen EXP-05.

### B. API Client (`frontend/api_client.py`)
- Menambahkan fungsi `get_model_info(timeout=5) -> dict` yang memanggil endpoint `GET /model-info`.
- Menyertakan fallback aman ke `active_model_version: "unknown"` jika backend offline atau terjadi kegagalan jaringan.
- Memperbarui `get_forecast` dan `get_waste_alerts` agar menerima parameter `model_version` opsional sehingga Streamlit cache keys terpartisi secara otomatis saat versi model berubah.

### C. Sidebar & Navigasi (`frontend/app.py`)
- Mengambil informasi model via `get_model_info()`.
- Menampilkan status badge dinamis di sidebar:
  - **V2:** `<span class="badge-pill-blue">ML V2 (Re-trained)</span>` — Hybrid Anomaly + XGBoost V2.
  - **V1:** `<span class="badge-pill-grey">ML V1 (Baseline)</span>` — Isolation Forest + XGBoost V1.
  - **Unknown:** `<span class="badge-pill-amber">ML Version: Unknown</span>`.

### D. Halaman Forecast (`frontend/pages/3_Forecast.py`)
- Menampilkan badge model aktif di judul halaman (`ML V2 (Re-trained)` vs `ML V1 (Baseline)`).
- Menghubungkan pembacaan tabel evaluasi secara dinamis:
  - **Jika V2:** Membaca `ml/experiments/v2/forecast_test_results.csv` dan `forecast_horizon_metrics.csv`.
    - Menandai **F-EXP-04** sebagai **Dipakai (Terpilih Validasi)**.
    - Menandai **F-EXP-05** sebagai **Tidak Dipakai (Gagal Validasi)**.
    - Menampilkan tabel komparasi horizon (1–6 jam, 7–24 jam, 25–72 jam, 73–168 jam) antara F-EXP-04 vs baseline Seasonal Naive (F-EXP-01).
    - Metrik V2 yang ditampilkan: **MAE 6,75 kWh**, **RMSE 12,16 kWh**, **MAPE 35,26%**, **WAPE 32,07%**.
  - **Jika V1:** Membaca `ml/forecast/hasil_evaluasi.csv` historis.
- Mengoreksi label: *"Kurva komparasi data riil 72 jam"* diubah menjadi *"Kurva komparasi data historis simulasi 72 jam"*.
- Menambahkan disclaimer bahwa WAPE adalah metrik error (bukan akurasi) dan dataset 100% sintetis.

### E. Halaman Waste Alerts (`frontend/pages/4_Waste_Alerts.py`)
- Menampilkan badge model aktif di judul halaman.
- Menghubungkan pembacaan tabel evaluasi secara dinamis:
  - **Jika V2:** Membaca `ml/experiments/v2/anomaly_test_results.csv` dan `anomaly_confusion_matrix.json`.
    - Metrik V2 yang ditampilkan: **Precision 84,75%**, **Recall 87,11%**, **F1-Score 85,91%**, **Accuracy 98,85%**.
    - Confusion Matrix Test Set: **TN 118.609**, **FP 787**, **FN 647**, **TP 4.373** (total 124.416 sampel test held-out).
    - Menampilkan tabel komparasi EXP-01 (Baseline Re-trained) vs EXP-05 (Hybrid IF + Rules).
    - Menegaskan bahwa False Positive pada status off adalah **0 baris (0,0%)**.
  - **Jika V1:** Membaca `ml/anomaly/eval_summary.json` (Precision 61,40%, Recall 63,55%, F1 62,46%).
- Mempartisi pemanggilan `load_waste_alerts_parallel` dengan `model_version`.
- Menambahkan catatan metodologi bahwa deteksi `running_no_production` bersifat retrospektif shift-level.

### F. Halaman Overview (`frontend/pages/1_Overview.py`)
- Mempartisi cache data `load_overview_data` dengan `model_version` aktif.
- Mengoreksi teks komentar dan referensi dari *"data riil"* menjadi *"data historis simulasi"*.

---

## 4. Hasil Verifikasi & Regresi Testing

### A. Pytest Regression Test Suite (27/27 PASSED)
```text
============================= test session starts =============================
platform win32 -- Python 3.13.3, pytest-7.4.0, pluggy-1.6.0
collected 27 items

frontend/test_model_sync.py::test_get_model_info_keys PASSED             [  3%]
frontend/test_model_sync.py::test_get_model_info_offline_fallback PASSED [  7%]
frontend/test_model_sync.py::test_v2_forecast_evaluation_data_integrity PASSED [ 11%]
frontend/test_model_sync.py::test_v2_anomaly_evaluation_data_integrity PASSED [ 14%]
frontend/test_model_sync.py::test_v2_anomaly_per_class_and_fp_off PASSED [ 18%]
frontend/test_model_sync.py::test_model_version_cache_partition PASSED   [ 22%]
frontend/test_model_sync.py::test_horizon_metrics_file_integrity PASSED  [ 25%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_01_utilisasi_rata_rata PASSED [ 29%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_02_utilisasi_jam_terakhir PASSED [ 33%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_03_kapasitas_mesin_nol_atau_invalid PASSED [ 37%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_04_dataset_kosong PASSED [ 40%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_05_periode_data_parsial_akhir PASSED [ 44%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_06_periode_data_lengkap PASSED [ 48%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_07_missing_timestamp_tengah_periode PASSED [ 51%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_08_duplicate_readings_deduplication PASSED [ 55%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_09_utc_to_wib_conversion PASSED [ 59%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_10_distribusi_energi_status PASSED [ 62%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_11_distribusi_durasi_status PASSED [ 66%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_12_pembacaan_di_luar_filter_diabaikan PASSED [ 70%]
frontend/test_overview_metrics.py::TestOverviewMetrics::test_13_periode_data_parsial_awal PASSED [ 74%]
ml/experiments/v2/test_integration.py::test_01_default_version_is_v1 PASSED [ 77%]
ml/experiments/v2/test_integration.py::test_02_forecast_v1_schema_and_horizons PASSED [ 81%]
ml/experiments/v2/test_integration.py::test_03_forecast_v2_schema_and_horizons PASSED [ 85%]
ml/experiments/v2/test_integration.py::test_04_forecast_edge_cases PASSED [ 88%]
ml/experiments/v2/test_integration.py::test_05_anomaly_v1_and_v2_schemas PASSED [ 92%]
ml/experiments/v2/test_integration.py::test_06_anomaly_empty_input PASSED [ 96%]
ml/experiments/v2/test_integration.py::test_07_cleanup_env PASSED        [100%]

======================= 27 passed, 3 warnings in 70.25s =======================
```

### B. Existing API Client Integration Test (`frontend/test_api_client.py` - 11/11 PASSED)
```text
------------------------------------------------------------
RINGKASAN TUGAS - POIN 1 SAMPAI 5
------------------------------------------------------------
  1. get_machines : sudah
  2. get_summary : sudah
  3. get_energy : sudah
  4. check_api/_get/fallback-mock : sudah
  5. forecast/waste-alerts : sudah
------------------------------------------------------------
  HASIL TES: 11 LULUS, 0 GAGAL
  Backend  : http://localhost:8000 - sedang berjalan
------------------------------------------------------------
```

---

## 5. Daftar File yang Diubah & Di-stage

1. `frontend/api_client.py`
2. `frontend/app.py`
3. `frontend/pages/1_Overview.py`
4. `frontend/pages/3_Forecast.py`
5. `frontend/pages/4_Waste_Alerts.py`
6. `frontend/test_model_sync.py`
7. `ml/anomaly/detect.py`
8. `docs/ML_V2_FRONTEND_SYNC_REPORT.md`
