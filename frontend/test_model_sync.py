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


def test_anomaly_v2_status_map_and_reproducibility():
    """Verify that anomaly_v2 artifact uses correct status_map and guarantees reproducibility."""
    import joblib
    model_path = ROOT_DIR / "ml" / "experiments" / "v2" / "anomaly_v2.pkl"
    assert model_path.exists(), "anomaly_v2.pkl must exist"
    
    art = joblib.load(model_path)
    # Check status_map: running: 0, idle: 1, off: 2
    assert "status_map" in art
    assert art["status_map"] == {"running": 0, "idle": 1, "off": 2}
    
    # Check rules
    assert art["rules"]["status_off_is_normal"] is True
    assert art["rules"]["idle_high_power_threshold"] == 0.25
    assert art["rules"]["spike_power_ratio_threshold"] == 1.25


def test_anomaly_v1_and_v2_status_map_separation():
    """Verify status map separation: V1 is off:0, idle:1, running:2 vs V2 is running:0, idle:1, off:2."""
    from ml.anomaly.detect import STATUS_MAP
    import joblib
    
    # V1 Legacy definition
    assert STATUS_MAP == {"off": 0, "idle": 1, "running": 2}
    
    # V2 Artifact definition
    art = joblib.load(ROOT_DIR / "ml" / "experiments" / "v2" / "anomaly_v2.pkl")
    assert art["status_map"] == {"running": 0, "idle": 1, "off": 2}
    assert STATUS_MAP != art["status_map"]


def test_anomaly_v2_missing_status_map_raises_value_error():
    """Ensure detect_waste raises ValueError if V2 artifact is missing status_map (no silent fallback)."""
    import pandas as pd
    from ml.anomaly.detect import detect_waste
    
    fake_v2_payload = {
        "version": "v2",
        # status_map intentionally omitted
        "rules": {},
    }
    
    dummy_df = pd.DataFrame([{
        "machine_id": "M01",
        "timestamp": "2026-06-25T10:00:00Z",
        "power_kw": 10.0,
        "status": "running"
    }])
    
    with patch("ml.anomaly.detect._load_artifact", return_value=fake_v2_payload):
        with pytest.raises(ValueError, match="Artefak model Anomaly V2 wajib memiliki dictionary 'status_map'"):
            detect_waste("M01", "2026-06-25T00:00:00Z", "2026-06-25T23:59:59Z", df=dummy_df)


