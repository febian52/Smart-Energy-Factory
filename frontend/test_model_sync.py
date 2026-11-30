"""
frontend/test_model_sync.py
===========================
Regression and verification test suite for ML Model Version Synchronization
between Backend and Frontend.
"""

import os
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

# Ensure root dir in pythonpath
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from frontend.api_client import get_model_info, get_forecast, get_waste_alerts, BASE_URL


def test_get_model_info_keys():
    """Verify get_model_info returns expected dictionary structure."""
    info = get_model_info()
    assert isinstance(info, dict)
    assert "active_model_version" in info
    assert "anomaly_model" in info
    assert "forecast_model" in info
    # Default backend runs v1 or v2
    assert info["active_model_version"] in ("v1", "v2", "unknown")


def test_get_model_info_offline_fallback():
    """Verify get_model_info returns safe 'unknown' fallback on network error."""
    with patch("requests.get", side_effect=Exception("Connection refused")):
        info = get_model_info()
        assert info["active_model_version"] == "unknown"
        assert info["anomaly_model"] == "Tidak diketahui"
        assert info["forecast_model"] == "Tidak diketahui"


def test_v2_forecast_evaluation_data_integrity():
    """Verify V2 held-out test evaluation CSV contents match expected scientific metrics."""
    import pandas as pd
    f_res_path = ROOT_DIR / "ml" / "experiments" / "v2" / "forecast_test_results.csv"
    assert f_res_path.exists(), f"File {f_res_path} must exist"
    
    df = pd.read_csv(f_res_path)
    f04 = df[df["experiment_id"] == "F-EXP-04"]
    assert len(f04) == 1, "F-EXP-04 must be present in forecast_test_results.csv"
    row = f04.iloc[0]
    
    # Expected metrics: MAE ~ 6.7454, RMSE ~ 12.1622, MAPE ~ 35.26%, WAPE ~ 32.07%
    assert abs(row["MAE"] - 6.7454) < 0.01
    assert abs(row["RMSE"] - 12.1622) < 0.01
    assert abs(row["MAPE_%"] - 35.26) < 0.1
    assert abs(row["WAPE_%"] - 32.07) < 0.1
    assert row["n_samples"] == 58464


def test_v2_anomaly_evaluation_data_integrity():
    """Verify V2 held-out test evaluation CSV contents match expected scientific metrics."""
    import pandas as pd
    a_res_path = ROOT_DIR / "ml" / "experiments" / "v2" / "anomaly_test_results.csv"
    assert a_res_path.exists(), f"File {a_res_path} must exist"
    
    df = pd.read_csv(a_res_path)
    exp05 = df[df["experiment_id"] == "EXP-05"]
    assert len(exp05) == 1, "EXP-05 must be present in anomaly_test_results.csv"
    row = exp05.iloc[0]
    
    # Expected metrics: Precision ~ 84.75%, Recall ~ 87.11%, F1 ~ 85.91%
    assert abs(row["precision"] - 0.8475) < 0.001
    assert abs(row["recall"] - 0.8711) < 0.001
    assert abs(row["f1"] - 0.8591) < 0.001
    assert row["tp"] == 4373
    assert row["fp"] == 787
    assert row["tn"] == 118609
    assert row["fn"] == 647
    assert (row["tp"] + row["fp"] + row["tn"] + row["fn"]) == 124416


def test_v2_anomaly_per_class_and_fp_off():
    """Verify false positive on off status is strictly 0 and recall by category."""
    import pandas as pd
    a_res_path = ROOT_DIR / "ml" / "experiments" / "v2" / "anomaly_test_results.csv"
    df = pd.read_csv(a_res_path)
    exp05 = df[df["experiment_id"] == "EXP-05"].iloc[0]
    
    assert exp05["fp_off"] == 0
    assert abs(exp05["recall_idle_high_power"] - 1.0) < 1e-5
    assert abs(exp05["recall_spike"] - 0.9659) < 0.01
    assert abs(exp05["recall_running_no_production"] - 0.5911) < 0.01


def test_model_version_cache_partition():
    """Verify passing model_version separates cache keys and stores version metadata."""
    # Test that get_forecast accepts model_version argument without error
    res_v1 = get_forecast("M01", hours=1, model_version="v1")
    assert isinstance(res_v1, dict)
    assert res_v1.get("model_version") == "v1"

    res_v2 = get_forecast("M01", hours=1, model_version="v2")
    assert isinstance(res_v2, dict)
    assert res_v2.get("model_version") == "v2"


def test_horizon_metrics_file_integrity():
    """Verify forecast_horizon_metrics.csv contains both F-EXP-01 and F-EXP-04 for all 4 buckets."""
    import pandas as pd
    f_hor_path = ROOT_DIR / "ml" / "experiments" / "v2" / "forecast_horizon_metrics.csv"
    assert f_hor_path.exists()
    
    df = pd.read_csv(f_hor_path)
    buckets = {"1-6 jam", "7-24 jam", "25-72 jam", "73-168 jam"}
    
    f01_buckets = set(df[df["experiment_id"] == "F-EXP-01"]["horizon_bucket"])
    f04_buckets = set(df[df["experiment_id"] == "F-EXP-04"]["horizon_bucket"])
    
    assert buckets.issubset(f01_buckets)
    assert buckets.issubset(f04_buckets)
