# LAPORAN EVALUASI & PENELITIAN HYBRID ANOMALY DETECTION V2
**Smart Energy Factory — Machine Learning Phase 2 & 3**  
*Tanggal: 1 Desember 2026*  
*Auditor & ML Engineer: Senior QA & Machine Learning Research Auditor*  
*Branch: `experiment/ml-v2`*  

---

## 1. Executive Summary

Eksperimen evaluasi ulang baseline dan pengembangan **Hybrid Anomaly Detection V2** telah berhasil diselesaikan dengan mematuhi protokol ilmiah tanpa *data leakage* menggunakan partisi temporal *half-open* `[Train: 60%, Val: 20%, Test: 20%]`.

### Ringkasan Pencapaian Utama:
1. **Koreksi Temporal Split**: Batas waktu half-open UTC diverifikasi dengan tepat (`Train`: 373.248 baris, `Val`: 124.416 baris, `Test`: 124.416 baris). Seluruh 12 mesin memiliki sebaran data waktu yang identik tanpa jeda (*zero gap*) dan tanpa tumpang tindih (*zero overlap*).
2. **Audit Kausalitas & Karakteristik Data**:
   - Terbukti secara empiris bahwa pada konfigurasi sensor saat ini, anomali `running_no_production` dideteksi secara **retrospektif di akhir shift kerja** melalui integrasi log produksi (`production_logs`), bukan secara real-time interval 5-menit.
   - Pada pengujian kausal murni interval 5-menit (EXP-04), recall `running_no_production` adalah **0.00%**, karena level konsumsi daya mesin berstatus `running` berada dalam rentang operasi normal, sehingga tanpa sensor hitung unit real-time pada mesin, kondisi ini belum dapat terisolasi pada skala 5-menit.
3. **Peningkatan Performa Model Terpilih (EXP-05 Hybrid vs. EXP-01 Baseline Re-trained)** pada Test Set:
   - **F1-Score**: Meningkat dari **79.78%** menjadi **85.91%** (+6.13 percentage points / pp).
   - **Precision**: Meningkat dari **73.58%** menjadi **84.75%** (+11.17 percentage points / pp).
   - **False Positive (Alarm Palsu)**: Berkurang drastis dari **1.570** menjadi **787** (penurunan sebesar **49.87%**).
   - **False Positive Rate (FPR)**: Turun dari **1.31%** ke **0.66%** (-0.65 pp).
   - **False Positives pada Status Off**: **0 kejadian** (bersih dari alarm palsu saat mesin mati).
   - **Kecepatan Inferensi**: Hanya membutuhkan **1.96 detik** untuk 124.416 titik sensor (~15.7 mikrodetik/baris).

---

## 2. Audit Kausalitas: Interval-Level vs. Shift-Level Detection

Dalam perancangan sistem deteksi anomali pabrik, transparansi ketersediaan data sangat krusial:

| Aspek | Causal Interval-Level Detection | Retrospective Shift-Level Detection |
|:---|:---|:---|
| **Ketersediaan Informasi** | Tersedia saat interval 5 menit berakhir (sensor power, voltage, status). | Tersedia di akhir shift kerja (8 jam) saat log output produksi shift dicatat. |
| **Fitur yang Digunakan** | `power_ratio`, `status_encoded`, `ratio_excess`, `idle_excess`, `spike_excess`. | Seluruh fitur kausal + `units_produced`, `no_prod_running`. |
| **Kemampuan Deteksi** | Mendeteksi `idle_high_power` (Recall 100%) dan `spike` (Recall 99.58%). | Mendeteksi ketiga tipe pemborosan termasuk `running_no_production` (Recall ~60%). |
| **Recall running_no_production** | **0.00%** (Belum terdeteksi pada resolusi 5 menit tanpa sensor produk). | **59.11% – 60.20%**. |
| **Klasifikasi Dashboard** | Real-Time Operational Monitoring. | End-of-Shift Energy Waste Auditing. |

