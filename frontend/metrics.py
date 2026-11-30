"""
frontend/metrics.py
===================
Modul kalkulasi produksi metrik operasional dan performa energi:
- Utilisasi daya (rata-rata periode tersedia vs jam terakhir tersedia)
- Audit cakupan data (expected, actual, missing mid-period vs di luar cakupan dataset, coverage %, durasi)
- Distribusi status operasional (porsi konsumsi energi kWh vs porsi durasi waktu)
"""

from datetime import datetime, timedelta
from typing import Any
import pandas as pd


def compute_utilization(
    avg_power: float,
    cur_power: float,
    total_rated_kw: float,
) -> dict[str, Any]:
    """
    Menghitung utilisasi daya pabrik:
    1. Rata-rata periode tersedia: avg_power / total_rated_kw * 100
    2. Jam terakhir tersedia: cur_power / total_rated_kw * 100

    Jika total_rated_kw <= 0 atau data tidak valid, nilai ditandai sebagai is_valid=False,
    bukan disajikan sebagai nilai nol normal yang menyesatkan.
    """
    if total_rated_kw is None or total_rated_kw <= 0:
        return {
            "is_valid": False,
            "avg_utilisasi_pct": None,
            "cur_utilisasi_pct": None,
            "avg_power": avg_power,
            "cur_power": cur_power,
            "total_rated_kw": total_rated_kw,
            "error_msg": "Kapasitas terpasang tidak valid (<= 0 kW)",
        }

    avg_pct = (avg_power / total_rated_kw * 100.0) if avg_power is not None else 0.0
    cur_pct = (cur_power / total_rated_kw * 100.0) if cur_power is not None else 0.0

    return {
        "is_valid": True,
        "avg_utilisasi_pct": round(avg_pct, 4),
        "cur_utilisasi_pct": round(cur_pct, 4),
        "avg_power": avg_power,
        "cur_power": cur_power,
        "total_rated_kw": total_rated_kw,
        "error_msg": None,
    }


