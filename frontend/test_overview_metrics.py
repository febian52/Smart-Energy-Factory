"""
frontend/test_overview_metrics.py
=================================
Final Regression & Pre-Commit Unit Tests untuk metrik halaman Overview:
Menguji modul produksi `frontend.metrics` secara langsung untuk menjamin 100% test-to-production parity.

Daftar Pengujian Komprehensif:
1.  test_01_utilisasi_rata_rata: Rata-rata daya vs kapasitas
2.  test_02_utilisasi_jam_terakhir: Daya jam terakhir vs kapasitas
3.  test_03_kapasitas_mesin_nol_atau_invalid: Proteksi kapasitas <= 0 (bukan nol normal)
4.  test_04_dataset_kosong: Penanganan dataset kosong
5.  test_05_periode_data_parsial_akhir: Data terpotong di akhir rentang dataset simulasi V1
6.  test_06_periode_data_lengkap: Data lengkap 100%
7.  test_07_missing_timestamp_tengah_periode: Deteksi data hilang/gap di tengah pengamatan
8.  test_08_duplicate_readings_deduplication: Deduplikasi machine-timestamp
9.  test_09_utc_to_wib_conversion: Konversi zona waktu UTC ke WIB (+7 jam)
10. test_10_distribusi_energi_status: Porsi energi (kWh)
11. test_11_distribusi_durasi_status: Porsi durasi operasional (waktu)
12. test_12_pembacaan_di_luar_filter_diabaikan: Filter ketat rentang waktu pengamatan
13. test_13_periode_data_parsial_awal: Data dimulai terlambat di awal periode (starts late)
"""

import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import pandas as pd

# Import LANGSUNG dari modul produksi frontend.metrics (bukan implementasi duplikat)
from frontend.metrics import (
    compute_utilization,
    compute_data_coverage,
    compute_status_distribution,
)

WIB_TZ = ZoneInfo("Asia/Jakarta")
UTC_TZ = ZoneInfo("UTC")


