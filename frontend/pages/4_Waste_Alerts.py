import sys
import json
import re
from pathlib import Path
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor, as_completed
import io

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

CURRENT_DIR = Path(__file__).resolve().parent
ROOT_DIR = CURRENT_DIR.parent.parent
for p in (str(CURRENT_DIR.parent), str(ROOT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

try:
    from frontend.api_client import (
        get_machines,
        get_waste_alerts,
        get_data_range,
        get_energy,
        get_model_info,
        TARIF_PER_KWH,
    )
    from frontend.ui import (
        apply_theme,
        style_plotly_fig,
        create_type_donut,
        format_id_num,
        format_id_currency,
    )
except ImportError:
    from api_client import (
        get_machines,
        get_waste_alerts,
        get_data_range,
        get_energy,
        get_model_info,
        TARIF_PER_KWH,
    )
    from ui import (
        apply_theme,
        style_plotly_fig,
        create_type_donut,
        format_id_num,
        format_id_currency,
    )

try:
    st.set_page_config(
        page_title="Waste Alerts - Smart Energy Factory",
        page_icon="⚡",
        layout="wide",
        initial_sidebar_state="expanded",
    )
except Exception:
    pass

apply_theme()

WIB_TZ = ZoneInfo("Asia/Jakarta")
UTC_TZ = ZoneInfo("UTC")

model_info = get_model_info()
active_ml_version = str(model_info.get("active_model_version", "unknown")).lower()

# ---------------------------------------------------------------------------
# Helper: Badge severity
# ---------------------------------------------------------------------------
SEVERITY_BADGE = {
    "low": '<span class="badge-pill-green">Low</span>',
    "medium": '<span class="badge-pill-amber">Medium</span>',
    "high": '<span class="badge-pill-red">High</span>',
}
SEVERITY_NUM = {"low": 1, "medium": 2, "high": 3}


# ---------------------------------------------------------------------------
# 1. Load Mesin
# ---------------------------------------------------------------------------
try:
    with st.spinner("Memuat daftar mesin..."):
        machines = get_machines()
    if not machines:
        st.error("🚨 Tidak ada mesin yang terdaftar di database.", icon="🚫")
        st.stop()
except RuntimeError as exc:
    st.error(f"🚨 **Gagal memuat daftar mesin:**\n\n`{exc}`\n\nPastikan backend berjalan di `http://localhost:8000`.", icon="🚫")
    st.stop()
except Exception as exc:
    st.error(f"Terjadi kesalahan saat memuat mesin: {exc}", icon="⚠️")
    st.stop()


# ---------------------------------------------------------------------------
# Header Halaman
# ---------------------------------------------------------------------------
if active_ml_version == "v2":
    version_badge_html = '<span class="badge-pill-blue" style="font-size:0.75rem; vertical-align:middle; margin-left:8px;">Model Aktif: ML V2 (Hybrid IF + Rules)</span>'
elif active_ml_version == "v1":
    version_badge_html = '<span class="badge-pill-grey" style="font-size:0.75rem; vertical-align:middle; margin-left:8px;">Model Aktif: ML V1 (Baseline IF)</span>'
else:
    version_badge_html = '<span class="badge-pill-amber" style="font-size:0.75rem; vertical-align:middle; margin-left:8px;">Model Aktif: Unknown</span>'

st.markdown(
    f"""
    <div style="margin-bottom: 20px; padding-bottom: 12px; border-bottom: 1px solid #E5E8EF;">
        <h1 style="color: #111827; font-size: 1.55rem; font-weight: 700; margin: 0 0 4px 0; letter-spacing: -0.02em;">
            Peringatan Pemborosan Energi (Waste Alerts) {version_badge_html}
        </h1>
        <p style="color: #6B7280; font-size: 0.88rem; margin: 0; max-width: 850px; line-height: 1.5;">
            Deteksi otomatis pemborosan konsumsi daya listrik berdasarkan model anomali operasional (Dataset 100% sintetis simulasi):
            kondisi tanpa beban (Idle Waste), beban lonjakan sesaat (Spike), dan anomali pola shift kerja.
        </p>
    </div>
    """,
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------------------
# 2. Filter: Mesin, Severity, Rentang Tanggal (Default 7 Hari Terakhir WIB)
# ---------------------------------------------------------------------------
try:
    s_dt_raw, e_dt_raw = get_data_range()
    if e_dt_raw.tzinfo is None:
        e_dt_wib = e_dt_raw.replace(tzinfo=UTC_TZ).astimezone(WIB_TZ)
    else:
        e_dt_wib = e_dt_raw.astimezone(WIB_TZ)

    default_end_date = e_dt_wib.date()
    default_start_date = default_end_date - timedelta(days=6)
except Exception:
    default_start_date = datetime(2026, 6, 24).date()
    default_end_date = datetime(2026, 6, 30).date()

f_c1, f_c2, f_c3 = st.columns([1.4, 1.1, 1.8])

with f_c1:
    machine_opts = ["Semua Mesin"] + [m["machine_id"] for m in machines]
    sel_machine = st.selectbox(
        "Filter Mesin",
        options=machine_opts,
        format_func=lambda mid: mid if mid == "Semua Mesin" else f"{mid} - {next((m['name'] for m in machines if m['machine_id']==mid), mid)}",
    )

with f_c3:
    date_range = st.date_input(
        "Rentang Tanggal (WIB)",
        value=(default_start_date, default_end_date),
        min_value=datetime(2020, 1, 1).date(),
        max_value=datetime(2035, 12, 31).date(),
    )

if not isinstance(date_range, (list, tuple)) or len(date_range) != 2:
    st.info("ℹ️ Silakan tentukan tanggal awal dan tanggal akhir pada filter rentang tanggal.")
    st.stop()

sel_d_start, sel_d_end = date_range[0], date_range[1]

# Konversi rentang tanggal WIB ke rentang UTC untuk query backend API
wib_start = datetime.combine(sel_d_start, time.min, tzinfo=WIB_TZ)
wib_end   = datetime.combine(sel_d_end, time.max.replace(microsecond=0), tzinfo=WIB_TZ)
utc_start = wib_start.astimezone(UTC_TZ).replace(tzinfo=None)
utc_end   = wib_end.astimezone(UTC_TZ).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# 3. Ambil Data Alert dari API (Paralel, Cache & Timeout 45s per Request)
# ---------------------------------------------------------------------------
@st.cache_data(ttl=600, show_spinner=False)
def load_waste_alerts_parallel(target_machines_tuple: tuple[str, ...], s_iso: str, e_iso: str, model_version: str = "v1"):
    s = datetime.fromisoformat(s_iso) if s_iso else None
    e = datetime.fromisoformat(e_iso) if e_iso else None

    all_alerts: list[dict] = []
    is_mock_flag = False
    failed_machines: list[str] = []
    success_machines: list[str] = []

    def _fetch_one(mid: str) -> tuple[str, dict]:
        res = get_waste_alerts(mid, start=s, end=e, timeout=45, model_version=model_version)
        return mid, res

    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(_fetch_one, mid): mid for mid in target_machines_tuple}
        for fut in as_completed(futs):
            mid = futs[fut]
            try:
                _, res = fut.result()
                alerts = res.get("alerts", [])
                all_alerts.extend(alerts)
                success_machines.append(mid)
                if res.get("is_mock"):
                    is_mock_flag = True
            except Exception as exc:
                failed_machines.append(f"{mid} ({exc})")

    return all_alerts, is_mock_flag, failed_machines, success_machines


@st.cache_data(ttl=600, show_spinner=False)
def load_alert_energy_parallel(target_machines_tuple: tuple[str, ...], s_iso: str, e_iso: str):
    """Ambil energi per interval untuk mesin yang punya alert (paralel).

    Hanya dipakai untuk mencocokkan timestamp alert dengan `energy_kwh` aktual.
    Jika gagal/kosong, pemanggil akan memakai estimasi dari daya sesaat.
    """
    s = datetime.fromisoformat(s_iso)
    e = datetime.fromisoformat(e_iso)
    out: list[tuple[str, str, float]] = []

    def _fetch_one(mid: str):
        rows = get_energy(mid, start=s, end=e, limit=10_000, page_all=True, timeout=45)
        return mid, rows

    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(_fetch_one, mid): mid for mid in target_machines_tuple}
        for fut in as_completed(futs):
            mid = futs[fut]
            try:
                _, rows = fut.result()
            except Exception:
                continue
            for r in rows or []:
                ts = r.get("timestamp")
                kwh = r.get("energy_kwh")
                if ts is None or kwh is None:
                    continue
                out.append((mid, str(ts), float(kwh)))

    return out


target_machines = [m["machine_id"] for m in machines] if sel_machine == "Semua Mesin" else [sel_machine]

with st.spinner("Memuat data peringatan pemborosan (waste alerts)..."):
    all_alerts, is_mock_flag, failed_machines, success_machines = load_waste_alerts_parallel(
        tuple(target_machines),
        utc_start.isoformat(),
        utc_end.isoformat(),
        model_version=active_ml_version,
    )

# Konversi ke DataFrame sebelum render filter severity dinamis
if all_alerts:
    df_raw = pd.DataFrame(all_alerts)
    df_raw["timestamp"] = pd.to_datetime(df_raw["timestamp"])
    if df_raw["timestamp"].dt.tz is None:
        df_raw["timestamp"] = df_raw["timestamp"].dt.tz_localize("UTC")
    df_raw["timestamp_wib"] = df_raw["timestamp"].dt.tz_convert("Asia/Jakarta")

    # Filter ketat berdasarkan rentang tanggal WIB yang dipilih pengguna
    df_alerts = df_raw[
        (df_raw["timestamp_wib"].dt.date >= sel_d_start) &
        (df_raw["timestamp_wib"].dt.date <= sel_d_end)
    ].copy()

    df_alerts["severity"] = df_alerts["severity"].astype(str).str.lower()
    df_alerts["hour_wib"] = df_alerts["timestamp_wib"].dt.hour
    df_alerts["severity_num"] = df_alerts["severity"].map(SEVERITY_NUM).fillna(1)
else:
    df_alerts = pd.DataFrame(columns=["machine_id", "timestamp", "timestamp_wib", "type", "severity", "note", "hour_wib", "severity_num"])

# Opsi Filter Severity dibentuk dinamis dari nilai yang ada di data API
if not df_alerts.empty:
    available_severities = sorted(
        df_alerts["severity"].dropna().unique().tolist(),
        key=lambda s: SEVERITY_NUM.get(s, 0),
        reverse=True,
    )
else:
    available_severities = []

with f_c2:
    sel_severity = st.selectbox(
        "Filter Severity",
        options=["Semua"] + available_severities,
        format_func=lambda s: s.capitalize() if s != "Semua" else "Semua",
    )

# Tampilkan SATU banner gabungan jika ada sebagian mesin yang gagal
if failed_machines:
    st.warning(
        f"⚠️ **Sebagian data pemborosan gagal dimuat:** {', '.join(failed_machines)}. "
        f"Menampilkan data parsial dari mesin yang berhasil ({len(success_machines)}/{len(target_machines)} mesin).",
        icon="⚠️",
    )

if is_mock_flag:
    st.info("🧪 **Data contoh** — Sebagian data ditampilkan sebagai contoh (backend model belum tersedia atau USE_MOCK aktif).", icon="🧪")

# Filter tingkat keparahan (Severity)
if sel_severity != "Semua" and not df_alerts.empty:
    df_alerts = df_alerts[df_alerts["severity"] == sel_severity]

is_partial_data = len(failed_machines) > 0

# ---------------------------------------------------------------------------
# Empty State
# ---------------------------------------------------------------------------
if df_alerts.empty:
    st.markdown("<div style='margin:2rem 0;'></div>", unsafe_allow_html=True)
    st.markdown(
        "".join([
            '<div style="text-align:center; padding:60px 20px; background:#FFFFFF; border:1px solid #E5E8EF; border-radius:14px;">',
            '<div style="font-size:2.5rem; margin-bottom:12px;">✅</div>',
            '<div style="font-size:1.1rem; font-weight:700; color:#111827; margin-bottom:8px;">Tidak ada peringatan ditemukan</div>',
            '<div style="font-size:0.88rem; color:#6B7280;">Tidak ada waste alert pada filter mesin, severity, dan rentang tanggal yang dipilih.</div>',
            '</div>',
        ]),
        unsafe_allow_html=True,
    )
    st.stop()


# ---------------------------------------------------------------------------
# 3b. Estimasi energi & biaya pada interval anomali
# ---------------------------------------------------------------------------
def _to_naive_utc(series: pd.Series) -> pd.Series:
    """Timestamp -> naive UTC, agar bisa dicocokkan dengan respons /energy."""
    return pd.to_datetime(series, utc=True).dt.tz_localize(None)


_alert_ts_naive = _to_naive_utc(df_alerts["timestamp"])
_alert_machines = tuple(sorted(df_alerts["machine_id"].astype(str).unique()))

# Jovan (branch feature/ml-anomaly) sudah mengirim energy_kwh per alert.
# Kalau tersedia, pakai langsung -> tidak perlu request /energy tambahan.
_has_api_energy = (
    "energy_kwh" in df_alerts.columns and df_alerts["energy_kwh"].notna().any()
)
_has_api_power = (
    "power_kw" in df_alerts.columns and df_alerts["power_kw"].notna().any()
)
_api_energy = (
    pd.to_numeric(df_alerts["energy_kwh"], errors="coerce")
    if _has_api_energy
    else pd.Series(pd.NA, index=df_alerts.index, dtype="Float64")
)

_energy_map: dict[tuple[str, pd.Timestamp], float] = {}
_energy_source: list[str] = []

# Fallback lama: join timestamp -> /energy, hanya untuk baris tanpa energy_kwh.
if _api_energy.isna().any() and _alert_machines:
    _span_days = (_alert_ts_naive.max() - _alert_ts_naive.min()).total_seconds() / 86400
    # Batas aman: rentang sangat panjang pakai fallback (tanpa request tambahan).
    if _span_days <= 45:
        _q_start = (_alert_ts_naive.min() - timedelta(minutes=5)).to_pydatetime()
        _q_end = (_alert_ts_naive.max() + timedelta(minutes=5)).to_pydatetime()
        with st.spinner("Menghitung energi pada interval anomali..."):
            _energy_rows = load_alert_energy_parallel(
                _alert_machines, _q_start.isoformat(), _q_end.isoformat()
            )
        for _mid, _ts, _kwh in _energy_rows:
            _key_ts = pd.Timestamp(_ts)
            if _key_ts.tzinfo is not None:
                _key_ts = _key_ts.tz_convert("UTC").tz_localize(None)
            _energy_map[(_mid, _key_ts)] = _kwh


def _row_energy_kwh(row) -> float:
    """Prioritas: energy_kwh dari API -> join /energy -> power_kw -> teks note."""
    api_val = _api_energy.loc[row.name]
    if pd.notna(api_val):
        _energy_source.append("api")
        return float(api_val)
    actual = _energy_map.get((str(row["machine_id"]), row["_ts_naive"]))
    if actual is not None:
        _energy_source.append("actual")
        return float(actual)
    if _has_api_power:
        power_val = pd.to_numeric(row.get("power_kw"), errors="coerce")
        if pd.notna(power_val):
            _energy_source.append("power")
            return float(power_val) * (5.0 / 60.0)
    match = re.search(r"([\d.]+)\s*kW", str(row.get("note", "")))
    if match:
        _energy_source.append("fallback")
        return float(match.group(1)) * (5.0 / 60.0)
    _energy_source.append("unknown")
    return 0.0


df_alerts["_ts_naive"] = _alert_ts_naive
df_alerts["energy_kwh_alert"] = df_alerts.apply(_row_energy_kwh, axis=1)
df_alerts["cost_rp_alert"] = df_alerts["energy_kwh_alert"] * TARIF_PER_KWH
df_alerts = df_alerts.drop(columns=["_ts_naive"])

alert_energy_kwh = float(df_alerts["energy_kwh_alert"].sum())
alert_cost_rp = float(df_alerts["cost_rp_alert"].sum())
alert_energy_matched = _energy_source.count("api") + _energy_source.count("actual")
alert_energy_total = int(len(df_alerts))


# ---------------------------------------------------------------------------
# 4. Tab: Alert Aktif & Analisis
# ---------------------------------------------------------------------------
tab_aktif, tab_analisis = st.tabs(["Alert Aktif", "Analisis"])

with tab_aktif:
    # KPI Strip Ringkas
    total_alerts = len(df_alerts)

    if is_partial_data:
        kpi_sub_total = f'<span class="badge-pill-amber">⚠️ Parsial ({len(success_machines)}/{len(target_machines)} Mesin)</span>'
    else:
        kpi_sub_total = '<span class="badge-pill-green">Data Lengkap</span>'

    k1, k2, k3, k4 = st.columns(4)

    with k1:
        st.markdown(
            "".join([
                '<div class="kpi-card" style="height:100%;">',
                '<div class="kpi-label">Total Kasus Terdeteksi</div>',
                f'<div><span class="kpi-val">{total_alerts:,}</span><span class="kpi-unit">Kasus</span></div>',
                f'<div class="kpi-sub">{kpi_sub_total}</div>',
                '</div>',
            ]),
            unsafe_allow_html=True,
        )

    with k2:
        if not df_alerts.empty:
            max_sev_num = int(df_alerts["severity_num"].max())
            max_sev_str = {3: "High", 2: "Medium", 1: "Low"}.get(max_sev_num, "—")
            max_badge_cls = {3: "badge-pill-red", 2: "badge-pill-amber", 1: "badge-pill-green"}.get(max_sev_num, "badge-pill-grey")
        else:
            max_sev_str, max_badge_cls = "—", "badge-pill-grey"

        st.markdown(
            "".join([
                '<div class="kpi-card" style="height:100%;">',
                '<div class="kpi-label">Severity Tertinggi</div>',
                f'<div><span class="kpi-val">{max_sev_str}</span></div>',
                f'<div class="kpi-sub"><span class="{max_badge_cls}">Tingkat Risiko</span></div>',
                '</div>',
            ]),
            unsafe_allow_html=True,
        )

    with k3:
        if not df_alerts.empty:
            top_mach = df_alerts["machine_id"].value_counts().index[0]
            top_mach_count = int(df_alerts["machine_id"].value_counts().iloc[0])
        else:
            top_mach, top_mach_count = "—", 0

        st.markdown(
            "".join([
                '<div class="kpi-card" style="height:100%;">',
                '<div class="kpi-label">Mesin Paling Sering Alert</div>',
                f'<div><span class="kpi-val">{top_mach}</span></div>',
                f'<div class="kpi-sub"><span class="badge-pill-amber">{format_id_num(top_mach_count, 0)} Kejadian</span></div>',
                '</div>',
            ]),
            unsafe_allow_html=True,
        )

    with k4:
        sev_counts = df_alerts["severity"].value_counts().to_dict()
        sev_order = ["high", "medium", "low"] + [
            s for s in sorted(sev_counts.keys()) if s not in ("high", "medium", "low")
        ]
        sev_cls_map = {
            "high": "badge-pill-red",
            "medium": "badge-pill-amber",
            "low": "badge-pill-green",
        }
        sev_pills = []
        for s in sev_order:
            if s in sev_counts:
                cls = sev_cls_map.get(s, "badge-pill-grey")
                label = "Med" if s == "medium" else s.title()
                sev_pills.append(f'<span class="{cls}">{label} {format_id_num(sev_counts[s], 0)}</span>')
        if not sev_pills:
            sev_pills.append('<span class="badge-pill-grey">—</span>')

        st.markdown(
            "".join([
                '<div class="kpi-card" style="height:100%;">',
                '<div class="kpi-label">Sebaran Severity</div>',
                '<div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:6px 0;">',
                "".join(sev_pills),
                '</div>',
                f'<div class="kpi-sub">Total {format_id_num(total_alerts, 0)} kasus</div>',
                '</div>',
            ]),
            unsafe_allow_html=True,
        )

    # --- Estimasi energi & biaya pada interval anomali ---
    if alert_energy_kwh > 0:
        st.markdown("<div style='margin:14px 0 0 0;'></div>", unsafe_allow_html=True)
        k_energy, k_cost = st.columns(2)

        with k_energy:
            st.markdown(
                "".join([
                    '<div class="kpi-card" style="height:100%;">',
                    '<div class="kpi-label">Energi pada Interval Anomali</div>',
                    f'<div><span class="kpi-val">{format_id_num(alert_energy_kwh, 1)}</span><span class="kpi-unit">kWh</span></div>',
                    f'<div class="kpi-sub"><span class="badge-pill-blue">{format_id_num(alert_energy_total, 0)} kasus</span></div>',
                    '</div>',
                ]),
                unsafe_allow_html=True,
            )

        with k_cost:
            st.markdown(
                "".join([
                    '<div class="kpi-card" style="height:100%;">',
                    '<div class="kpi-label">Estimasi Biaya Energi Anomali</div>',
                    f'<div><span class="kpi-val" style="font-size:1.6rem; white-space:nowrap;">{format_id_currency(alert_cost_rp)}</span></div>',
                    f'<div class="kpi-sub"><span class="badge-pill-amber">Tarif {format_id_currency(TARIF_PER_KWH)}/kWh</span></div>',
                    '</div>',
                ]),
                unsafe_allow_html=True,
            )

        _fallback_note = ""
        if alert_energy_matched < alert_energy_total:
            _fallback_note = (
                f" {format_id_num(alert_energy_total - alert_energy_matched, 0)} kasus diestimasi "
                f"dari daya sesaat × interval 5 menit."
            )
        st.caption(
            "Estimasi dihitung dari konsumsi listrik pada interval yang ditandai anomali, "
            "bukan selisih terhadap baseline normal." + _fallback_note
        )
    else:
        st.caption(
            "ℹ️ Estimasi energi & biaya belum tersedia untuk data ini "
            "(field energi/daya tidak ditemukan pada respons alert)."
        )

    st.markdown("<div style='margin:1.5rem 0 1rem 0;'></div>", unsafe_allow_html=True)

    # Tabel Alert HTML (Max 100 Baris) + Unduh CSV
    tbl_hdr, tbl_btn = st.columns([3, 1])
    with tbl_hdr:
        st.markdown(
            "".join([
                '<div style="font-weight:700; font-size:1.05rem; color:#111827; margin-bottom:2px;">Daftar Peringatan Pemborosan</div>',
                '<div style="font-size:0.8rem; color:#6B7280;">Waktu dalam WIB · Menampilkan hingga 100 anomali terbaru · Teks rekomendasi penuh</div>',
            ]),
            unsafe_allow_html=True,
        )

    with tbl_btn:
        csv_buf = io.StringIO()
        export_df = df_alerts[
            [
                "timestamp_wib",
                "machine_id",
                "type",
                "severity",
                "energy_kwh_alert",
                "cost_rp_alert",
                "note",
            ]
        ].copy()
        export_df["timestamp_wib"] = export_df["timestamp_wib"].dt.strftime("%Y-%m-%d %H:%M WIB")
        export_df = export_df.rename(
            columns={"energy_kwh_alert": "energy_kwh", "cost_rp_alert": "estimasi_biaya_rp"}
        )
        export_df["energy_kwh"] = export_df["energy_kwh"].round(3)
        export_df["estimasi_biaya_rp"] = export_df["estimasi_biaya_rp"].round(0).astype(int)
        export_df.to_csv(csv_buf, index=False)
        st.download_button(
            label="⬇ Unduh Semua CSV",
            data=csv_buf.getvalue(),
            file_name=f"waste_alerts_{sel_d_start}_{sel_d_end}.csv",
            mime="text/csv",
            use_container_width=True,
        )

    st.markdown("<div style='margin:8px 0;'></div>", unsafe_allow_html=True)

    # Urutkan kronologis terbalik (terbaru di atas)
    df_table = df_alerts[["timestamp_wib", "machine_id", "type", "severity", "note"]].copy()
    df_table = df_table.sort_values("timestamp_wib", ascending=False).reset_index(drop=True)
    df_table["timestamp_wib_str"] = df_table["timestamp_wib"].dt.strftime("%d %b %Y, %H:%M WIB")
    df_table["type_title"] = df_table["type"].str.replace("_", " ").str.title()
    df_table["note_clean"] = df_table["note"].fillna("—").replace("", "—")

    # Ambil maksimal 100 baris terbaru
    display_rows = df_table.head(100)

    tbody_parts = []
    for idx, row in display_rows.iterrows():
        sev_key = str(row["severity"]).lower()
        pill = SEVERITY_BADGE.get(sev_key, f'<span class="badge-pill-grey">{row["severity"]}</span>')
        tbody_parts.append(
            f'<tr>'
            f'<td style="white-space:nowrap; font-weight:600; color:#111827; vertical-align:top;">{row["timestamp_wib_str"]}</td>'
            f'<td style="font-weight:700; color:#1D6FF2; vertical-align:top;">{row["machine_id"]}</td>'
            f'<td style="color:#111827; font-weight:500; vertical-align:top; white-space:nowrap;">{row["type_title"]}</td>'
            f'<td style="vertical-align:top;">{pill}</td>'
            f'<td style="color:#4B5563; line-height:1.45; word-break:break-word; vertical-align:top;">{row["note_clean"]}</td>'
            f'</tr>'
        )

    tbody_html = "".join(tbody_parts)
    table_html = "".join([
        '<div class="data-table-container">',
        '<div style="overflow-x:auto;">',
        '<table class="data-table">',
        '<thead>',
        '<tr>',
        '<th style="width:170px;">Waktu (WIB)</th>',
        '<th style="width:75px;">Mesin</th>',
        '<th style="width:190px;">Tipe Pemborosan</th>',
        '<th style="width:110px;">Severity</th>',
        '<th>Rekomendasi Tindakan</th>',
        '</tr>',
        '</thead>',
        '<tbody>',
        tbody_html,
        '</tbody>',
        '</table>',
        '</div>',
        '</div>',
    ])
    st.markdown(table_html, unsafe_allow_html=True)

    if len(df_table) > 100:
        st.caption(f"Menampilkan 100 dari total {format_id_num(len(df_table), 0)} kasus terbaru. Gunakan tombol 'Unduh Semua CSV' di atas untuk mengunduh seluruh {format_id_num(len(df_table), 0)} data terfilter.")

    st.caption("Titik anomali dideteksi Isolation Forest; tipe, severity, dan rekomendasi ditentukan aturan.")


with tab_analisis:
    # ---------------------------------------------------------------------------
    # Visualisasi: Bar Chart per Mesin & Distribusi Jam WIB
    # ---------------------------------------------------------------------------
    vis_c1, vis_c2 = st.columns([1.1, 1.5])

    # --- Bar chart: Alert per Mesin ---
    with vis_c1:
        with st.container(border=True):
            st.markdown(
                "".join([
                    '<div style="font-weight:700; font-size:0.95rem; color:#111827; margin-bottom:2px;">Alert per Mesin</div>',
                    '<div style="font-size:0.75rem; color:#6B7280; margin-bottom:8px;">Jumlah kasus anomali per ID mesin</div>',
                ]),
                unsafe_allow_html=True,
            )

            mach_counts = df_alerts.groupby("machine_id").size().reset_index(name="count").sort_values("count", ascending=True)

            fig_bar = go.Figure(
                go.Bar(
                    x=mach_counts["count"],
                    y=mach_counts["machine_id"],
                    orientation="h",
                    marker=dict(
                        color="#1D6FF2",
                        cornerradius=6,
                    ),
                    text=mach_counts["count"],
                    textposition="outside",
                    cliponaxis=False,
                    textfont=dict(size=11, color="#111827", family="Inter, sans-serif"),
                    hovertemplate="<b>Mesin %{y}</b><br>Total Alert: %{x:,} kasus<extra></extra>",
                )
            )
            style_plotly_fig(fig_bar, height=270)
            fig_bar.update_layout(
                margin=dict(l=10, r=40, t=10, b=10),
                xaxis=dict(
                    title="Jumlah Kasus",
                    showgrid=True,
                    zeroline=False,
                    range=[0, float(mach_counts["count"].max()) * 1.2],
                ),
                yaxis=dict(title="", tickfont=dict(size=11, color="#111827"), dtick=1),
            )
            st.plotly_chart(fig_bar, use_container_width=True, config={"displayModeBar": False})

    # --- Bubble Chart: Jam WIB vs Jumlah Alert ---
    with vis_c2:
        with st.container(border=True):
            st.markdown(
                "".join([
                    '<div style="font-weight:700; font-size:0.95rem; color:#111827; margin-bottom:2px;">Distribusi Jam Kejadian (WIB)</div>',
                    '<div style="font-size:0.75rem; color:#6B7280; margin-bottom:8px;">Jam operasional terjadinya anomali (ukuran bubble = keparahan rata-rata)</div>',
                ]),
                unsafe_allow_html=True,
            )

            hourly_grp = (
                df_alerts.groupby("hour_wib")
                .agg(count=("severity_num", "count"), avg_sev=("severity_num", "mean"))
                .reset_index()
            )

            all_hours = pd.DataFrame({"hour_wib": list(range(24))})
            hourly_grp = all_hours.merge(hourly_grp, on="hour_wib", how="left").fillna({"count": 0, "avg_sev": 1})

            fig_bubble = go.Figure(
                go.Scatter(
                    x=hourly_grp["hour_wib"],
                    y=hourly_grp["count"],
                    mode="markers+lines",
                    line=dict(color="rgba(29, 111, 242, 0.25)", width=1.5, dash="dot"),
                    marker=dict(
                        size=hourly_grp["count"].apply(lambda c: max(8, min(34, 8 + c * 0.4))),
                        color=hourly_grp["avg_sev"],
                        colorscale=[[0.0, "#16A34A"], [0.5, "#F59E0B"], [1.0, "#EF4444"]],
                        showscale=False,
                        line=dict(color="#FFFFFF", width=1.5),
                    ),
                    hovertemplate="<b>Jam %{x:02d}:00 WIB</b><br>Jumlah Alert: %{y:,}<br>Avg Severity: %{marker.color:.1f}/3<extra></extra>",
                )
            )
            style_plotly_fig(fig_bubble, height=270)
            fig_bubble.update_layout(
                margin=dict(l=10, r=10, t=10, b=25),
                xaxis=dict(
                    title="Jam WIB (00–23)",
                    tickmode="linear",
                    tick0=0,
                    dtick=2,
                    tickfont=dict(size=11),
                ),
                yaxis=dict(title="Jumlah Kasus", showgrid=True),
            )
            st.plotly_chart(fig_bubble, use_container_width=True, config={"displayModeBar": False})

    st.markdown("<div style='margin:1rem 0;'></div>", unsafe_allow_html=True)

    # ---------------------------------------------------------------------------
    # Donut Kategori & Rincian Kartu Berdasarkan Kategori Pemborosan
    # ---------------------------------------------------------------------------
    type_counts = df_alerts["type"].value_counts().to_dict()

    d_col1, d_col2 = st.columns([1.1, 1.9])

    with d_col1:
        with st.container(border=True):
            st.markdown(
                "".join([
                    '<div style="font-weight:700; font-size:0.95rem; color:#111827; margin-bottom:2px;">Sebaran Tipe Anomali</div>',
                    '<div style="font-size:0.75rem; color:#6B7280; margin-bottom:8px;">Proporsi kategori anomali terdeteksi</div>',
                ]),
                unsafe_allow_html=True,
            )
            fig_type_donut = create_type_donut(type_counts, height=255)
            st.plotly_chart(fig_type_donut, use_container_width=True, config={"displayModeBar": False})

    with d_col2:
        TYPE_META = {
            "idle_power_waste": {
                "title": "Idle Power Waste",
                "desc": "Mesin standby (idle) namun menyerap daya di atas toleransi tanpa proses produksi.",
                "color": "#F59E0B",
            },
            "over_capacity_load": {
                "title": "Beban Berlebih (Overcapacity)",
                "desc": "Beban melampaui kapasitas nominal rated power, risiko degradasi atau trip.",
                "color": "#EF4444",
            },
            "peak_hour_surge": {
                "title": "Lonjakan Jam Puncak",
                "desc": "Lonjakan konsumsi daya tinggi pada interval jam beban puncak tarif pabrik.",
                "color": "#1D6FF2",
            },
            "running_no_production": {
                "title": "Running Tanpa Produksi",
                "desc": "Mesin aktif running tanpa ada pencatatan hasil kerja pada shift kerja berjalan.",
                "color": "#6366F1",
            },
            "idle_high_power": {
                "title": "Idle High Power",
                "desc": "Mesin idle namun masih menyerap daya ≥25% dari rated power.",
                "color": "#F59E0B",
            },
            "spike": {
                "title": "Lonjakan Daya (Spike)",
                "desc": "Daya melampaui kapasitas normal atau rated power mesin.",
                "color": "#EF4444",
            },
            "off_standby_leakage": {
                "title": "Kebocoran Daya Saat Off",
                "desc": "Mesin berstatus off tetapi terdeteksi penyerapan daya; cek saklar utama atau sensor arus.",
                "color": "#8B5CF6",
            },
            "unusual_power_deviation": {
                "title": "Deviasi Pola Daya",
                "desc": "Pola daya menyimpang dari kebiasaan pada status mesin tersebut.",
                "color": "#0EA5E9",
            },
        }
        FALLBACK_COLORS = ["#1D6FF2", "#F59E0B", "#EF4444", "#6366F1", "#16A34A", "#0EA5E9"]

        dynamic_types = sorted(type_counts.keys(), key=lambda t: -type_counts[t])
        for row_idx in range(0, len(dynamic_types), 2):
            pair = dynamic_types[row_idx : row_idx + 2]
            cols = st.columns(2)
            for col_idx, atype in enumerate(pair):
                meta = TYPE_META.get(
                    atype,
                    {
                        "title": atype.replace("_", " ").title(),
                        "desc": "Kategori anomali konsumsi energi yang terdeteksi dari data sensor.",
                        "color": FALLBACK_COLORS[(row_idx + col_idx) % len(FALLBACK_COLORS)],
                    },
                )
                cnt = type_counts.get(atype, 0)
                pct = (cnt / total_alerts * 100) if total_alerts > 0 else 0.0
                with cols[col_idx]:
                    st.markdown(
                        "".join([
                            '<div class="kpi-card" style="margin-bottom:10px;">',
                            '<div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:4px;">',
                            f'<span style="font-weight:700; font-size:0.88rem; color:#111827;">{meta["title"]}</span>',
                            f'<span class="badge-pill-blue">{format_id_num(cnt, 0)} Kasus</span>',
                            '</div>',
                            f'<div style="font-size:0.75rem; color:#6B7280; line-height:1.35; margin-bottom:8px;">{meta["desc"]}</div>',
                            '<div style="display:flex; justify-content:space-between; font-size:11px; font-weight:600; color:#6B7280; margin-bottom:4px;">',
                            '<span>Porsi Kasus</span>',
                            f'<span>{format_id_num(pct, 1)}%</span>',
                            '</div>',
                            '<div style="background:#F3F4F6; height:6px; border-radius:3px; overflow:hidden;">',
                            f'<div style="background:{meta["color"]}; width:{pct:.1f}%; height:100%; border-radius:3px;"></div>',
                            '</div>',
                            '</div>',
                        ]),
                        unsafe_allow_html=True,
                    )


# ---------------------------------------------------------------------------
# Performa Model Anomali (Evaluasi Offline)
# ---------------------------------------------------------------------------
st.markdown("<div style='margin:1.2rem 0;'></div>", unsafe_allow_html=True)

with st.expander("📊 Performa Model Deteksi Anomali (Evaluasi Offline)"):
    if active_ml_version == "v2":
        _test_results_path = ROOT_DIR / "ml" / "experiments" / "v2" / "anomaly_test_results.csv"
        _cm_path = ROOT_DIR / "ml" / "experiments" / "v2" / "anomaly_confusion_matrix.json"
        _per_class_path = ROOT_DIR / "ml" / "experiments" / "v2" / "anomaly_per_class_metrics.csv"
        _eval_title = "Evaluasi Held-Out Test Set (36 Hari Penuh: 25 Mei – 30 Juni 2026 UTC, 124.416 Sampel)"
        _is_v2 = True
    else:
        _eval_path = ROOT_DIR / "ml" / "anomaly" / "eval_summary.json"
        _eval_title = "Evaluasi Historis In-Sample (Sampel 30 Hari: 103.680 Sampel)"
        _is_v2 = False

    if _is_v2:
        try:
            _df_res = pd.read_csv(_test_results_path)
            with open(_cm_path, "r", encoding="utf-8") as _fcm:
                _cm_dict = json.load(_fcm)
            _df_per_class = pd.read_csv(_per_class_path)
        except Exception as exc:
            st.caption(f"File evaluasi anomali V2 tidak ditemukan atau tidak bisa dibaca: {exc}")
        else:
            # Model terpilih: EXP-05 (Hybrid IF + Domain Rules)
            _exp05_row = _df_res[_df_res["experiment_id"] == "EXP-05"].iloc[0]
            _precision = float(_exp05_row["precision"])
            _recall = float(_exp05_row["recall"])
            _f1 = float(_exp05_row["f1"])
            _accuracy = float(_exp05_row["accuracy"])
            _tp = int(_exp05_row["tp"])
            _fp = int(_exp05_row["fp"])
            _tn = int(_exp05_row["tn"])
            _fn = int(_exp05_row["fn"])
            _total_rows = _tp + _fp + _tn + _fn

            _metric_cols = st.columns(3)
            _metric_specs = [
                ("Precision", _precision, "badge-pill-blue", "Porsi deteksi anomali yang benar"),
                ("Recall", _recall, "badge-pill-green", "Sensitivitas deteksi anomali riil"),
                ("F1-Score", _f1, "badge-pill-amber", "Keseimbangan harmonik Precision & Recall"),
            ]
            for _col, (_label, _value, _badge_cls, _desc) in zip(_metric_cols, _metric_specs):
                with _col:
                    st.markdown(
                        "".join([
                            '<div class="kpi-card" style="height:100%;">',
                            f'<div class="kpi-label">{_label}</div>',
                            f'<div><span class="kpi-val">{format_id_num(_value * 100, 2)}</span><span class="kpi-unit">%</span></div>',
                            f'<div class="kpi-sub"><span class="{_badge_cls}">Held-Out Test Set V2</span></div>',
                            f'<div style="font-size:0.7rem; color:#6B7280; margin-top:4px;">{_desc}</div>',
                            '</div>',
                        ]),
                        unsafe_allow_html=True,
                    )

            st.markdown(
                "".join([
                    '<div style="font-size:12px; color:#6B7280; margin:10px 0 6px 0; line-height:1.5;">',
                    f'<b>{_eval_title}</b> · Model: <b>Hybrid Isolation Forest + Domain Rules (EXP-05)</b><br>',
                    f'Total sampel held-out test: <b>{format_id_num(_total_rows, 0)}</b> baris · ',
                    f'False Positive pada status off: <b>0 baris (0,0%)</b>.',
                    '</div>',
                ]),
                unsafe_allow_html=True,
            )

            st.markdown(
                "".join([
                    '<div class="data-table-container"><div style="overflow-x:auto;">',
                    '<table class="data-table">',
                    '<thead><tr><th>Confusion Matrix (Test Set)</th><th>Prediksi Normal</th><th>Prediksi Anomali</th></tr></thead>',
                    '<tbody>',
                    f'<tr><td style="font-weight:600; color:#111827;">Aktual Normal ({format_id_num(_tn + _fp, 0)})</td><td>{format_id_num(_tn, 0)} (TN)</td><td>{format_id_num(_fp, 0)} (FP)</td></tr>',
                    f'<tr><td style="font-weight:600; color:#111827;">Aktual Anomali ({format_id_num(_fn + _tp, 0)})</td><td>{format_id_num(_fn, 0)} (FN)</td><td>{format_id_num(_tp, 0)} (TP)</td></tr>',
                    '</tbody></table></div></div>',
                ]),
                unsafe_allow_html=True,
            )

            # Perbandingan EXP-01 vs EXP-05
            _comp_rows = []
            for _, _r in _df_res.iterrows():
                _is_sel = _r["experiment_id"] == "EXP-05"
                _bg = ' style="background:#EFF6FF;"' if _is_sel else ""
                _badge = ' <span class="badge-pill-blue">Model Aktif (Terpilih)</span>' if _is_sel else ' <span class="badge-pill-grey">Baseline Re-trained</span>'
                _comp_rows.append(
                    f'<tr{_bg}>'
                    f'<td style="font-weight:600; color:#111827;">{_r["name"]} ({_r["experiment_id"]}){_badge}</td>'
                    f'<td>{format_id_num(float(_r["precision"]) * 100, 2)}%</td>'
                    f'<td>{format_id_num(float(_r["recall"]) * 100, 2)}%</td>'
                    f'<td>{format_id_num(float(_r["f1"]) * 100, 2)}%</td>'
                    f'<td>{format_id_num(int(_r["fp"]), 0)}</td>'
                    f'<td>{format_id_num(float(_r["fpr"]) * 100, 2)}%</td>'
                    '</tr>'
                )

            st.markdown(
                "".join([
                    '<div style="font-size:12px; color:#6B7280; margin:14px 0 6px 0; line-height:1.5;">',
                    '<b>Perbandingan Eksperimen pada Test Set</b>:',
                    '</div>',
                    '<div class="data-table-container"><div style="overflow-x:auto;">',
                    '<table class="data-table">',
                    '<thead><tr><th>Eksperimen</th><th>Precision</th><th>Recall</th><th>F1-Score</th><th>False Positives</th><th>FPR (%)</th></tr></thead>',
                    '<tbody>',
                    "".join(_comp_rows),
                    '</tbody></table></div></div>',
                ]),
                unsafe_allow_html=True,
            )

            st.caption(
                "Catatan Ilmiah: Dataset adalah 100% data sintetis hasil generator simulasi industri. "
                "Metrik dihitung ketat pada 124.416 baris held-out test set tanpa data leakage. "
                "Deteksi running_no_production menggunakan verifikasi retrospektif log produksi akhir shift (retrospective shift-level)."
            )
    else:
        try:
            with open(_eval_path, "r", encoding="utf-8") as _f:
                _eval = json.load(_f)
        except Exception as exc:
            st.caption(f"File evaluasi model tidak ditemukan atau tidak bisa dibaca: {exc}")
        else:
            _precision = float(_eval.get("precision", 0.0))
            _recall = float(_eval.get("recall", 0.0))
            _f1 = float(_eval.get("f1_score", 0.0))
            _cm = _eval.get("confusion_matrix") or [[0, 0], [0, 0]]
            _tn, _fp = _cm[0]
            _fn, _tp = _cm[1]

            _metric_cols = st.columns(3)
            _metric_specs = [
                ("Precision", _precision, "badge-pill-blue"),
                ("Recall", _recall, "badge-pill-green"),
                ("F1-Score", _f1, "badge-pill-amber"),
            ]
            for _col, (_label, _value, _badge_cls) in zip(_metric_cols, _metric_specs):
                with _col:
                    st.markdown(
                        "".join([
                            '<div class="kpi-card" style="height:100%;">',
                            f'<div class="kpi-label">{_label}</div>',
                            f'<div><span class="kpi-val">{format_id_num(_value * 100, 1)}</span><span class="kpi-unit">%</span></div>',
                            f'<div class="kpi-sub"><span class="{_badge_cls}">Evaluasi Historis In-Sample</span></div>',
                            '</div>',
                        ]),
                        unsafe_allow_html=True,
                    )

            st.markdown(
                "".join([
                    '<div style="font-size:12px; color:#6B7280; margin:10px 0 6px 0; line-height:1.5;">',
                    f'<b>{_eval_title}</b> · Isolation Forest dengan <b>contamination {format_id_num(float(_eval.get("contamination", 0.0)) * 100, 0)}%</b> · ',
                    f'<b>{format_id_num(_eval.get("detected_anomalies", 0), 0)}</b> anomali terdeteksi dari ',
                    f'<b>{format_id_num(_eval.get("total_rows", 0), 0)}</b> baris evaluasi.',
                    '</div>',
                ]),
                unsafe_allow_html=True,
            )

            st.markdown(
                "".join([
                    '<div class="data-table-container"><div style="overflow-x:auto;">',
                    '<table class="data-table">',
                    '<thead><tr><th>Confusion Matrix</th><th>Prediksi Normal</th><th>Prediksi Anomali</th></tr></thead>',
                    '<tbody>',
                    f'<tr><td style="font-weight:600; color:#111827;">Aktual Normal</td><td>{format_id_num(_tn, 0)} (TN)</td><td>{format_id_num(_fp, 0)} (FP)</td></tr>',
                    f'<tr><td style="font-weight:600; color:#111827;">Aktual Anomali</td><td>{format_id_num(_fn, 0)} (FN)</td><td>{format_id_num(_tp, 0)} (TP)</td></tr>',
                    '</tbody></table></div></div>',
                ]),
                unsafe_allow_html=True,
            )

            st.caption(
                "Catatan Ilmiah: Metrik historis V1 dievaluasi secara in-sample pada baseline awal. "
                "Dataset adalah 100% data sintetis generator simulasi industri."
            )