> **Catatan Kausalitas**:
> Hybrid V2 memiliki komponen *retrospective shift-level detection* untuk kategori `running_no_production`, sehingga tidak diklaim sebagai sistem yang sepenuhnya *real-time*. Pada arsitektur masa depan pabrik nyata, jika dipasang sensor hitungan unit per 5 menit (misalnya optical/inductive counter pada konveyor), deteksi ini dapat diangkat menjadi kausal interval penuh.

---

## 3. Hasil Eksperimen pada Validation Set (Model Selection)

Evaluasi 5 model kandidat dijalankan pada Validation Set yang sama (124.416 baris, 4.924 anomali) **sebelum** membuka test set:

| Exp ID | Nama Model | Precision | Recall | F1-Score | Accuracy | FPR | FP Off | Recall Idle | Recall Spike | Recall No Prod | Train Time | Infer Time |
|:---|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **EXP-05** | **Hybrid IF + Domain Rules** | **92.79%** | **88.30%** | **90.49%** | **99.27%** | **0.28%** | **0** | **100.0%** | **95.33%** | **60.20%** | 9.27s | 2.12s |
| EXP-03 | Contextual Rule-Only | 100.00% | 75.51% | 86.04% | 99.03% | 0.00% | 0 | 100.0% | 41.80% | 60.20% | 0.00s | 0.04s |
| EXP-01 | IF Baseline Re-trained | 79.52% | 88.30% | 83.68% | 98.64% | 0.94% | 0 | 100.0% | 95.33% | 60.20% | 9.27s | 2.09s |
| EXP-02 | IF + Domain Filter Off | 79.52% | 88.30% | 83.68% | 98.64% | 0.94% | 0 | 100.0% | 95.33% | 60.20% | 9.27s | 2.09s |
| EXP-04 | Causal IF (Interval-Level) | 71.77% | 73.31% | 72.53% | 97.80% | 1.19% | 0 | 100.0% | 99.58% | 0.00% | 8.83s | 1.93s |

### Catatan Khusus Hasil Validasi:
1. **EXP-01 dan EXP-02 menghasilkan metrik identik**:
   - Pada EXP-01 (baseline yang dilatih ulang pada 60% train), parameter median baseline status `off` yang dipelajari murni dari data latih bernilai sangat rendah (~0.002 rated).
   - Akibatnya, pada validation set, model baseline tidak menandai satu pun baris berstatus `off` sebagai anomali (`FP_off = 0`). Oleh karena itu, penambahan domain filter eksplisit `status == 'off' -> 0` pada EXP-02 tidak mengubah baris prediksi mana pun dan menghasilkan metrik yang sama persis.
2. **EXP-03 (Contextual Rule-Only)**:
   - Mencapai presisi 100% tanpa alarm palsu, tetapi recall spike rendah (41.80%) karena *hard threshold* (`power_ratio >= 1.25`) melewatkan lonjakan deviasi dinamis berskala sedang (1.15x – 1.24x).
3. **EXP-05 (Hybrid IF + Domain Rules)**:
   - Terpilih sebagai konfigurasi final berdasarkan performa validasi tertinggi (F1: 90.49%), memadukan rule deterministik untuk idle dan shift produksi dengan Isolation Forest untuk menangkap lonjakan dinamis.
   - **Integritas Aturan**: Aturan hybrid ini dibangun murni menggunakan batasan fisik mesin (`power_ratio >= 0.25` saat idle, `units_produced == 0` saat running), **bukan** membocorkan kolom ground truth `is_waste` atau `waste_type`.

---

## 4. Evaluasi Final pada Held-Out Test Set (One-Time Evaluation)

Setelah konfigurasi model dan threshold dikunci secara final pada tahap validasi, evaluasi held-out dijalankan satu kali pada Test Set (124.416 baris, 5.020 anomali aktual):