class TestOverviewMetrics(unittest.TestCase):

    def test_01_utilisasi_rata_rata(self):
        """Skenario 1: Perhitungan utilisasi rata-rata periode tersedia (244.0 kW / 466 kW = 52.36%)."""
        avg_power = 244.0
        cur_power = 136.9
        total_rated_kw = 466.0

        res = compute_utilization(avg_power, cur_power, total_rated_kw)
        self.assertTrue(res["is_valid"])
        self.assertAlmostEqual(res["avg_utilisasi_pct"], 52.3605, places=2)

    def test_02_utilisasi_jam_terakhir(self):
        """Skenario 2: Perhitungan utilisasi jam terakhir tersedia (136.9 kW / 466 kW = 29.38%)."""
        avg_power = 244.0
        cur_power = 136.9
        total_rated_kw = 466.0

        res = compute_utilization(avg_power, cur_power, total_rated_kw)
        self.assertTrue(res["is_valid"])
        self.assertAlmostEqual(res["cur_utilisasi_pct"], 29.3777, places=2)
        # Menjamin kedua metrik tidak tertukar
        self.assertNotEqual(res["avg_utilisasi_pct"], res["cur_utilisasi_pct"])

    def test_03_kapasitas_mesin_nol_atau_invalid(self):
        """Skenario 3: Kapasitas nol/negatif tidak boleh ditampilkan sebagai nilai normal nol (0%), melainkan tidak valid."""
        res_zero = compute_utilization(244.0, 136.9, 0.0)
        self.assertFalse(res_zero["is_valid"])
        self.assertIsNone(res_zero["avg_utilisasi_pct"])
        self.assertIsNone(res_zero["cur_utilisasi_pct"])
        self.assertIn("tidak valid", res_zero["error_msg"])

        res_neg = compute_utilization(244.0, 136.9, -100.0)
        self.assertFalse(res_neg["is_valid"])
        self.assertIsNone(res_neg["avg_utilisasi_pct"])

    def test_04_dataset_kosong(self):
        """Skenario 4: Dataset kosong ditandai sebagai has_data=False dan status 'Tidak Ada Data'."""
        df_empty = pd.DataFrame()
        q_start = datetime(2026, 6, 24, 0, 0, tzinfo=WIB_TZ)
        q_end = datetime(2026, 6, 30, 23, 59, tzinfo=WIB_TZ)

        cov = compute_data_coverage(df_empty, q_start, q_end, n_machines_expected=12)
        self.assertFalse(cov["has_data"])
        self.assertEqual(cov["actual_unique"], 0)
        self.assertEqual(cov["coverage_pct"], 0.0)
        self.assertEqual(cov["total_missing"], cov["expected_readings"])
        self.assertEqual(cov["status_label"], "Tidak Ada Data")

        dist = compute_status_distribution(df_empty)
        self.assertFalse(dist["has_data"])
        self.assertEqual(dist["total_kwh"], 0.0)
        self.assertEqual(dist["total_readings"], 0)

    def test_05_periode_data_parsial_akhir(self):
        """Skenario 5: Periode data parsial (24-30 Juni 2026) terpotong di akhir rentang dataset simulasi V1."""
        q_start = datetime(2026, 6, 24, 0, 0, tzinfo=WIB_TZ)
        q_end = datetime(2026, 6, 30, 23, 59, tzinfo=WIB_TZ)

        readings_per_machine = 21744 // 12  # 1812 interval
        timestamps = [pd.Timestamp(q_start + timedelta(minutes=5 * i)) for i in range(readings_per_machine)]

        records = []
        for m_idx in range(1, 13):
            mid = f"M{m_idx:02d}"
            for ts in timestamps:
                records.append({
                    "machine_id": mid,
                    "timestamp_wib": ts,
                    "hour_wib": ts.floor("h"),
                    "energy_kwh": 1.5,
                    "status": "running",
                })
        df = pd.DataFrame(records)

        cov = compute_data_coverage(df, q_start, q_end, n_machines_expected=12)
        self.assertEqual(cov["expected_readings"], 24192)
        self.assertEqual(cov["actual_unique"], 21744)
        self.assertEqual(cov["total_missing"], 2448)
        self.assertAlmostEqual(cov["coverage_pct"], 89.88, places=2)
        self.assertEqual(cov["unique_obs_hours"], 151)
        self.assertTrue(cov["data_ends_early"])
        # Tidak ada data bolong di tengah rentang yang ada
        self.assertEqual(cov["missing_mid_period"], 0)
        # Seluruh kekurangan 2448 berada di luar rentang dataset historis
        self.assertEqual(cov["missing_outside_dataset"], 2448)

    def test_06_periode_data_lengkap(self):
        """Skenario 6: Periode data lengkap (100% coverage, 0 missing)."""
        dt_start = datetime(2026, 6, 1, 0, 0, tzinfo=WIB_TZ)
        dt_end = datetime(2026, 6, 1, 23, 59, tzinfo=WIB_TZ)
        timestamps = [pd.Timestamp(dt_start + timedelta(minutes=5 * i)) for i in range(288)]
        df = pd.DataFrame({
            "machine_id": ["M01"] * 288,
            "timestamp_wib": timestamps,
            "hour_wib": [ts.floor("h") for ts in timestamps],
            "energy_kwh": [1.0] * 288,
            "status": ["running"] * 288,
        })
        cov = compute_data_coverage(df, dt_start, dt_end, n_machines_expected=1)
        self.assertEqual(cov["expected_readings"], 288)
        self.assertEqual(cov["actual_unique"], 288)
        self.assertEqual(cov["total_missing"], 0)
        self.assertEqual(cov["coverage_pct"], 100.0)
        self.assertEqual(cov["status_label"], "Lengkap")

    def test_07_missing_timestamp_tengah_periode(self):
        """Skenario 7: Deteksi missing timestamp di tengah periode pengamatan (gap interval)."""
        dt_start = datetime(2026, 6, 1, 0, 0, tzinfo=WIB_TZ)
        dt_end = datetime(2026, 6, 1, 23, 59, tzinfo=WIB_TZ)
        all_ts = [pd.Timestamp(dt_start + timedelta(minutes=5 * i)) for i in range(288)]
        gap_ts = all_ts[:50] + all_ts[60:]  # 10 interval hilang di tengah
        df = pd.DataFrame({
            "machine_id": ["M01"] * 278,
            "timestamp_wib": gap_ts,
            "hour_wib": [ts.floor("h") for ts in gap_ts],
            "energy_kwh": [1.0] * 278,
            "status": ["running"] * 278,
        })
        cov = compute_data_coverage(df, dt_start, dt_end, n_machines_expected=1)
        self.assertEqual(cov["actual_unique"], 278)
        self.assertEqual(cov["total_missing"], 10)
        self.assertEqual(cov["missing_mid_period"], 10)
        self.assertEqual(cov["missing_outside_dataset"], 0)

    def test_08_duplicate_readings_deduplication(self):
        """Skenario 8: Duplikasi timestamp per mesin tidak menambah actual_unique atau coverage."""
        q_start = datetime(2026, 6, 24, 0, 0, tzinfo=WIB_TZ)
        q_end = datetime(2026, 6, 24, 23, 59, tzinfo=WIB_TZ)

        base_ts = pd.Timestamp(datetime(2026, 6, 24, 10, 0, tzinfo=WIB_TZ))
        df = pd.DataFrame({
            "machine_id": ["M01", "M01", "M01", "M01"],
            "timestamp_wib": [base_ts, base_ts, base_ts, base_ts],
            "hour_wib": [base_ts.floor("h")] * 4,
            "energy_kwh": [2.0, 2.0, 2.0, 2.0],
            "status": ["running"] * 4,
        })
        cov = compute_data_coverage(df, q_start, q_end, n_machines_expected=1)
        self.assertEqual(cov["actual_unique"], 1)

    def test_09_utc_to_wib_conversion(self):
        """Skenario 9: Konversi UTC ke WIB menambahkan tepat 7 jam dan menjaga integritas waktu."""
        utc_ts = pd.to_datetime(["2026-06-29 23:55:00"]).tz_localize("UTC")
        wib_ts = utc_ts.tz_convert("Asia/Jakarta")
        expected_wib = pd.Timestamp("2026-06-30 06:55:00", tz="Asia/Jakarta")
        self.assertEqual(wib_ts[0], expected_wib)
        self.assertEqual(wib_ts[0].hour, 6)
        self.assertEqual(wib_ts[0].minute, 55)

    def test_10_distribusi_energi_status(self):
        """Skenario 10: Distribusi porsi konsumsi energi (kWh) berbasis status."""
        records = [
            {"status": "running", "energy_kwh": 96.6},
            {"status": "idle", "energy_kwh": 3.3},
            {"status": "off", "energy_kwh": 0.1},
        ]
        df = pd.DataFrame(records)
        dist = compute_status_distribution(df)
        self.assertTrue(dist["has_data"])
        self.assertAlmostEqual(dist["energy_pct"]["running"], 96.6, places=1)
        self.assertAlmostEqual(dist["energy_pct"]["idle"], 3.3, places=1)
        self.assertAlmostEqual(dist["energy_pct"]["off"], 0.1, places=1)

    def test_11_distribusi_durasi_status(self):
        """Skenario 11: Distribusi porsi durasi operasional (readings count / waktu) terpisah dari energi."""
        records = (
            [{"status": "running", "energy_kwh": 10.0}] * 55 +
            [{"status": "idle", "energy_kwh": 1.0}] * 10 +
            [{"status": "off", "energy_kwh": 0.0}] * 35
        )
        df = pd.DataFrame(records)
        dist = compute_status_distribution(df)
        self.assertEqual(dist["time_pct"]["running"], 55.0)
        self.assertEqual(dist["time_pct"]["idle"], 10.0)
        self.assertEqual(dist["time_pct"]["off"], 35.0)
        self.assertNotEqual(dist["time_pct"]["running"], dist["energy_pct"]["running"])

    def test_12_pembacaan_di_luar_filter_diabaikan(self):
        """Skenario 12: Pembacaan dengan timestamp sebelum query_start atau setelah query_end diabaikan."""
        q_start = datetime(2026, 6, 24, 0, 0, tzinfo=WIB_TZ)
        q_end = datetime(2026, 6, 24, 23, 59, tzinfo=WIB_TZ)

        in_ts = pd.Timestamp(datetime(2026, 6, 24, 12, 0, tzinfo=WIB_TZ))
        before_ts = pd.Timestamp(datetime(2026, 6, 23, 12, 0, tzinfo=WIB_TZ))  # di luar filter
        after_ts = pd.Timestamp(datetime(2026, 6, 25, 12, 0, tzinfo=WIB_TZ))   # di luar filter

        df = pd.DataFrame({
            "machine_id": ["M01", "M01", "M01"],
            "timestamp_wib": [in_ts, before_ts, after_ts],
            "hour_wib": [in_ts.floor("h"), before_ts.floor("h"), after_ts.floor("h")],
            "energy_kwh": [1.0, 1.0, 1.0],
            "status": ["running", "running", "running"],
        })
        cov = compute_data_coverage(df, q_start, q_end, n_machines_expected=1)
        # Hanya 1 reading yang berada dalam rentang
        self.assertEqual(cov["actual_unique"], 1)

    def test_13_periode_data_parsial_awal(self):
        """Skenario 13: Data parsial di awal periode (data dimulai lebih lambat dari query_start)."""
        q_start = datetime(2026, 6, 24, 0, 0, tzinfo=WIB_TZ)
        q_end = datetime(2026, 6, 24, 23, 59, tzinfo=WIB_TZ)

        # Data baru mulai jam 12:00 WIB (terlambat 12 jam)
        late_start = datetime(2026, 6, 24, 12, 0, tzinfo=WIB_TZ)
        timestamps = [pd.Timestamp(late_start + timedelta(minutes=5 * i)) for i in range(144)]
        df = pd.DataFrame({
            "machine_id": ["M01"] * 144,
            "timestamp_wib": timestamps,
            "hour_wib": [ts.floor("h") for ts in timestamps],
            "energy_kwh": [1.0] * 144,
            "status": ["running"] * 144,
        })
        cov = compute_data_coverage(df, q_start, q_end, n_machines_expected=1)
        self.assertEqual(cov["expected_readings"], 288)
        self.assertEqual(cov["actual_unique"], 144)
        self.assertTrue(cov["data_starts_late"])
        self.assertFalse(cov["data_ends_early"])


if __name__ == "__main__":
    unittest.main()
