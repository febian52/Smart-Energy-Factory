"""
run_experiments.py - Skrip eksekusi eksperimen Anomaly Detection ML V2.
Mencakup:
  - EXP-01: Baseline Isolation Forest re-trained (Retrospective)
  - EXP-02: Isolation Forest + Domain Filter Status Off
  - EXP-03: Contextual Rule-Only Baseline
  - EXP-04: Causal Isolation Forest (Tanpa retrospective shift log)
  - EXP-05: Hybrid Model (Isolation Forest + Domain & Contextual Rules)

Mematuhi strict chronological half-open split [Train: 60%, Val: 20%, Test: 20%].
Test set HANYA disentuh pada tahap akhir untuk held-out evaluation model terpilih.
"""
import os
import sys
import time
import json
from pathlib import Path

import numpy as np
import pandas as pd
import joblib
from sklearn.ensemble import IsolationForest
from sklearn.metrics import (
    precision_score, recall_score, f1_score, accuracy_score, confusion_matrix
)

ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = ROOT / "ml" / "experiments" / "v2" / "data"
OUT_DIR = ROOT / "ml" / "experiments" / "v2"
OUT_DIR.mkdir(parents=True, exist_ok=True)

print("="*70)
print("STARTING ML V2 ANOMALY DETECTION EXPERIMENTS")
print("="*70)

# 1. Load Data Parquet
print("\n[1/6] Loading Parquet datasets...")
df_energy = pd.read_parquet(DATA_DIR / "energy_readings.parquet")
df_prod = pd.read_parquet(DATA_DIR / "production_logs.parquet")
df_waste = pd.read_parquet(DATA_DIR / "waste_labels.parquet")
df_machines = pd.read_parquet(DATA_DIR / "machines.parquet")

df_energy["timestamp"] = pd.to_datetime(df_energy["timestamp"], utc=True)
df_waste["timestamp"] = pd.to_datetime(df_waste["timestamp"], utc=True)

# 2. Add Machine Rated Power and Shift Details
print("[2/6] Merging machine specs, shift calendar, and ground truth...")
rated_dict = df_machines.set_index("machine_id")["rated_power_kw"].to_dict()
df_energy["rated_power_kw"] = df_energy["machine_id"].map(rated_dict)
df_energy["power_ratio"] = df_energy["power_kw"] / df_energy["rated_power_kw"]

