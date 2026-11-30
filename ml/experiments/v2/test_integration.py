"""
test_integration.py - Integration and Regression Testing untuk ML V1 dan V2.
Menguji model loader, contract API, edge cases, error handling, dan frontend compatibility.
"""
import os
import sys
import pytest
import pandas as pd
from datetime import datetime, timedelta

from ml.forecast.predict import forecast, get_active_model_version
from ml.anomaly.detect import detect_waste

def test_01_default_version_is_v1():
    os.environ.pop("ML_MODEL_VERSION", None)
    assert get_active_model_version() == "v1", "Default version should be v1"

def test_02_forecast_v1_schema_and_horizons():
    os.environ["ML_MODEL_VERSION"] = "v1"
    # Test horizon 1
    res1 = forecast("M01", hours_ahead=1)
    assert len(res1) == 1
    assert {"machine_id", "forecast_time", "predicted_kwh"}.issubset(res1[0].keys())
    assert res1[0]["machine_id"] == "M01"
    assert res1[0]["predicted_kwh"] >= 0.0

    # Test horizon 24
    res24 = forecast("M01", hours_ahead=24)
    assert len(res24) == 24

    # Test horizon 168 (max)
    res168 = forecast("M01", hours_ahead=168)
    assert len(res168) == 168

def test_03_forecast_v2_schema_and_horizons():
    os.environ["ML_MODEL_VERSION"] = "v2"
    assert get_active_model_version() == "v2"
    
    # Test horizon 24 on V2
    res24 = forecast("M01", hours_ahead=24)
    assert len(res24) == 24
    assert {"machine_id", "forecast_time", "predicted_kwh"}.issubset(res24[0].keys())
    assert res24[0]["predicted_kwh"] >= 0.0

def test_04_forecast_edge_cases():
    # Invalid machine
    with pytest.raises(ValueError, match="tidak dikenal"):
        forecast("M99_INVALID", hours_ahead=24)
        
    # Invalid hours ahead (> 168)
    with pytest.raises(ValueError, match="hours_ahead harus"):
        forecast("M01", hours_ahead=200)

    # Invalid hours ahead (<= 0)
    with pytest.raises(ValueError, match="hours_ahead harus"):
        forecast("M01", hours_ahead=0)

def test_05_anomaly_v1_and_v2_schemas():
    # Dummy data
    dummy_df = pd.DataFrame({
        "machine_id": ["M01", "M01", "M01"],
        "timestamp": ["2026-06-01T08:00:00Z", "2026-06-01T08:05:00Z", "2026-06-01T08:10:00Z"],
        "power_kw": [42.0, 15.0, 0.02],
        "rated_power_kw": [45.0, 45.0, 45.0],
        "status": ["running", "idle", "off"],
        "units_produced": [0, 0, 0],
        "energy_kwh": [3.5, 1.25, 0.001]
    })
    
    # Test V1
    os.environ["ML_MODEL_VERSION"] = "v1"
    res_v1 = detect_waste("M01", "2026-06-01T00:00:00Z", "2026-06-01T23:59:59Z", df=dummy_df)
    assert isinstance(res_v1, list)
    if len(res_v1) > 0:
        assert {"machine_id", "timestamp", "type", "severity", "note", "power_kw", "energy_kwh"}.issubset(res_v1[0].keys())

    # Test V2
    os.environ["ML_MODEL_VERSION"] = "v2"
    res_v2 = detect_waste("M01", "2026-06-01T00:00:00Z", "2026-06-01T23:59:59Z", df=dummy_df)
    assert isinstance(res_v2, list)
    if len(res_v2) > 0:
        assert {"machine_id", "timestamp", "type", "severity", "note", "power_kw", "energy_kwh"}.issubset(res_v2[0].keys())
        # Pastikan tidak ada alert pada status off di V2
        off_alerts = [a for a in res_v2 if a["type"] == "off_standby_leakage"]
        assert len(off_alerts) == 0, "V2 must not produce off_standby_leakage alerts"

def test_06_anomaly_empty_input():
    empty_df = pd.DataFrame()
    res = detect_waste("M01", "2026-06-01T00:00:00Z", "2026-06-01T23:59:59Z", df=empty_df)
    assert res == []

def test_07_cleanup_env():
    # Reset back to default v1
    os.environ.pop("ML_MODEL_VERSION", None)
    assert get_active_model_version() == "v1"
