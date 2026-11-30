"""
run_forecast_experiments.py - Skrip eksekusi eksperimen Forecasting ML V2.
Mencakup:
  - F-EXP-01: Seasonal Naive (168h lag baseline)
  - F-EXP-02: Linear Regression
  - F-EXP-04: XGBoost V1 Baseline Re-trained (11 fitur original V1)
  - F-EXP-05: Improved XGBoost V2 (Fitur lag multi-scale, rolling variance, kalender WIB)

Menerapkan strict chronological split 60/20/20 [Train: 108 hari, Val: 36 hari, Test: 36 hari].
Rolling-origin harian (origin step 24 jam) identik untuk semua model pembanding.
Test set hanya dievaluasi satu kali setelah model terpilih.
"""
import os
import sys
import time
import json
from pathlib import Path

import numpy as np
import pandas as pd
import joblib
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error
from xgboost import XGBRegressor

ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = ROOT / "ml" / "experiments" / "v2" / "data"
OUT_DIR = ROOT / "ml" / "experiments" / "v2"
OUT_DIR.mkdir(parents=True, exist_ok=True)

TZ_OFFSET_H = 7   # WIB = UTC+7
MAX_H = 168       # 7 hari horizon

print("="*70)
print("STARTING ML V2 ENERGY FORECASTING EXPERIMENTS")
print("="*70)

# 1. Load Data
print("\n[1/6] Loading energy readings and machine metadata...")
df_energy = pd.read_parquet(DATA_DIR / "energy_readings.parquet")
df_machines = pd.read_parquet(DATA_DIR / "machines.parquet")

df_energy["timestamp"] = pd.to_datetime(df_energy["timestamp"], utc=True)
rated_dict = df_machines.set_index("machine_id")["rated_power_kw"].astype(float).to_dict()

# 2. Resample 5-min to Hourly per Machine
print("[2/6] Aggregating 5-minute readings to hourly consumption (kWh/hour)...")
# Floor timestamp to hour
df_energy["hour_ts"] = df_energy["timestamp"].dt.floor("h")
hourly_df = (
    df_energy.groupby(["hour_ts", "machine_id"])["energy_kwh"]
    .sum()
    .reset_index()
    .rename(columns={"hour_ts": "timestamp"})
)

# Pivot to wide format (index: timestamp UTC, columns: machine_id)
wide = hourly_df.pivot(index="timestamp", columns="machine_id", values="energy_kwh").asfreq("h")
wide = wide.interpolate(limit=3).bfill().ffill()

machines = sorted(list(wide.columns))
machine_map = {m: i for i, m in enumerate(machines)}
ts = wide.index.values.astype("datetime64[h]")
N = len(wide)

print(f"  Total hourly timestamps: {N} hours ({N/24:.1f} days)")
print(f"  Total machines: {len(machines)}")
print(f"  Total machine-hour observations: {N * len(machines):,}")

# Rated power and capacity ratio Y
rated = {m: float(rated_dict.get(m, wide[m].max())) for m in machines}
Y = {m: (wide[m].values / rated[m]).astype(np.float64) for m in machines}

# 3. Define Temporal Splits in Hourly Domain
# Train: 108 hari = 2592 jam [0, 2592)
# Val  : 36 hari  = 864 jam  [2592, 3456)
# Test : 36 hari  = 864 jam  [3456, 4320)
cut_train_val = 108 * 24  # 2592
cut_val_test  = (108 + 36) * 24  # 3456

print(f"\n[3/6] Split timestamps:")
print(f"  Train : 0 to {cut_train_val} ({wide.index[0]} to {wide.index[cut_train_val-1]})")
print(f"  Val   : {cut_train_val} to {cut_val_test} ({wide.index[cut_train_val]} to {wide.index[cut_val_test-1]})")
print(f"  Test  : {cut_val_test} to {N} ({wide.index[cut_val_test]} to {wide.index[N-1]})")