| Metrik Evaluasi | V1 Historis (Jurnal Asli) | Baseline Re-trained (EXP-01) | Hybrid Selected (EXP-05) | Selisih (V2 vs Baseline Re-trained) |
|:---|:---:|:---:|:---:|:---:|
| **Metodologi Partisi** | Tanpa Split (In-sample 30d) | Chronological Split | Chronological Split | Evaluasi Held-Out Murni |
| **Dataset Evaluasi** | 103.680 baris | 124.416 baris (Test Set) | 124.416 baris (Test Set) | 124.416 baris (Test Set) |
| **Precision** | 61.40% | 73.58% | **84.75%** | **+11.17 percentage points** |
| **Recall** | 63.55% | 87.11% | **87.11%** | Konsisten Tinggi |
| **F1-Score** | 62.46% | 79.78% | **85.91%** | **+6.13 percentage points** |
| **Accuracy** | 97.05% | 98.22% | **98.85%** | **+0.63 percentage points** |
| **False Positive Rate (FPR)** | 1.61% | 1.31% | **0.66%** | **-0.65 percentage points** |
| **Jumlah False Positive (FP)**| 1.601 | 1.570 | **787** | **Berkurang 783 alarm (-49.87%)**|
| **True Positives (TP)** | 2.547 | 4.373 | **4.373** | Identik |
| **False Negatives (FN)** | 1.461 | 647 | **647** | Identik |
| **True Negatives (TN)** | 98.071 | 117.826 | **118.609** | Bertambah 783 |
| **Recall: idle_high_power** | 100.00% | 100.00% | **100.00%** | Sempurna |
| **Recall: spike** | 82.72% | 96.59% | **96.59%** | Sangat Tinggi (+13.87 pp vs V1) |
| **Recall: running_no_prod** | 1.38% | 59.11% | **59.11%** | Meningkat tajam (+57.73 pp vs V1) |
| **False Positives Status Off**| Ada (Spike Off) | 0 | **0** | **0 alarm palsu** |
| **Waktu Inferensi (124k baris)**| N/A | 1.90 detik | **1.96 detik** | ~15.7 $\mu$s / baris |

### Rekonsiliasi Perhitungan Otomatis Metrik Test Set:
Dari matriks konfusi EXP-05 pada Test Set:
$$\text{Precision} = \frac{TP}{TP + FP} = \frac{4.373}{4.373 + 787} = \frac{4.373}{5.160} = 84,748\% \approx 84,75\%$$
$$\text{Recall} = \frac{TP}{TP + FN} = \frac{4.373}{4.373 + 647} = \frac{4.373}{5.020} = 87,112\% \approx 87,11\%$$
$$\text{F1-Score} = \frac{2 \times \text{Precision} \times \text{Recall}}{\text{Precision} + \text{Recall}} = \frac{2 \times 0.847481 \times 0.871116}{0.847481 + 0.871116} = 85,914\% \approx 85,91\%$$
$$\text{Accuracy} = \frac{TP + TN}{\text{Total}} = \frac{4.373 + 118.609}{124.416} = \frac{122.982}{124.416} = 98,847\% \approx 98,85\%$$
$$\text{FPR} = \frac{FP}{FP + TN} = \frac{787}{787 + 118.609} = \frac{787}{119.396} = 0,659\% \approx 0,66\%$$

---

## 5. Verifikasi Integritas & Ketersediaan Model

1. **Loadability Test**: Model [anomaly_v2.pkl](file:///d:/Smart-Energy-Factory/ml/experiments/v2/anomaly_v2.pkl) telah diuji berhasil dimuat ulang dengan `joblib.load()`.
2. **Kemandirian Preprocessing**: Seluruh parameter yang dipelajari (`train_medians`, `global_train_median`, `status_map`, `rules`) tersimpan di dalam berkas payload tanpa memerlukan akses basis data mentah saat inferensi.
3. **Reproducibility**: Skrip [run_experiments.py](file:///d:/Smart-Energy-Factory/ml/experiments/v2/run_experiments.py) dapat dieksekusi secara mandiri dan menghasilkan angka metrik yang persis sama.