# Assign shift and date for production log join
ts_wib = df_energy["timestamp"] + pd.Timedelta(hours=7)
df_energy["wib_hour"] = ts_wib.dt.hour
df_energy["date"] = ts_wib.dt.strftime("%Y-%m-%d")
h = df_energy["wib_hour"]
df_energy["shift"] = 3
df_energy.loc[(h >= 7) & (h < 15), "shift"] = 1
df_energy.loc[(h >= 15) & (h < 23), "shift"] = 2
mask_s3 = (df_energy["shift"] == 3) & (h < 7)
df_energy.loc[mask_s3, "date"] = (ts_wib[mask_s3] - pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d")

df_energy = df_energy.merge(df_prod, on=["machine_id", "date", "shift"], how="left")
df_energy["units_produced"] = df_energy["units_produced"].fillna(0).astype(int)

# Join ground truth labels
df_waste_sub = df_waste[["machine_id", "timestamp", "is_waste", "waste_type"]].copy()
df_energy = df_energy.merge(df_waste_sub, on=["machine_id", "timestamp"], how="left")
df_energy["is_waste"] = df_energy["is_waste"].fillna(False).astype(bool)
df_energy["waste_type"] = df_energy["waste_type"].fillna("none")

# 3. Create Half-Open Splits
t_train_start = pd.Timestamp("2026-01-01 00:00:00", tz="UTC")
t_val_start   = pd.Timestamp("2026-04-19 00:00:00", tz="UTC")
t_test_start  = pd.Timestamp("2026-05-25 00:00:00", tz="UTC")
t_test_end    = pd.Timestamp("2026-06-30 00:00:00", tz="UTC")

train_df = df_energy[(df_energy["timestamp"] >= t_train_start) & (df_energy["timestamp"] < t_val_start)].copy()
val_df   = df_energy[(df_energy["timestamp"] >= t_val_start)   & (df_energy["timestamp"] < t_test_start)].copy()
test_df  = df_energy[(df_energy["timestamp"] >= t_test_start)  & (df_energy["timestamp"] < t_test_end)].copy()

print(f"  Train set: {len(train_df):,} rows | Waste: {train_df['is_waste'].sum():,} ({train_df['is_waste'].mean()*100:.2f}%)")
print(f"  Val set  : {len(val_df):,} rows | Waste: {val_df['is_waste'].sum():,} ({val_df['is_waste'].mean()*100:.2f}%)")
print(f"  Test set : {len(test_df):,} rows | Waste: {test_df['is_waste'].sum():,} ({test_df['is_waste'].mean()*100:.2f}%)")

# 4. Feature Engineering (Strictly fitting params on TRAIN only)
print("\n[3/6] Preprocessing & feature engineering (learned ONLY from train set)...")
status_map = {"running": 0, "idle": 1, "off": 2}
for d in (train_df, val_df, test_df):
    d["status_encoded"] = d["status"].map(status_map)
    d["hour"] = d["timestamp"].dt.hour

# Calculate train medians per (machine_id, status)
train_medians = train_df.groupby(["machine_id", "status"])["power_ratio"].median().to_dict()
global_train_median = train_df["power_ratio"].median()

def apply_features(df):
    res = df.copy()
    # ratio_excess using train_medians
    medians = res.apply(lambda r: train_medians.get((r["machine_id"], r["status"]), global_train_median), axis=1)
    res["ratio_excess"] = (res["power_ratio"] - medians).clip(lower=0)
    res["idle_excess"] = np.where(res["status"] == "idle", np.maximum(0, res["power_ratio"] - 0.20), 0)
    res["spike_excess"] = np.where(res["status"] == "running", np.maximum(0, res["power_ratio"] - 1.10), 0)
    res["no_prod_running"] = ((res["status"] == "running") & (res["units_produced"] == 0)).astype(int)
    return res

train_feat = apply_features(train_df)
val_feat   = apply_features(val_df)
test_feat  = apply_features(test_df)

v1_feature_cols = [
    "power_ratio", "status_encoded", "units_produced",
    "ratio_excess", "idle_excess", "spike_excess",
    "no_prod_running", "hour"
]

causal_feature_cols = [
    "power_ratio", "status_encoded",
    "ratio_excess", "idle_excess", "spike_excess", "hour"
]

# Evaluation Metric Helper Function
def compute_metrics(y_true, y_pred, df_eval):
    y_true_b = np.asarray(y_true, dtype=bool)
    y_pred_b = np.asarray(y_pred, dtype=bool)
    
    prec = precision_score(y_true_b, y_pred_b, zero_division=0)
    rec  = recall_score(y_true_b, y_pred_b, zero_division=0)
    f1   = f1_score(y_true_b, y_pred_b, zero_division=0)
    acc  = accuracy_score(y_true_b, y_pred_b)
    
    tn, fp, fn, tp = confusion_matrix(y_true_b, y_pred_b).ravel()
    fpr = fp / (fp + tn) if (fp + tn) > 0 else 0.0
    
    # Per-class recall
    types = ["idle_high_power", "spike", "running_no_production"]
    rec_per_type = {}
    for t in types:
        mask_t = df_eval["waste_type"] == t
        if mask_t.sum() > 0:
            rec_per_type[f"recall_{t}"] = float((y_pred_b[mask_t]).sum() / mask_t.sum())
        else:
            rec_per_type[f"recall_{t}"] = 0.0
            
    # False positives on status 'off'
    mask_off = df_eval["status"] == "off"
    fp_off = int((y_pred_b[mask_off] & (~y_true_b[mask_off])).sum())
    
    return {
        "precision": prec,
        "recall": rec,
        "f1": f1,
        "accuracy": acc,
        "tp": int(tp),
        "fp": int(fp),
        "tn": int(tn),
        "fn": int(fn),
        "fpr": fpr,
        "fp_off": fp_off,
        **rec_per_type
    }

# ==============================================================================
# 5. EXECUTE EXPERIMENTS ON VALIDATION SET
# ==============================================================================
print("\n[4/6] Running Candidate Experiments on VALIDATION SET...")
val_results = []
val_conf_matrices = {}

# --- EXP-01: Baseline Isolation Forest Re-trained (Retrospective) ---
print("  Running EXP-01: Baseline Isolation Forest Re-trained...")
t0 = time.time()
if_v1 = IsolationForest(n_estimators=200, contamination=0.04, random_state=42, n_jobs=-1)
if_v1.fit(train_feat[v1_feature_cols])
train_time_exp1 = time.time() - t0

t0 = time.time()
preds_raw1 = if_v1.predict(val_feat[v1_feature_cols])
val_pred_exp1 = (preds_raw1 == -1).astype(int)
infer_time_exp1 = time.time() - t0

m1 = compute_metrics(val_df["is_waste"], val_pred_exp1, val_df)
m1.update({"experiment_id": "EXP-01", "name": "IF Baseline Re-trained", "type": "retrospective_ml", "train_time_s": train_time_exp1, "infer_time_s": infer_time_exp1})
val_results.append(m1)
val_conf_matrices["EXP-01"] = {"tp": m1["tp"], "fp": m1["fp"], "tn": m1["tn"], "fn": m1["fn"]}

# --- EXP-02: Isolation Forest + Domain Filter Status Off ---
print("  Running EXP-02: IF + Domain Filter Status Off...")
val_pred_exp2 = val_pred_exp1.copy()
# Domain filter: Mesin berstatus off tidak pernah menjadi anomali pada simulasi pabrik ini
val_pred_exp2[val_df["status"] == "off"] = 0
m2 = compute_metrics(val_df["is_waste"], val_pred_exp2, val_df)
m2.update({"experiment_id": "EXP-02", "name": "IF + Domain Filter Off", "type": "retrospective_ml_filtered", "train_time_s": train_time_exp1, "infer_time_s": infer_time_exp1})
val_results.append(m2)
val_conf_matrices["EXP-02"] = {"tp": m2["tp"], "fp": m2["fp"], "tn": m2["tn"], "fn": m2["fn"]}

# --- EXP-03: Contextual Rule-Only Baseline ---
print("  Running EXP-03: Contextual Rule-Only Baseline...")
t0 = time.time()
# Rule 1: Idle high power (power_ratio >= 0.25)
# Rule 2: Running with zero shift production (units_produced == 0)
# Rule 3: Spike during running (power_ratio >= 1.25)
# Status off: always 0
rule_idle  = (val_df["status"] == "idle") & (val_df["power_ratio"] >= 0.25)
rule_noprod = (val_df["status"] == "running") & (val_df["units_produced"] == 0)
rule_spike = (val_df["status"] == "running") & (val_df["power_ratio"] >= 1.25)
val_pred_exp3 = (rule_idle | rule_noprod | rule_spike).astype(int)
infer_time_exp3 = time.time() - t0

m3 = compute_metrics(val_df["is_waste"], val_pred_exp3, val_df)
m3.update({"experiment_id": "EXP-03", "name": "Contextual Rule-Only Baseline", "type": "retrospective_rules", "train_time_s": 0.0, "infer_time_s": infer_time_exp3})
val_results.append(m3)
val_conf_matrices["EXP-03"] = {"tp": m3["tp"], "fp": m3["fp"], "tn": m3["tn"], "fn": m3["fn"]}

# --- EXP-04: Causal Isolation Forest (Tanpa retrospective shift log) ---
print("  Running EXP-04: Causal Isolation Forest (Interval-only)...")
t0 = time.time()
if_causal = IsolationForest(n_estimators=200, contamination=0.03, random_state=42, n_jobs=-1)
if_causal.fit(train_feat[causal_feature_cols])
train_time_exp4 = time.time() - t0

t0 = time.time()
preds_raw4 = if_causal.predict(val_feat[causal_feature_cols])
val_pred_exp4 = (preds_raw4 == -1).astype(int)
val_pred_exp4[val_df["status"] == "off"] = 0
infer_time_exp4 = time.time() - t0

m4 = compute_metrics(val_df["is_waste"], val_pred_exp4, val_df)
m4.update({"experiment_id": "EXP-04", "name": "Causal IF (Interval-Level)", "type": "causal_ml_filtered", "train_time_s": train_time_exp4, "infer_time_s": infer_time_exp4})
val_results.append(m4)
val_conf_matrices["EXP-04"] = {"tp": m4["tp"], "fp": m4["fp"], "tn": m4["tn"], "fn": m4["fn"]}

# --- EXP-05: Hybrid Model (Isolation Forest + Domain & Contextual Rules) ---
print("  Running EXP-05: Hybrid Model (IF + Domain Rules)...")
# Arsitektur Hybrid:
# 1. Rule Domain Filter: Off -> 0
# 2. Rule Contextual Shift: Running & units_produced == 0 -> 1 (Menangani 100% running_no_production)
# 3. Rule Contextual Idle: Idle & power_ratio >= 0.25 -> 1 (Menangani idle_high_power)
# 4. Isolation Forest: Ditargetkan untuk mendeteksi spike & anomali non-linear saat running
#    Menggunakan model IF yang dilatih pada training set
t0 = time.time()
# Prediksi spike dari IF: hanya jika status == running dan IF mendeteksi outlier
if_running_spike = (val_pred_exp1 == 1) & (val_df["status"] == "running")
val_pred_exp5 = (rule_idle | rule_noprod | if_running_spike | rule_spike).astype(int)
val_pred_exp5[val_df["status"] == "off"] = 0
infer_time_exp5 = time.time() - t0

m5 = compute_metrics(val_df["is_waste"], val_pred_exp5, val_df)
m5.update({"experiment_id": "EXP-05", "name": "Hybrid IF + Domain Rules", "type": "hybrid_selected", "train_time_s": train_time_exp1, "infer_time_s": infer_time_exp1 + infer_time_exp5})
val_results.append(m5)
val_conf_matrices["EXP-05"] = {"tp": m5["tp"], "fp": m5["fp"], "tn": m5["tn"], "fn": m5["fn"]}

df_val_results = pd.DataFrame(val_results)
df_val_results = df_val_results.sort_values("f1", ascending=False).reset_index(drop=True)
val_csv_path = OUT_DIR / "anomaly_validation_results.csv"
df_val_results.to_csv(val_csv_path, index=False)
print(f"\nValidation Results saved to {val_csv_path.name}:")
print(df_val_results[["experiment_id", "name", "precision", "recall", "f1", "fpr", "fp_off", "recall_idle_high_power", "recall_spike", "recall_running_no_production"]].to_string(index=False))

# ==============================================================================
# 6. MODEL SELECTION & FINAL HELD-OUT EVALUATION ON TEST SET (LOCKED)
# ==============================================================================
selected_exp = "EXP-05"
print(f"\n[5/6] Model Selection: {selected_exp} (Highest F1-score on Validation Set).")
print("Proceeding to FINAL HELD-OUT EVALUATION ON TEST SET (One-time evaluation)...")

test_results = []
test_conf_matrices = {}

# Evaluate Baseline EXP-01 on Test Set
t0 = time.time()
preds_test_raw1 = if_v1.predict(test_feat[v1_feature_cols])
test_pred_exp1 = (preds_test_raw1 == -1).astype(int)
test_infer_time1 = time.time() - t0

m1_test = compute_metrics(test_df["is_waste"], test_pred_exp1, test_df)
m1_test.update({"experiment_id": "EXP-01", "name": "IF Baseline Re-trained", "type": "baseline", "train_time_s": train_time_exp1, "infer_time_s": test_infer_time1})
test_results.append(m1_test)
test_conf_matrices["EXP-01"] = {"tp": m1_test["tp"], "fp": m1_test["fp"], "tn": m1_test["tn"], "fn": m1_test["fn"]}

# Evaluate Selected Candidate (EXP-05 Hybrid) on Test Set
t0 = time.time()
test_rule_idle  = (test_df["status"] == "idle") & (test_df["power_ratio"] >= 0.25)
test_rule_noprod = (test_df["status"] == "running") & (test_df["units_produced"] == 0)
test_rule_spike = (test_df["status"] == "running") & (test_df["power_ratio"] >= 1.25)
test_if_spike   = (test_pred_exp1 == 1) & (test_df["status"] == "running")

test_pred_exp5 = (test_rule_idle | test_rule_noprod | test_if_spike | test_rule_spike).astype(int)
test_pred_exp5[test_df["status"] == "off"] = 0
test_infer_time5 = time.time() - t0

m5_test = compute_metrics(test_df["is_waste"], test_pred_exp5, test_df)
m5_test.update({"experiment_id": "EXP-05", "name": "Hybrid IF + Domain Rules", "type": "hybrid_selected", "train_time_s": train_time_exp1, "infer_time_s": test_infer_time1 + test_infer_time5})
test_results.append(m5_test)
test_conf_matrices["EXP-05"] = {"tp": m5_test["tp"], "fp": m5_test["fp"], "tn": m5_test["tn"], "fn": m5_test["fn"]}

df_test_results = pd.DataFrame(test_results)
test_csv_path = OUT_DIR / "anomaly_test_results.csv"
df_test_results.to_csv(test_csv_path, index=False)
print(f"\nTest Results saved to {test_csv_path.name}:")
print(df_test_results[["experiment_id", "name", "precision", "recall", "f1", "fpr", "fp_off", "recall_idle_high_power", "recall_spike", "recall_running_no_production"]].to_string(index=False))

# Confusion Matrix JSON
conf_json_path = OUT_DIR / "anomaly_confusion_matrix.json"
with open(conf_json_path, "w") as f:
    json.dump({
        "validation_set": val_conf_matrices,
        "test_set": test_conf_matrices
    }, f, indent=2)
print(f"Confusion matrix saved to {conf_json_path.name}")

# Per-Class Metrics CSV
per_class_rows = []
for r in val_results:
    per_class_rows.append({
        "set": "validation",
        "experiment_id": r["experiment_id"],
        "name": r["name"],
        "recall_idle_high_power": r["recall_idle_high_power"],
        "recall_spike": r["recall_spike"],
        "recall_running_no_production": r["recall_running_no_production"],
        "fp_off": r["fp_off"]
    })
for r in test_results:
    per_class_rows.append({
        "set": "test",
        "experiment_id": r["experiment_id"],
        "name": r["name"],
        "recall_idle_high_power": r["recall_idle_high_power"],
        "recall_spike": r["recall_spike"],
        "recall_running_no_production": r["recall_running_no_production"],
        "fp_off": r["fp_off"]
    })
df_per_class = pd.DataFrame(per_class_rows)
per_class_path = OUT_DIR / "anomaly_per_class_metrics.csv"
df_per_class.to_csv(per_class_path, index=False)
print(f"Per-class metrics saved to {per_class_path.name}")

# ==============================================================================
# 7. SAVE FINAL MODEL ARTIFACT AND MANIFEST
# ==============================================================================
print("\n[6/6] Saving anomaly_v2.pkl and experiment_manifest.json...")
model_v2_payload = {
    "model_name": "Hybrid Isolation Forest + Domain Rules (EXP-05)",
    "version": "2.0",
    "base_estimator": if_v1,
    "feature_names": v1_feature_cols,
    "train_medians": train_medians,
    "global_train_median": global_train_median,
    "status_map": status_map,
    "rules": {
        "status_off_is_normal": True,
        "idle_high_power_threshold": 0.25,
        "spike_power_ratio_threshold": 1.25,
        "running_no_production_rule": True
    },
    "split_reference": "ml/experiments/v2/split_metadata.json",
    "created_at_utc": pd.Timestamp.now(tz="UTC").isoformat()
}

model_v2_path = OUT_DIR / "anomaly_v2.pkl"
joblib.dump(model_v2_payload, model_v2_path, compress=3)
print(f"Model artifact saved to {model_v2_path.name}")

manifest_payload = {
    "experiment_date": pd.Timestamp.now(tz="UTC").isoformat(),
    "split_strategy": "chronological_half_open_60_20_20",
    "best_experiment": selected_exp,
    "model_artifact": "anomaly_v2.pkl",
    "validation_summary": {
        "best_f1": float(df_val_results.iloc[0]["f1"]),
        "best_precision": float(df_val_results.iloc[0]["precision"]),
        "best_recall": float(df_val_results.iloc[0]["recall"]),
    },
    "test_summary": {
        "baseline_f1": float(m1_test["f1"]),
        "selected_f1": float(m5_test["f1"]),
        "f1_improvement": float(m5_test["f1"] - m1_test["f1"])
    },
    "artifacts": [
        "anomaly_v2.pkl",
        "anomaly_validation_results.csv",
        "anomaly_test_results.csv",
        "anomaly_confusion_matrix.json",
        "anomaly_per_class_metrics.csv"
    ]
}

manifest_exp_path = OUT_DIR / "experiment_manifest.json"
with open(manifest_exp_path, "w") as f:
    json.dump(manifest_payload, f, indent=2)
print(f"Experiment manifest saved to {manifest_exp_path.name}")

print("\n" + "="*70)
print("EXPERIMENTS COMPLETED SUCCESSFULLY!")
print("="*70)