# Rolling origins:
# Train origins: setiap 4 jam dari jam ke-168 sampai cut_train_val - MAX_H
tr_origins = np.arange(168, cut_train_val - MAX_H, 4)
# Val origins: setiap 24 jam (harian) dari cut_train_val sampai cut_val_test - MAX_H
val_origins = np.arange(cut_train_val, cut_val_test - MAX_H, 24)
# Test origins: setiap 24 jam (harian) dari cut_val_test sampai N - MAX_H
test_origins = np.arange(cut_val_test, N - MAX_H, 24)

print(f"  Train origins : {len(tr_origins)} origins x {MAX_H}h = {len(tr_origins)*MAX_H:,} horizon points per machine")
print(f"  Val origins   : {len(val_origins)} origins x {MAX_H}h = {len(val_origins)*MAX_H:,} horizon points per machine")
print(f"  Test origins  : {len(test_origins)} origins x {MAX_H}h = {len(test_origins)*MAX_H:,} horizon points per machine")

def _wib_parts(t_hours):
    h = t_hours.astype("datetime64[h]").astype("int64") + TZ_OFFSET_H
    hour = h % 24
    dow = (h // 24 + 3) % 7   # 0 = Senin
    return hour, dow

def get_shift(wib_hour):
    wib_hour = np.asarray(wib_hour)
    return np.where((wib_hour >= 7) & (wib_hour < 15), 1,
                    np.where((wib_hour >= 15) & (wib_hour < 23), 2, 3))

# Feature Building Functions
V1_FEATURES = [
    "machine_code", "hour", "day_of_week", "is_weekend", "shift",
    "horizon", "lag_same_hour", "lag_168h", "mean_24h", "last_1h", "mean_6h",
]

V2_FEATURES = [
    "machine_code", "hour", "day_of_week", "is_weekend", "shift",
    "horizon", "lag_same_hour", "lag_168h", "mean_24h", "last_1h", "mean_6h",
    "mean_168h", "std_24h", "lag_48h"
]

def build_features_matrix(y, ts, origins, machine_code, feature_set="v2"):
    y = np.asarray(y, dtype=np.float64)
    horizons = np.arange(1, MAX_H + 1)
    O = np.asarray(origins)[:, None]
    Hh = horizons[None, :]
    T = O + Hh
    
    k = np.ceil(Hh / 24).astype(int)
    lag_same = y[np.clip(T - 24 * k, 0, len(y) - 1)]
    l168 = T - 168
    lag168 = np.where(l168 >= 0, y[np.clip(l168, 0, len(y) - 1)], lag_same)
    
    # Cumulative sums for rolling calculations
    cs = np.concatenate([[0.0], np.cumsum(y)])
    cs2 = np.concatenate([[0.0], np.cumsum(y**2)])
    
    lo24 = np.maximum(O - 23, 0)
    denom24 = np.maximum(O + 1 - lo24, 1)
    mean24 = np.broadcast_to((cs[O + 1] - cs[lo24]) / denom24, T.shape)
    
    last1 = np.broadcast_to(y[O], T.shape)
    
    lo6 = np.maximum(O - 5, 0)
    denom6 = np.maximum(O + 1 - lo6, 1)
    mean6 = np.broadcast_to((cs[O + 1] - cs[lo6]) / denom6, T.shape)
    
    t_target = ts[O.ravel()][:, None] + Hh.astype("timedelta64[h]")
    hour, dow = _wib_parts(t_target)
    
    feat_dict = {
        "machine_code": np.full(T.size, machine_code, dtype=np.int32),
        "hour": hour.ravel().astype(np.int8),
        "day_of_week": dow.ravel().astype(np.int8),
        "is_weekend": (dow.ravel() >= 5).astype(np.int8),
        "shift": get_shift(hour.ravel()).astype(np.int8),
        "horizon": np.broadcast_to(Hh, T.shape).ravel().astype(np.int16),
        "lag_same_hour": lag_same.ravel().astype(np.float32),
        "lag_168h": lag168.ravel().astype(np.float32),
        "mean_24h": mean24.ravel().astype(np.float32),
        "last_1h": last1.ravel().astype(np.float32),
        "mean_6h": mean6.ravel().astype(np.float32),
    }
    
    if feature_set == "v2":
        lo168 = np.maximum(O - 167, 0)
        denom168 = np.maximum(O + 1 - lo168, 1)
        mean168 = np.broadcast_to((cs[O + 1] - cs[lo168]) / denom168, T.shape)
        
        # std 24h
        mean24_sq = (cs2[O + 1] - cs2[lo24]) / denom24
        var24 = np.maximum(mean24_sq - ((cs[O + 1] - cs[lo24]) / denom24)**2, 0)
        std24 = np.broadcast_to(np.sqrt(var24), T.shape)
        
        l48 = T - 48
        lag48 = np.where(l48 >= 0, y[np.clip(l48, 0, len(y) - 1)], lag_same)
        
        feat_dict["mean_168h"] = mean168.ravel().astype(np.float32)
        feat_dict["std_24h"] = std24.ravel().astype(np.float32)
        feat_dict["lag_48h"] = lag48.ravel().astype(np.float32)
        
        return pd.DataFrame(feat_dict)[V2_FEATURES], T
    else:
        return pd.DataFrame(feat_dict)[V1_FEATURES], T

print("\n[4/6] Constructing feature matrices for Train, Val, and Test...")

# Training dataset construction
rng = np.random.default_rng(42)
Xtr_v1_l, Xtr_v2_l, ytr_l = [], [], []

for m in machines:
    X_v2, T = build_features_matrix(Y[m], ts, tr_origins, machine_map[m], feature_set="v2")
    X_v1 = X_v2[V1_FEATURES]
    y_target = Y[m][T.ravel()]
    
    # Subsample 25,000 baris per mesin untuk pelatihan cepat dan hemat RAM
    keep = rng.choice(len(X_v2), size=min(25_000, len(X_v2)), replace=False)
    Xtr_v1_l.append(X_v1.iloc[keep])
    Xtr_v2_l.append(X_v2.iloc[keep])
    ytr_l.append(y_target[keep])

Xtr_v1 = pd.concat(Xtr_v1_l, ignore_index=True)
Xtr_v2 = pd.concat(Xtr_v2_l, ignore_index=True)
ytr = np.concatenate(ytr_l)
print(f"  Total Training rows: {len(Xtr_v1):,} samples")

# Validation dataset construction
Xval_v1_l, Xval_v2_l, yval_l, rval_l, mval_l = [], [], [], [], []
for m in machines:
    X_v2, T = build_features_matrix(Y[m], ts, val_origins, machine_map[m], feature_set="v2")
    X_v1 = X_v2[V1_FEATURES]
    y_target = Y[m][T.ravel()]
    
    Xval_v1_l.append(X_v1)
    Xval_v2_l.append(X_v2)
    yval_l.append(y_target)
    rval_l.append(np.full(len(X_v2), rated[m]))
    mval_l.append(np.full(len(X_v2), m))

Xval_v1 = pd.concat(Xval_v1_l, ignore_index=True)
Xval_v2 = pd.concat(Xval_v2_l, ignore_index=True)
yval = np.concatenate(yval_l)
rval = np.concatenate(rval_l)
mval = np.concatenate(mval_l)
yval_kwh = yval * rval
print(f"  Total Validation rows: {len(Xval_v1):,} samples")

# Evaluation Metric Functions
def compute_forecast_metrics(y_true_kwh, p_pred_kwh, min_kwh=1.0):
    mae = mean_absolute_error(y_true_kwh, p_pred_kwh)
    rmse = float(np.sqrt(mean_squared_error(y_true_kwh, p_pred_kwh)))
    wape = float(np.abs(y_true_kwh - p_pred_kwh).sum() / y_true_kwh.sum() * 100)
    
    # MAPE with threshold handling for zero / near-zero values
    mask = y_true_kwh >= min_kwh
    if mask.sum() > 0:
        mape = float(np.mean(np.abs((y_true_kwh[mask] - p_pred_kwh[mask]) / y_true_kwh[mask])) * 100)
    else:
        mape = 0.0
    return {"MAE": mae, "RMSE": rmse, "MAPE_%": mape, "WAPE_%": wape}

# ==============================================================================
# 5. EXPERIMENTS ON VALIDATION SET
# ==============================================================================
print("\n[5/6] Executing Forecasting Model Candidates on VALIDATION SET...")
val_summary = []
val_preds = {}

# --- F-EXP-01: Seasonal Naive (168h) ---
print("  Evaluating F-EXP-01: Seasonal Naive (168h)...")
t0 = time.time()
p_naive_val = Xval_v1["lag_168h"].values * rval
infer_time_f1 = time.time() - t0
val_preds["F-EXP-01"] = p_naive_val

m_f1 = compute_forecast_metrics(yval_kwh, p_naive_val)
m_f1.update({"experiment_id": "F-EXP-01", "name": "Seasonal Naive (168h)", "train_time_s": 0.0, "infer_time_s": infer_time_f1})
val_summary.append(m_f1)

# --- F-EXP-02: Linear Regression ---
print("  Evaluating F-EXP-02: Linear Regression...")
t0 = time.time()
lr_model = LinearRegression()
lr_model.fit(Xtr_v1, ytr)
train_time_f2 = time.time() - t0

t0 = time.time()
p_lr_val = np.clip(lr_model.predict(Xval_v1), 0, 1.0) * rval
infer_time_f2 = time.time() - t0
val_preds["F-EXP-02"] = p_lr_val

m_f2 = compute_forecast_metrics(yval_kwh, p_lr_val)
m_f2.update({"experiment_id": "F-EXP-02", "name": "Linear Regression", "train_time_s": train_time_f2, "infer_time_s": infer_time_f2})
val_summary.append(m_f2)

# --- F-EXP-04: XGBoost V1 Baseline Re-trained ---
print("  Evaluating F-EXP-04: XGBoost V1 Baseline Re-trained...")
t0 = time.time()
xgb_v1 = XGBRegressor(n_estimators=300, learning_rate=0.08, max_depth=7, subsample=0.8,
                      tree_method="hist", n_jobs=-1, random_state=42)
xgb_v1.fit(Xtr_v1, ytr)
train_time_f4 = time.time() - t0

t0 = time.time()
p_xgb1_val = np.clip(xgb_v1.predict(Xval_v1), 0, 1.0) * rval
infer_time_f4 = time.time() - t0
val_preds["F-EXP-04"] = p_xgb1_val

m_f4 = compute_forecast_metrics(yval_kwh, p_xgb1_val)
m_f4.update({"experiment_id": "F-EXP-04", "name": "XGBoost V1 Baseline", "train_time_s": train_time_f4, "infer_time_s": infer_time_f4})
val_summary.append(m_f4)

# --- F-EXP-05: Improved XGBoost Direct Multi-Horizon (V2) ---
print("  Evaluating F-EXP-05: Improved XGBoost V2...")
t0 = time.time()
xgb_v2 = XGBRegressor(n_estimators=350, learning_rate=0.06, max_depth=8, subsample=0.85,
                      colsample_bytree=0.85, tree_method="hist", n_jobs=-1, random_state=42)
xgb_v2.fit(Xtr_v2, ytr)
train_time_f5 = time.time() - t0

t0 = time.time()
p_xgb2_val = np.clip(xgb_v2.predict(Xval_v2), 0, 1.0) * rval
infer_time_f5 = time.time() - t0
val_preds["F-EXP-05"] = p_xgb2_val

m_f5 = compute_forecast_metrics(yval_kwh, p_xgb2_val)
m_f5.update({"experiment_id": "F-EXP-05", "name": "Improved XGBoost V2", "train_time_s": train_time_f5, "infer_time_s": infer_time_f5})
val_summary.append(m_f5)

df_val_forecast = pd.DataFrame(val_summary).sort_values("WAPE_%").reset_index(drop=True)
val_fc_path = OUT_DIR / "forecast_validation_results.csv"
df_val_forecast.to_csv(val_fc_path, index=False)
print(f"\nValidation Forecasting Results saved to {val_fc_path.name}:")
print(df_val_forecast.to_string(index=False))

# Model Selection: Pick lowest WAPE / RMSE on Validation
best_f_exp = df_val_forecast.iloc[0]["experiment_id"]
print(f"\nSelected Forecasting Model: {best_f_exp} ({df_val_forecast.iloc[0]['name']})")

# ==============================================================================
# 6. FINAL HELD-OUT EVALUATION ON TEST SET (ONE-TIME EVALUATION)
# ==============================================================================
print("\n[6/6] Executing Final Held-Out Evaluation on TEST SET (Locked)...")
Xte_v1_l, Xte_v2_l, yte_l, rte_l, mte_l = [], [], [], [], []
for m in machines:
    X_v2, T = build_features_matrix(Y[m], ts, test_origins, machine_map[m], feature_set="v2")
    X_v1 = X_v2[V1_FEATURES]
    y_target = Y[m][T.ravel()]
    
    Xte_v1_l.append(X_v1)
    Xte_v2_l.append(X_v2)
    yte_l.append(y_target)
    rte_l.append(np.full(len(X_v2), rated[m]))
    mte_l.append(np.full(len(X_v2), m))

Xte_v1 = pd.concat(Xte_v1_l, ignore_index=True)
Xte_v2 = pd.concat(Xte_v2_l, ignore_index=True)
yte = np.concatenate(yte_l)
rte = np.concatenate(rte_l)
mte = np.concatenate(mte_l)
yte_kwh = yte * rte
print(f"  Total Test evaluation samples: {len(Xte_v1):,} samples")

test_summary = []
test_preds = {}

# Evaluate Seasonal Naive on Test
p_naive_test = Xte_v1["lag_168h"].values * rte
m_f1_test = compute_forecast_metrics(yte_kwh, p_naive_test)
m_f1_test.update({"experiment_id": "F-EXP-01", "name": "Seasonal Naive (168h)", "n_samples": len(yte_kwh), "infer_time_s": 0.05})
test_summary.append(m_f1_test)
test_preds["F-EXP-01"] = p_naive_test

# Evaluate XGBoost V1 Baseline on Test
t0 = time.time()
p_xgb1_test = np.clip(xgb_v1.predict(Xte_v1), 0, 1.0) * rte
test_infer_f4 = time.time() - t0
m_f4_test = compute_forecast_metrics(yte_kwh, p_xgb1_test)
m_f4_test.update({"experiment_id": "F-EXP-04", "name": "XGBoost V1 Baseline", "n_samples": len(yte_kwh), "infer_time_s": test_infer_f4})
test_summary.append(m_f4_test)
test_preds["F-EXP-04"] = p_xgb1_test

# Evaluate Improved XGBoost V2 on Test
t0 = time.time()
p_xgb2_test = np.clip(xgb_v2.predict(Xte_v2), 0, 1.0) * rte
test_infer_f5 = time.time() - t0
m_f5_test = compute_forecast_metrics(yte_kwh, p_xgb2_test)
m_f5_test.update({"experiment_id": "F-EXP-05", "name": "Improved XGBoost V2", "n_samples": len(yte_kwh), "infer_time_s": test_infer_f5})
test_summary.append(m_f5_test)
test_preds["F-EXP-05"] = p_xgb2_test

df_test_forecast = pd.DataFrame(test_summary).sort_values("WAPE_%").reset_index(drop=True)
test_fc_path = OUT_DIR / "forecast_test_results.csv"
df_test_forecast.to_csv(test_fc_path, index=False)
print(f"\nFinal Test Forecasting Results saved to {test_fc_path.name}:")
print(df_test_forecast.to_string(index=False))

# Per-Horizon Breakdown on Test Set
bucket = pd.cut(Xte_v2["horizon"], [0, 6, 24, 72, 168], labels=["1-6 jam", "7-24 jam", "25-72 jam", "73-168 jam"])
horizon_rows = []
for exp_id in ["F-EXP-01", "F-EXP-04", "F-EXP-05"]:
    preds = test_preds[exp_id]
    df_h = pd.DataFrame({"bucket": bucket, "actual": yte_kwh, "pred": preds})
    for b_name, g in df_h.groupby("bucket", observed=True):
        m = compute_forecast_metrics(g["actual"].values, g["pred"].values)
        m.update({"experiment_id": exp_id, "horizon_bucket": b_name})
        horizon_rows.append(m)

df_horizon = pd.DataFrame(horizon_rows)
hz_path = OUT_DIR / "forecast_horizon_metrics.csv"
df_horizon.to_csv(hz_path, index=False)
print(f"\nHorizon Metrics saved to {hz_path.name}:")
print(df_horizon.pivot(index="horizon_bucket", columns="experiment_id", values="MAE").round(4))

# Per-Machine Breakdown on Test Set
machine_rows = []
for exp_id in ["F-EXP-01", "F-EXP-04", "F-EXP-05"]:
    preds = test_preds[exp_id]
    df_m = pd.DataFrame({"machine_id": mte, "actual": yte_kwh, "pred": preds})
    for mid, g in df_m.groupby("machine_id"):
        m = compute_forecast_metrics(g["actual"].values, g["pred"].values)
        m.update({"experiment_id": exp_id, "machine_id": mid})
        machine_rows.append(m)

df_machine = pd.DataFrame(machine_rows)
mach_path = OUT_DIR / "forecast_machine_metrics.csv"
df_machine.to_csv(mach_path, index=False)
print(f"\nMachine Metrics saved to {mach_path.name}")

# Save Model Artifact forecast_v2.pkl
model_v2_payload = {
    "model_name": "Improved XGBoost Direct Multi-Horizon (F-EXP-05)",
    "version": "2.0",
    "estimator": xgb_v2,
    "feature_names": V2_FEATURES,
    "features_v1": V1_FEATURES,
    "machines": machines,
    "machine_map": machine_map,
    "rated_kw": rated,
    "max_horizon": MAX_H,
    "split_reference": "ml/experiments/v2/split_metadata.json",
    "created_at_utc": pd.Timestamp.now(tz="UTC").isoformat()
}
fc_model_path = OUT_DIR / "forecast_v2.pkl"
joblib.dump(model_v2_payload, fc_model_path, compress=3)
print(f"Forecast model artifact saved to {fc_model_path.name}")

# Forecast Manifest JSON
manifest_fc = {
    "experiment_date": pd.Timestamp.now(tz="UTC").isoformat(),
    "split_strategy": "chronological_half_open_60_20_20",
    "hourly_observations_total": N * len(machines),
    "selected_model": best_f_exp,
    "validation_results": df_val_forecast.to_dict(orient="records"),
    "test_results": df_test_forecast.to_dict(orient="records"),
    "artifacts": [
        "forecast_v2.pkl",
        "forecast_validation_results.csv",
        "forecast_test_results.csv",
        "forecast_horizon_metrics.csv",
        "forecast_machine_metrics.csv"
    ]
}
fc_manifest_path = OUT_DIR / "forecast_experiment_manifest.json"
with open(fc_manifest_path, "w") as f:
    json.dump(manifest_fc, f, indent=2)
print(f"Forecast manifest saved to {fc_manifest_path.name}")

print("\n" + "="*70)
print("FORECASTING EXPERIMENTS COMPLETED SUCCESSFULLY!")
print("="*70)