def compute_data_coverage(
    df_readings: pd.DataFrame,
    query_start_wib: datetime,
    query_end_wib: datetime,
    n_machines_expected: int,
) -> dict[str, Any]:
    """
    Menghitung cakupan data (data coverage) dan membedakan:
    1. Pembacaan di luar cakupan dataset (data terpotong di batas awal/akhir dataset historis)
    2. Missing readings di tengah periode (gap timestamp di antara min dan max yang tercatat)
    """
    requested_days = (query_end_wib.date() - query_start_wib.date()).days + 1
    expected_readings = requested_days * 288 * n_machines_expected

    if df_readings is None or df_readings.empty:
        return {
            "has_data": False,
            "expected_readings": expected_readings,
            "actual_unique": 0,
            "total_missing": expected_readings,
            "missing_mid_period": 0,
            "missing_outside_dataset": expected_readings,
            "coverage_pct": 0.0,
            "unique_obs_hours": 0,
            "data_ends_early": False,
            "data_starts_late": False,
            "actual_min_wib": None,
            "actual_max_wib": None,
            "status_label": "Tidak Ada Data",
        }

    # Filter ketat hanya data dalam rentang pengamatan yang diminta (abaikan pembacaan di luar filter)
    if "timestamp_wib" in df_readings.columns:
        df_scoped = df_readings[
            (df_readings["timestamp_wib"] >= query_start_wib)
            & (df_readings["timestamp_wib"] <= query_end_wib)
        ]
    else:
        df_scoped = df_readings

    if df_scoped.empty:
        return {
            "has_data": False,
            "expected_readings": expected_readings,
            "actual_unique": 0,
            "total_missing": expected_readings,
            "missing_mid_period": 0,
            "missing_outside_dataset": expected_readings,
            "coverage_pct": 0.0,
            "unique_obs_hours": 0,
            "data_ends_early": False,
            "data_starts_late": False,
            "actual_min_wib": None,
            "actual_max_wib": None,
            "status_label": "Tidak Ada Data",
        }

    # Deduplikasi ketat berdasarkan pasangan (machine_id, timestamp_wib)
    df_unique = df_scoped.drop_duplicates(["machine_id", "timestamp_wib"])
    actual_unique = len(df_unique)
    n_machines_obs = int(df_unique["machine_id"].nunique())

    actual_min_wib = df_unique["timestamp_wib"].min()
    actual_max_wib = df_unique["timestamp_wib"].max()

    # Hitung span rentang waktu riil yang ada data
    span_intervals_per_machine = int(round((actual_max_wib - actual_min_wib).total_seconds() / 300)) + 1
    expected_in_span = span_intervals_per_machine * n_machines_obs

    # Gap di tengah periode: pembacaan yang hilang di antara actual_min dan actual_max
    missing_mid_period = max(0, expected_in_span - actual_unique)

    # Gap di luar cakupan dataset:
    start_diff_sec = max(0, (actual_min_wib - query_start_wib).total_seconds())
    missing_start = int(start_diff_sec // 300) * n_machines_obs if start_diff_sec > 300 else 0
    end_diff_sec = max(0, (query_end_wib - actual_max_wib).total_seconds())
    missing_end = int(end_diff_sec // 300) * n_machines_obs if end_diff_sec > 300 else 0

    missing_outside_dataset = missing_start + missing_end
    total_missing = max(0, expected_readings - actual_unique)

    coverage_pct = (actual_unique / expected_readings * 100.0) if expected_readings > 0 else 0.0
    unique_obs_hours = int(df_unique["hour_wib"].nunique()) if "hour_wib" in df_unique.columns else 0

    data_ends_early = actual_max_wib < (query_end_wib - timedelta(hours=1))
    data_starts_late = actual_min_wib > (query_start_wib + timedelta(hours=1))

    return {
        "has_data": True,
        "expected_readings": expected_readings,
        "actual_unique": actual_unique,
        "total_missing": total_missing,
        "missing_mid_period": missing_mid_period,
        "missing_outside_dataset": missing_outside_dataset,
        "coverage_pct": round(coverage_pct, 2),
        "unique_obs_hours": unique_obs_hours,
        "data_ends_early": data_ends_early,
        "data_starts_late": data_starts_late,
        "actual_min_wib": actual_min_wib,
        "actual_max_wib": actual_max_wib,
        "status_label": "Lengkap" if coverage_pct >= 99.9 else "Parsial",
    }


def compute_status_distribution(df_readings: pd.DataFrame) -> dict[str, Any]:
    """
    Menghitung distribusi status operasional mesin dengan memisahkan:
    1. Metrik A: Porsi Konsumsi Energi (basis kWh)
    2. Metrik B: Porsi Durasi Operasional (basis Waktu/Readings)
    """
    if df_readings is None or df_readings.empty:
        return {
            "has_data": False,
            "total_kwh": 0.0,
            "total_readings": 0,
            "energy_kwh": {"running": 0.0, "idle": 0.0, "off": 0.0},
            "energy_pct": {"running": 0.0, "idle": 0.0, "off": 0.0},
            "time_readings": {"running": 0, "idle": 0, "off": 0},
            "time_pct": {"running": 0.0, "idle": 0.0, "off": 0.0},
        }

    total_kwh = float(df_readings["energy_kwh"].sum())
    total_readings = len(df_readings)

    status_series = df_readings["status"].astype(str).str.lower()

    run_kwh = float(df_readings[status_series == "running"]["energy_kwh"].sum())
    idle_kwh = float(df_readings[status_series == "idle"]["energy_kwh"].sum())
    off_kwh = float(df_readings[status_series == "off"]["energy_kwh"].sum())

    tot_stat_kwh = total_kwh if total_kwh > 0 else (run_kwh + idle_kwh + off_kwh)
    pct_run_energy = (run_kwh / tot_stat_kwh * 100.0) if tot_stat_kwh > 0 else 0.0
    pct_idle_energy = (idle_kwh / tot_stat_kwh * 100.0) if tot_stat_kwh > 0 else 0.0
    pct_off_energy = (off_kwh / tot_stat_kwh * 100.0) if tot_stat_kwh > 0 else 0.0

    run_count = int((status_series == "running").sum())
    idle_count = int((status_series == "idle").sum())
    off_count = int((status_series == "off").sum())

    pct_run_time = (run_count / total_readings * 100.0) if total_readings > 0 else 0.0
    pct_idle_time = (idle_count / total_readings * 100.0) if total_readings > 0 else 0.0
    pct_off_time = (off_count / total_readings * 100.0) if total_readings > 0 else 0.0

    return {
        "has_data": True,
        "total_kwh": total_kwh,
        "total_readings": total_readings,
        "energy_kwh": {
            "running": run_kwh,
            "idle": idle_kwh,
            "off": off_kwh,
        },
        "energy_pct": {
            "running": round(pct_run_energy, 2),
            "idle": round(pct_idle_energy, 2),
            "off": round(pct_off_energy, 2),
        },
        "time_readings": {
            "running": run_count,
            "idle": idle_count,
            "off": off_count,
        },
        "time_pct": {
            "running": round(pct_run_time, 2),
            "idle": round(pct_idle_time, 2),
            "off": round(pct_off_time, 2),
        },
    }
