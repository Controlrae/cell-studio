"""전극 종류와 무관한 공통 계산.

용어/정의 (UI 와 보고서에 그대로 노출)
- 전류: 측정 전류 컬럼이 있으면 그것을 쓰고, 없으면 같은 segment 안의 ΔQ/Δt 로 계산한
  '계산값'을 쓴다. current_source 로 구분한다.
- 에너지: ∫V dQ (사다리꼴). 단위 mWh (= V·mAh). 계산값. 용량 기준점이 첫 기록점보다 앞이면 그 구간은 첫 기록 전압으로 계산.
- 평균 전압: 에너지 / 용량 (용량 가중 평균).
- Median voltage: 해당 branch 용량의 50% 지점에서의 전압 (Q-V 선형 보간).
- Hysteresis: 평균 충전 전압 − 평균 방전 전압.
- CE: 기본 Q_discharge / Q_charge × 100 (같은 cycle). 설정으로 반대 정의 선택 가능.
- CV 구간: 충전 segment 끝부분에서 전압이 segment 최대전압 − tol 이상이고
  전류가 CC 전류 × drop 미만으로 유지되는 연속 구간. 근거가 없으면 '판정 불가'.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd
from scipy.signal import savgol_filter

from ..models.schema import (AnalysisSettings, CellMeta, ParseResult, Warn,
                             STATE_CHARGE, STATE_DISCHARGE, STATE_REST)

MIN_BRANCH_POINTS = 3


# ---------------------------------------------------------------- 정규화
@dataclass
class Normalization:
    mode: str            # 실제 적용된 모드
    requested: str
    factor: float        # 용량(mAh) × factor
    cap_unit: str
    energy_unit: str
    dqdv_unit: str
    note: str = ""


def resolve_normalization(meta: CellMeta, requested: str) -> tuple[Normalization, list[Warn]]:
    warns: list[Warn] = []

    def absolute(note=""):
        return Normalization("absolute", requested, 1.0, "mAh", "mWh", "mAh/V", note)

    if requested == "absolute":
        return absolute(), warns
    if requested == "active_mass":
        m = meta.active_mass_mg
        if m is None and meta.electrode_mass_mg and meta.active_fraction:
            m = meta.electrode_mass_mg * meta.active_fraction
            warns.append(Warn("info", "active_mass_derived",
                              f"활물질 질량 = 전극 질량 × 활물질 분율 = {m:.4g} mg (계산값)", meta.cell_id))
        if m and m > 0:
            return Normalization("active_mass", requested, 1000.0 / m, "mAh/g", "Wh/kg", "mAh/(g·V)",
                                 f"활물질 질량 {m:.4g} mg (사용자 입력)"), warns
        warns.append(Warn("warning", "norm_fallback", "활물질 질량이 입력되지 않아 절대값(mAh)으로 표시합니다.", meta.cell_id))
        return absolute("질량 미입력 → 절대값"), warns
    if requested == "electrode_mass":
        m = meta.electrode_mass_mg
        if m and m > 0:
            return Normalization("electrode_mass", requested, 1000.0 / m, "mAh/g", "Wh/kg", "mAh/(g·V)",
                                 f"전극 질량 {m:.4g} mg (사용자 입력; 정의: {meta.electrode_mass_definition or '미기재'})"), warns
        warns.append(Warn("warning", "norm_fallback", "전극 질량이 입력되지 않아 절대값(mAh)으로 표시합니다.", meta.cell_id))
        return absolute("질량 미입력 → 절대값"), warns
    if requested == "area":
        a = meta.area_cm2
        if a and a > 0:
            return Normalization("area", requested, 1.0 / a, "mAh/cm²", "mWh/cm²", "mAh/(cm²·V)",
                                 f"전극 면적 {a:.4g} cm² (사용자 입력)"), warns
        warns.append(Warn("warning", "norm_fallback", "전극 면적이 입력되지 않아 절대값(mAh)으로 표시합니다.", meta.cell_id))
        return absolute("면적 미입력 → 절대값"), warns
    warns.append(Warn("warning", "norm_unknown", f"알 수 없는 정규화 '{requested}' → 절대값", meta.cell_id))
    return absolute(), warns


def one_c_current_mA(meta: CellMeta) -> tuple[Optional[float], str]:
    """사용자 정의 1C 전류(mA). 없으면 (None, 사유)."""
    if meta.one_c_current_mA and meta.one_c_current_mA > 0:
        return float(meta.one_c_current_mA), "사용자 입력 1C 전류"
    if meta.reference_capacity_mAh_g and meta.active_mass_mg:
        v = meta.reference_capacity_mAh_g * meta.active_mass_mg / 1000.0
        return v, f"기준 용량 {meta.reference_capacity_mAh_g:g} mAh/g × 활물질 {meta.active_mass_mg:g} mg (사용자 입력으로 계산)"
    return None, "1C 기준 미입력"


# ---------------------------------------------------------------- segment
def row_current_mA(g: pd.DataFrame) -> tuple[np.ndarray, str]:
    """segment 내 행별 전류(mA, 크기). 측정값 우선, 없으면 ΔQ/Δt."""
    if g["current_A"].notna().any():
        return np.abs(g["current_A"].to_numpy(dtype=float)) * 1000.0, "measured"
    q = g["capacity_mAh"].to_numpy(dtype=float)
    t = g["elapsed_time_s"].to_numpy(dtype=float)
    i = np.full(len(g), np.nan)
    if len(g) >= 2:
        dq, dt = np.diff(q), np.diff(t)
        with np.errstate(divide="ignore", invalid="ignore"):
            i[1:] = np.where(dt > 0, np.abs(dq) / dt * 3600.0, np.nan)
    return i, "derived"


def q_base(g: pd.DataFrame, q: np.ndarray) -> float:
    """segment 용량의 기준점. 파서가 capacity_base_mAh(구간 시작 시점의 용량, 예: 장비가 0 으로 리셋한 것이
    확인된 경우 0)를 주면 그 값을, 없으면 첫 기록점 값을 쓴다."""
    if "capacity_base_mAh" in g:
        b = g["capacity_base_mAh"].iloc[0]
        if b is not None and np.isfinite(b):
            return float(b)
    return float(q[0])


def _energy_mWh(q: np.ndarray, v: np.ndarray) -> float:
    ok = np.isfinite(q) & np.isfinite(v)
    q, v = q[ok], v[ok]
    if len(q) < 2:
        return float("nan")
    return float(np.sum(np.diff(q) * (v[1:] + v[:-1]) / 2.0))


def _median_voltage(q: np.ndarray, v: np.ndarray) -> float:
    ok = np.isfinite(q) & np.isfinite(v)
    q, v = q[ok], v[ok]
    if len(q) < 2 or q[-1] <= 0 or np.any(np.diff(q) < -1e-12):
        return float("nan")
    return float(np.interp(q[-1] / 2.0, q, v))


def build_segments(rec: pd.DataFrame, st: AnalysisSettings) -> pd.DataFrame:
    rows = []
    prev = None
    for seg_id, g in rec.groupby("segment_id", sort=True):
        state = g["state"].iloc[0]
        t = g["elapsed_time_s"].to_numpy(dtype=float)
        v = g["voltage_V"].to_numpy(dtype=float)
        q = g["capacity_mAh"].to_numpy(dtype=float)
        r = dict(segment_id=int(seg_id), cycle=g["cycle"].iloc[0], cycle_uid=int(g["cycle_uid"].iloc[0]),
                 block=g["block"].iloc[0], step=int(g["step"].iloc[0]), state=state,
                 state_raw=g["state_raw"].iloc[0] if "state_raw" in g else state,
                 n_points=len(g), row_first=int(g["source_row"].iloc[0]), row_last=int(g["source_row"].iloc[-1]),
                 t_start_s=t[0], t_end_s=t[-1], duration_s=t[-1] - t[0],
                 V_start=v[0], V_end=v[-1], V_max=np.nanmax(v), V_min=np.nanmin(v),
                 capacity_mAh=np.nan, energy_mWh=np.nan, mean_voltage_V=np.nan, median_voltage_V=np.nan,
                 current_mA=np.nan, current_source="", record_interval_s=np.nan,
                 cv_detected=None, cc_capacity_mAh=np.nan, cv_capacity_mAh=np.nan, cv_end_current_mA=np.nan,
                 cv_duration_s=np.nan, q_monotonic=True, dcir_est_ohm=np.nan, dcir_dt_s=np.nan, prev_rest_s=np.nan)
        if len(t) > 2:
            r["record_interval_s"] = float(np.median(np.diff(t)))
        if state in (STATE_CHARGE, STATE_DISCHARGE):
            i, src = row_current_mA(g)
            r["current_source"] = src
            r["q_monotonic"] = bool(np.all(np.diff(q[np.isfinite(q)]) >= -1e-9))
            q0 = q_base(g, q)
            r["capacity_mAh"] = float(q[-1] - q0) if np.isfinite(q[-1]) and np.isfinite(q0) else np.nan
            # 기준점이 첫 기록점보다 앞이면(q0 < q[0]) 그 첫 구간을 첫 기록 전압으로 더해, 에너지와 용량의 적분 범위를 맞춘다
            r["energy_mWh"] = _energy_mWh(np.r_[q0, q], np.r_[v[0], v])
            if r["capacity_mAh"] and r["capacity_mAh"] > 0:
                r["mean_voltage_V"] = r["energy_mWh"] / r["capacity_mAh"]
            r["median_voltage_V"] = _median_voltage(q - q0, v)
            fin = i[np.isfinite(i)]
            # CC/CV 판정 (전압 상·하한에 붙어 전류가 줄어드는 꼬리)
            cv_start = None
            if len(fin) >= 5:
                limit = np.nanmax(v) if state == STATE_CHARGE else np.nanmin(v)
                at_limit = np.abs(v - limit) <= st.cv_voltage_tol_V
                # 꼬리에서부터 at_limit 가 연속인 구간
                k = len(v)
                while k > 0 and at_limit[k - 1]:
                    k -= 1
                head = i[1:k] if k > 2 else i[1:]
                head = head[np.isfinite(head)]
                i_cc = float(np.median(head)) if len(head) else float(np.median(fin))
                # 꼬리 구간 중 전류가 감소한 연속 구간
                j = len(v)
                while j > k and np.isfinite(i[j - 1]) and i[j - 1] < st.cv_current_drop * i_cc:
                    j -= 1
                if len(v) - j >= 3:
                    cv_start = j - 1  # CC 의 마지막 점 = CV 시작 기준점
                r["current_mA"] = i_cc
                if cv_start is not None:
                    r["cv_detected"] = True
                    r["cc_capacity_mAh"] = float(q[cv_start] - q0)
                    r["cv_capacity_mAh"] = float(q[-1] - q[cv_start])
                    r["cv_end_current_mA"] = float(i[-1])
                    r["cv_duration_s"] = float(t[-1] - t[cv_start])
                else:
                    r["cv_detected"] = False
                    r["cc_capacity_mAh"] = r["capacity_mAh"]
                    r["cv_capacity_mAh"] = 0.0
            elif len(fin):
                r["current_mA"] = float(np.median(fin))
            # 추정 DCIR: 직전이 휴지이고, 시작 후 10 s 이상 지난 첫 기록점 사용
            if prev is not None and prev["state"] == STATE_REST and prev["cycle_uid"] == r["cycle_uid"] \
                    and prev["duration_s"] >= 60 and np.isfinite(r["current_mA"]) and r["current_mA"] > 0:
                rel = t - t[0]
                idx = np.where(rel >= 10.0)[0]
                if len(idx):
                    k = idx[0]
                    r["dcir_est_ohm"] = abs(v[k] - prev["V_end"]) / (r["current_mA"] / 1000.0)
                    r["dcir_dt_s"] = float(rel[k])
                    r["prev_rest_s"] = prev["duration_s"]
        rows.append(r)
        prev = r
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- cycle table
def build_cycle_table(seg: pd.DataFrame, summary: Optional[pd.DataFrame], norm: Normalization,
                      meta: CellMeta, st: AnalysisSettings, warns: list[Warn]) -> pd.DataFrame:
    one_c, _ = one_c_current_mA(meta)
    rows = []
    for uid, g in seg.groupby("cycle_uid", sort=True):
        cyc = g["cycle"].iloc[0]
        r = dict(cycle_uid=int(uid), cycle=int(cyc) if np.isfinite(cyc) else None, block=g["block"].iloc[0])
        for state, key in ((STATE_CHARGE, "chg"), (STATE_DISCHARGE, "dchg")):
            b = g[g["state"] == state]
            r[f"n_{key}_segments"] = len(b)
            if len(b) == 0:
                for c in ("Q", "E", "Vmean", "Vmedian", "I_mA", "C_rate", "Vcut", "rest_after_s", "Q_summary"):
                    r[f"{c}_{key}" if c != "I_mA" else f"I_{key}_mA"] = np.nan
                continue
            q = float(b["capacity_mAh"].sum())
            e = float(b["energy_mWh"].sum())
            r[f"Q_{key}"] = q * norm.factor
            r[f"E_{key}"] = e * norm.factor
            r[f"Vmean_{key}"] = e / q if q > 0 else np.nan
            r[f"Vmedian_{key}"] = float(b["median_voltage_V"].iloc[0]) if len(b) == 1 else np.nan
            r[f"I_{key}_mA"] = float(b["current_mA"].iloc[0])
            r[f"C_rate_{key}"] = r[f"I_{key}_mA"] / one_c if one_c else np.nan
            r[f"Vcut_{key}"] = float(b["V_end"].iloc[-1])
            # 직후 휴지 시간
            nxt = g[(g["segment_id"] == b["segment_id"].iloc[-1] + 1) & (g["state"] == STATE_REST)]
            r[f"rest_after_{key}_s"] = float(nxt["duration_s"].iloc[0]) if len(nxt) else np.nan
            r[f"Q_summary_{key}"] = np.nan
        c = g[g["state"] == STATE_CHARGE]
        if len(c):
            det = c["cv_detected"].iloc[-1]
            r["cv_detected"] = det
            r["Q_cv"] = float(c["cv_capacity_mAh"].sum()) * norm.factor if det is not None else np.nan
            r["cv_ratio_pct"] = (100.0 * c["cv_capacity_mAh"].sum() / c["capacity_mAh"].sum()
                                 if det is not None and c["capacity_mAh"].sum() > 0 else np.nan)
            r["I_cv_end_mA"] = float(c["cv_end_current_mA"].iloc[-1])
        else:
            r.update(cv_detected=None, Q_cv=np.nan, cv_ratio_pct=np.nan, I_cv_end_mA=np.nan)
        d = g[g["state"] == STATE_DISCHARGE]
        r["dcir_dchg_est_ohm"] = float(d["dcir_est_ohm"].iloc[0]) if len(d) else np.nan
        r["dcir_chg_est_ohm"] = float(c["dcir_est_ohm"].iloc[0]) if len(c) else np.nan
        r["current_source"] = next((s for s in g["current_source"] if s), "")
        rows.append(r)
    t = pd.DataFrame(rows)
    if t.empty:
        return t
    # 요약 파일 값 병합 + 차이 보고
    if summary is not None and len(summary):
        for state, key in ((STATE_CHARGE, "chg"), (STATE_DISCHARGE, "dchg")):
            s = summary[summary["state"] == state].groupby("cycle")["capacity_mAh"].sum()
            dup = t["cycle"].duplicated(keep=False)
            t[f"Q_summary_{key}"] = np.where(dup, np.nan, t["cycle"].map(s).to_numpy(dtype=float) * norm.factor)
        diffs = []
        for key in ("chg", "dchg"):
            dd = (t[f"Q_summary_{key}"] - t[f"Q_{key}"]).abs() / t[f"Q_{key}"].abs() * 100.0
            diffs.append(dd)
        mx = float(np.nanmax(pd.concat(diffs).to_numpy())) if len(t) else np.nan
        if np.isfinite(mx) and mx > 0:
            warns.append(Warn("info" if mx < 1 else "warning", "summary_diff",
                              f"요약 파일 용량과 연속 기록 마지막 값의 차이: 최대 {mx:.3f} %. 보정하지 않고 연속 기록 값을 사용합니다 (요약 값은 표에 병기).",
                              meta.cell_id))
        miss = [int(c) for c in t["cycle"] if c not in set(summary["cycle"].dropna().astype(int))]
        if miss:
            warns.append(Warn("warning", "summary_cycle_missing", f"요약 파일에 없는 cycle: {miss[:20]}", meta.cell_id))
    # cycle 용량 출처 선택 (기본: 연속 기록). 요약을 고르면 요약 값이 있는 cycle 만 대체한다.
    t["capacity_source"] = "records"
    if getattr(st, "capacity_source", "records") == "summary":
        if summary is None or not len(summary):
            warns.append(Warn("warning", "no_summary", "요약 파일이 없어 연속 기록 용량을 사용합니다.", meta.cell_id))
        else:
            for key in ("chg", "dchg"):
                use = t[f"Q_summary_{key}"].notna()
                t.loc[use, f"Q_{key}"] = t.loc[use, f"Q_summary_{key}"]
            t["capacity_source"] = "summary"
            warns.append(Warn("info", "summary_used", "cycle 용량은 장비 요약 파일 값을 사용했습니다 (곡선·에너지·평균 전압은 연속 기록 기준).", meta.cell_id))
    # CE
    if getattr(st, "ce_definition", "dchg/chg") == "chg/dchg":
        t["CE_pct"] = 100.0 * t["Q_chg"] / t["Q_dchg"]
    else:
        t["CE_pct"] = 100.0 * t["Q_dchg"] / t["Q_chg"]
    t["Q_irr"] = (t["Q_chg"] - t["Q_dchg"]).abs()
    t["hysteresis_V"] = t["Vmean_chg"] - t["Vmean_dchg"]
    t["excluded"] = t["cycle"].isin(st.excluded_cycles)
    missing = []
    for _, r in t.iterrows():
        lack = [n for n, k in (("충전", "n_chg_segments"), ("방전", "n_dchg_segments")) if r[k] == 0]
        if lack:
            missing.append(f"cycle {r['cycle']}: {'/'.join(lack)} 없음")
    if missing:
        warns.append(Warn("warning", "missing_branch", "branch 누락 — " + "; ".join(missing[:15])
                          + (" …" if len(missing) > 15 else "") + " (대체하지 않고 비워 둠)", meta.cell_id))
    return t


def add_retention(t: pd.DataFrame, st: AnalysisSettings, cell_id: str, warns: list[Warn]) -> dict:
    """retention, 80% 도달, fade fitting, first-cycle efficiency. 결과 요약 dict 반환."""
    info: dict = {}
    valid = t[~t["excluded"]]
    both = valid[(valid["n_chg_segments"] > 0) & (valid["n_dchg_segments"] > 0)]
    ref = st.reference_cycle
    auto = False
    if ref is None or ref not in set(valid["cycle"]):
        if ref is not None:
            warns.append(Warn("warning", "ref_missing", f"기준 cycle {ref} 이(가) 데이터에 없거나 제외됨 → 자동 선택", cell_id))
        ref = int(both["cycle"].iloc[0]) if len(both) else (int(valid["cycle"].iloc[0]) if len(valid) else None)
        auto = True
    info["reference_cycle"] = ref
    info["reference_auto"] = auto
    t["retention_pct"] = np.nan
    if ref is not None:
        q_ref = t.loc[t["cycle"] == ref, "Q_dchg"]
        q_ref = float(q_ref.iloc[0]) if len(q_ref) and np.isfinite(q_ref.iloc[0]) else np.nan
        info["reference_capacity"] = q_ref
        if np.isfinite(q_ref) and q_ref > 0:
            t["retention_pct"] = 100.0 * t["Q_dchg"] / q_ref
            ref_uid = int(t.loc[t["cycle"] == ref, "cycle_uid"].iloc[0])
            after = t[(t["cycle_uid"] > ref_uid) & (~t["excluded"]) & (t["retention_pct"] < 80.0)]
            if len(after):
                r = after.iloc[0]
                info["cycle_80"] = int(r["cycle"])
                i_ref = float(t.loc[t["cycle"] == ref, "I_dchg_mA"].iloc[0])
                same_rate = np.isfinite(i_ref) and abs(r["I_dchg_mA"] - i_ref) <= 0.02 * i_ref
                if not np.isfinite(i_ref) or not np.isfinite(r["I_dchg_mA"]):
                    info["cycle_80_note"] = "전류 정보가 없어 rate 변화에 의한 감소인지 확인할 수 없음"
                else:
                    info["cycle_80_note"] = "" if same_rate else "기준 cycle 과 방전 전류가 다릅니다 — rate 변화에 의한 감소일 수 있음"
            else:
                info["cycle_80"] = None  # 미도달
        else:
            warns.append(Warn("warning", "ref_no_capacity", f"기준 cycle {ref} 의 방전 용량이 없어 retention 을 계산할 수 없습니다.", cell_id))
    # First-cycle efficiency
    if len(both):
        r = both.iloc[0]
        info["fce_cycle"] = int(r["cycle"])
        info["fce_pct"] = float(r["CE_pct"])
        info["fce_irreversible"] = float(r["Q_irr"])
        first = valid.iloc[0]
        if int(first["cycle"]) != int(r["cycle"]):
            info["fce_note"] = f"cycle {int(first['cycle'])} 은(는) 충·방전 한쪽만 있어 제외, cycle {int(r['cycle'])} 기준"
    # Fade fitting (선형 최소제곱)
    fit = valid[np.isfinite(valid["Q_dchg"])]
    a = st.fade_fit_start if st.fade_fit_start is not None else (int(fit["cycle"].min()) if len(fit) else None)
    b = st.fade_fit_end if st.fade_fit_end is not None else (int(fit["cycle"].max()) if len(fit) else None)
    if a is not None and b is not None:
        fit = fit[(fit["cycle"] >= a) & (fit["cycle"] <= b)]
        info["fade_range"] = (a, b)
        info["fade_method"] = "방전 용량 vs cycle 번호 선형 최소제곱 (제외 cycle 미포함)"
        if len(fit) >= 3:
            x, y = fit["cycle"].to_numpy(dtype=float), fit["Q_dchg"].to_numpy(dtype=float)
            slope, icpt = np.polyfit(x, y, 1)
            pred = slope * x + icpt
            ss_res, ss_tot = float(np.sum((y - pred) ** 2)), float(np.sum((y - y.mean()) ** 2))
            info.update(fade_slope=float(slope), fade_intercept=float(icpt),
                        fade_r2=1 - ss_res / ss_tot if ss_tot > 0 else np.nan, fade_n=int(len(fit)))
            qr = info.get("reference_capacity")
            if qr and np.isfinite(qr) and qr > 0:
                info["fade_pct_per_cycle"] = float(-slope / qr * 100.0)
            cur = fit["I_dchg_mA"].to_numpy(dtype=float)
            cur = cur[np.isfinite(cur)]
            if len(cur) and (cur.max() - cur.min()) > 0.05 * np.median(cur):
                info["fade_note"] = "fitting 범위 안에서 방전 전류가 변합니다 — 기울기는 열화가 아니라 rate 변화를 반영할 수 있음"
                warns.append(Warn("warning", "fade_mixed_rate", info["fade_note"], cell_id))
        else:
            info["fade_note"] = "fitting 에 필요한 cycle 수(3) 부족"
    return info


def rate_summary(t: pd.DataFrame, meta: CellMeta) -> pd.DataFrame:
    """충·방전 전류가 같은 연속 cycle 묶음별 방전 용량 평균 ± SD.
    전류는 측정/계산값이며, C-rate 는 사용자 1C 정의가 있을 때만 채운다."""
    v = t[~t["excluded"]].copy()
    if v.empty:
        return pd.DataFrame()

    def key(x):
        return None if not np.isfinite(x) else float(f"{x:.2g}")
    ks = [(key(a), key(b)) for a, b in zip(v["I_chg_mA"], v["I_dchg_mA"])]
    grp, gid = [], 0
    for i, k in enumerate(ks):
        if i and k != ks[i - 1]:
            gid += 1
        grp.append(gid)
    v["_g"] = grp
    one_c, _ = one_c_current_mA(meta)
    rows = []
    for gidx, g in v.groupby("_g"):
        qd = g["Q_dchg"].dropna()
        rows.append(dict(group=int(gidx) + 1, cycles=_ranges(g["cycle"].tolist()), n=int(len(qd)),
                         I_chg_mA=float(np.nanmedian(g["I_chg_mA"])) if g["I_chg_mA"].notna().any() else np.nan,
                         I_dchg_mA=float(np.nanmedian(g["I_dchg_mA"])) if g["I_dchg_mA"].notna().any() else np.nan,
                         C_rate_chg=float(np.nanmedian(g["I_chg_mA"])) / one_c if one_c and g["I_chg_mA"].notna().any() else np.nan,
                         C_rate_dchg=float(np.nanmedian(g["I_dchg_mA"])) / one_c if one_c and g["I_dchg_mA"].notna().any() else np.nan,
                         Q_dchg_mean=float(qd.mean()) if len(qd) else np.nan,
                         Q_dchg_sd=float(qd.std(ddof=1)) if len(qd) > 1 else np.nan,
                         CE_mean=float(g["CE_pct"].mean()) if g["CE_pct"].notna().any() else np.nan,
                         retention_mean=float(g["retention_pct"].mean()) if "retention_pct" in g and g["retention_pct"].notna().any() else np.nan))
    return pd.DataFrame(rows)


def detect_anomalies(t: pd.DataFrame, rs: pd.DataFrame) -> pd.DataFrame:
    """이상 cycle 표시. 기준(고정): branch 누락 / CE < 90 % 또는 > 101 % /
    같은 전류 묶음 중앙값 대비 방전 용량 편차 > 5 %."""
    t["anomaly"] = ""
    flags = {i: [] for i in t.index}
    for i, r in t.iterrows():
        if r["n_chg_segments"] == 0 or r["n_dchg_segments"] == 0:
            flags[i].append("branch 누락")
        if np.isfinite(r["CE_pct"]) and (r["CE_pct"] < 90 or r["CE_pct"] > 101):
            flags[i].append(f"CE {r['CE_pct']:.1f} %")
    v = t[~t["excluded"]]
    ks = [(None if not np.isfinite(a) else float(f"{a:.2g}"), None if not np.isfinite(b) else float(f"{b:.2g}"))
          for a, b in zip(v["I_chg_mA"], v["I_dchg_mA"])]
    gid, grp = 0, []
    for i, k in enumerate(ks):
        if i and k != ks[i - 1]:
            gid += 1
        grp.append(gid)
    for g in set(grp):
        idx = [v.index[i] for i, x in enumerate(grp) if x == g]
        q = t.loc[idx, "Q_dchg"]
        med = q.median()
        if len(idx) >= 3 and np.isfinite(med) and med > 0:
            for i in idx:
                if np.isfinite(q[i]) and abs(q[i] - med) / med > 0.05:
                    flags[i].append("묶음 중앙값 대비 용량 편차 > 5 %")
    for i, f in flags.items():
        t.at[i, "anomaly"] = "; ".join(f)
    return t


def _ranges(nums: list) -> str:
    nums = sorted(int(n) for n in nums if n is not None)
    if not nums:
        return ""
    out, a, b = [], nums[0], nums[0]
    for n in nums[1:]:
        if n == b + 1:
            b = n
        else:
            out.append(f"{a}-{b}" if b > a else f"{a}")
            a = b = n
    out.append(f"{a}-{b}" if b > a else f"{a}")
    return ",".join(out)


def parse_cycle_text(text: str, available: Optional[list[int]] = None) -> tuple[list[int], list[str]]:
    """'1,2,10-20' → [1,2,10,...,20]. available 이 주어지면 없는 번호는 messages 로 알린다."""
    out, msgs = [], []
    for tok in str(text or "").replace(" ", "").replace(";", ",").split(","):
        if not tok:
            continue
        try:
            if "-" in tok.lstrip("-")[0:] and not tok.startswith("-"):
                a, b = tok.split("-", 1)
                a, b = int(a), int(b)
                if a > b:
                    a, b = b, a
                out.extend(range(a, b + 1))
            else:
                out.append(int(tok))
        except ValueError:
            msgs.append(f"해석할 수 없는 입력: '{tok}'")
    seen, uniq = set(), []
    for n in out:
        if n not in seen:
            seen.add(n)
            uniq.append(n)
    if available is not None:
        av = set(available)
        miss = [n for n in uniq if n not in av]
        if miss:
            msgs.append(f"데이터에 없는 cycle: {_ranges(miss)}")
        uniq = [n for n in uniq if n in av]
    return uniq, msgs


# ---------------------------------------------------------------- curves
@dataclass
class Curve:
    cell_id: str
    cycle: int
    cycle_uid: int
    segment_id: int
    state: str           # charge | discharge
    x: np.ndarray
    y: np.ndarray
    kind: str            # voltage | dqdv
    row_first: int = 0
    row_last: int = 0
    note: str = ""

    @property
    def label(self) -> str:
        return f"Cycle {self.cycle} {'Charge' if self.state == STATE_CHARGE else 'Discharge'}"


def voltage_curves(rec: pd.DataFrame, seg: pd.DataFrame, cycles: list[int], norm: Normalization,
                   cell_id: str, warns: list[Warn]) -> list[Curve]:
    out = []
    for cyc in cycles:
        s = seg[(seg["cycle"] == cyc) & (seg["state"].isin([STATE_CHARGE, STATE_DISCHARGE]))]
        if s.empty:
            warns.append(Warn("warning", "cycle_no_curve", f"cycle {cyc}: 충·방전 구간이 없어 그래프에서 빠집니다.", cell_id))
            continue
        have = set(s["state"])
        for need, name in ((STATE_CHARGE, "충전"), (STATE_DISCHARGE, "방전")):
            if need not in have:
                warns.append(Warn("warning", "branch_missing_in_plot", f"cycle {cyc}: {name} branch 없음 — 해당 곡선은 그리지 않습니다.", cell_id))
        for _, r in s.iterrows():
            g = rec[rec["segment_id"] == r["segment_id"]]
            if len(g) < MIN_BRANCH_POINTS:
                warns.append(Warn("warning", "branch_too_short", f"cycle {cyc} {r['state_raw']}: 점 {len(g)}개 — 곡선 생략", cell_id))
                continue
            q = g["capacity_mAh"].to_numpy(dtype=float)
            out.append(Curve(cell_id, int(cyc), int(r["cycle_uid"]), int(r["segment_id"]), r["state"],
                             (q - q_base(g, q)) * norm.factor, g["voltage_V"].to_numpy(dtype=float), "voltage",
                             int(r["row_first"]), int(r["row_last"])))
    return out


def dqdv_branch(v: np.ndarray, q: np.ndarray, bin_V: float, window: int, order: int) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """한 branch(연속 segment)의 dQ/dV.

    방법: 기록 순서를 유지한 채, 마지막으로 채택한 점에서 전압이 bin_V 이상 변했을 때만
    다음 점을 채택한다(ΔV 임계 재표본화). 채택점 사이의 ΔQ/ΔV 를 중간 전압에 둔다.
    전압으로 정렬하지 않으므로 비단조 구간이 인공 peak 로 바뀌지 않는다.
    그 뒤 Savitzky-Golay(window, order)로 dQ/dV 를 평활한다(조건이 안 되면 생략).
    """
    msgs: list[str] = []
    ok = np.isfinite(v) & np.isfinite(q)
    v, q = v[ok], q[ok]
    if len(v) < 3 or bin_V <= 0:
        return np.array([]), np.array([]), ["데이터 부족"]
    keep = [0]
    for i in range(1, len(v)):
        if abs(v[i] - v[keep[-1]]) >= bin_V:
            keep.append(i)
    if len(keep) < 3:
        return np.array([]), np.array([]), [f"전압 변화가 bin({bin_V} V)에 비해 작아 dQ/dV 계산 불가"]
    vk, qk = v[keep], q[keep]
    dv, dq = np.diff(vk), np.diff(qk)
    direction = np.sign(vk[-1] - vk[0]) or 1.0
    rev = int(np.sum(np.sign(dv) != direction))
    if rev:
        msgs.append(f"전압 진행 방향이 뒤집히는 구간 {rev}곳 (비단조) — 정렬하지 않고 그대로 표시, 해석 주의")
    x = (vk[1:] + vk[:-1]) / 2.0
    y = dq / dv
    n = len(y)
    if window and window > 1:
        w = int(window) | 1
        if w > n:
            msgs.append(f"점 {n}개 < smoothing window {w} — 평활 생략")
        elif w <= order:
            msgs.append("smoothing window 가 차수 이하 — 평활 생략")
        else:
            if w > max(5, n // 3):
                msgs.append(f"smoothing window {w} 가 점 개수 {n} 의 1/3 초과 — 과도한 평활 가능")
            y = savgol_filter(y, w, int(order))
    if n < 15:
        msgs.append(f"dQ/dV 점이 {n}개뿐 — 해상도 부족")
    return x, y, msgs


def dqdv_curves(rec: pd.DataFrame, seg: pd.DataFrame, cycles: list[int], norm: Normalization,
                st: AnalysisSettings, cell_id: str, warns: list[Warn]) -> list[Curve]:
    out = []
    for cyc in cycles:
        s = seg[(seg["cycle"] == cyc) & (seg["state"].isin([STATE_CHARGE, STATE_DISCHARGE]))]
        for _, r in s.iterrows():
            g = rec[rec["segment_id"] == r["segment_id"]]
            q = g["capacity_mAh"].to_numpy(dtype=float)
            x, y, msgs = dqdv_branch(g["voltage_V"].to_numpy(dtype=float), (q - q_base(g, q)) * norm.factor,
                                     st.dqdv_bin_V, st.dqdv_window, st.dqdv_order)
            for m in msgs:
                warns.append(Warn("warning", "dqdv", f"dQ/dV cycle {cyc} {r['state_raw']}: {m}", cell_id))
            if len(x):
                # 관례: 방전 dQ/dV 는 음수로 표시 (dQ>0, dV<0 이므로 자연히 음수)
                out.append(Curve(cell_id, int(cyc), int(r["cycle_uid"]), int(r["segment_id"]), r["state"], x, y, "dqdv",
                                 int(r["row_first"]), int(r["row_last"]), "; ".join(msgs)))
    return out


# ---------------------------------------------------------------- 결과 묶음
@dataclass
class Analysis:
    cell_id: str
    meta: CellMeta
    settings: AnalysisSettings
    norm: Normalization
    segments: pd.DataFrame
    cycles: pd.DataFrame
    rate: pd.DataFrame
    info: dict
    voltage: list[Curve]
    dqdv: list[Curve]
    warnings: list[Warn] = field(default_factory=list)
    available_cycles: list[int] = field(default_factory=list)
    provenance: dict = field(default_factory=dict)


def default_cycle_selection(available: list[int], max_n: int = 8) -> list[int]:
    """UI 기본값: 전체가 max_n 이하이면 전체, 아니면 처음·끝 포함 균등 간격."""
    if len(available) <= max_n:
        return list(available)
    idx = np.unique(np.round(np.linspace(0, len(available) - 1, max_n)).astype(int))
    return [available[i] for i in idx]


SEG_KEYS = ["segment_id", "cycle", "cycle_uid", "block", "step", "state", "state_raw", "n_points", "row_first", "row_last",
            "t_start_s", "t_end_s", "duration_s", "V_start", "V_end", "V_max", "V_min", "capacity_mAh", "energy_mWh",
            "mean_voltage_V", "median_voltage_V", "current_mA", "current_source", "record_interval_s", "cv_detected",
            "cc_capacity_mAh", "cv_capacity_mAh", "cv_end_current_mA", "cv_duration_s", "q_monotonic", "dcir_est_ohm",
            "dcir_dt_s", "prev_rest_s"]


def cycle_table_from_summary(summary: pd.DataFrame, norm: Normalization, meta: CellMeta,
                             st: AnalysisSettings, warns: list[Warn]) -> pd.DataFrame:
    """연속 기록 없이 장비 요약 파일만 있을 때의 cycle 표.
    용량·에너지·마지막 전압은 장비 요약값, 평균 전압은 장비 에너지/장비 용량. 전류·CV·DCIR·median 전압은 NaN."""
    rows = []
    for uid, (cyc, g) in enumerate(summary.groupby("cycle", sort=False), start=1):
        r = dict(cycle_uid=uid, cycle=int(cyc) if np.isfinite(cyc) else None, block=np.nan)
        for state, key in ((STATE_CHARGE, "chg"), (STATE_DISCHARGE, "dchg")):
            b = g[g["state"] == state]
            q = float(b["capacity_mAh"].sum()) if len(b) else np.nan
            ok = np.isfinite(q) and q > 0          # 장비 값 0 = 해당 branch 없음으로 보고 비워 둔다
            e = float(b["energy_Wh"].sum()) * 1000.0 if ok and "energy_Wh" in b and b["energy_Wh"].notna().any() else np.nan
            r[f"n_{key}_segments"] = 1 if ok else 0
            r[f"Q_{key}"] = q * norm.factor if ok else np.nan
            r[f"E_{key}"] = e * norm.factor if ok else np.nan
            r[f"Vmean_{key}"] = e / q if ok and np.isfinite(e) else np.nan
            r[f"Vmedian_{key}"] = np.nan
            r[f"I_{key}_mA"] = np.nan
            r[f"C_rate_{key}"] = np.nan
            r[f"Vcut_{key}"] = float(b["last_voltage_V"].iloc[-1]) if ok and "last_voltage_V" in b else np.nan
            r[f"rest_after_{key}_s"] = np.nan
            r[f"Q_summary_{key}"] = r[f"Q_{key}"]
        r.update(cv_detected=None, Q_cv=np.nan, cv_ratio_pct=np.nan, I_cv_end_mA=np.nan,
                 dcir_dchg_est_ohm=np.nan, dcir_chg_est_ohm=np.nan, current_source="")
        rows.append(r)
    t = pd.DataFrame(rows)
    if t.empty:
        return t
    t["capacity_source"] = "summary"
    if getattr(st, "ce_definition", "dchg/chg") == "chg/dchg":
        t["CE_pct"] = 100.0 * t["Q_chg"] / t["Q_dchg"]
    else:
        t["CE_pct"] = 100.0 * t["Q_dchg"] / t["Q_chg"]
    t["Q_irr"] = (t["Q_chg"] - t["Q_dchg"]).abs()
    t["hysteresis_V"] = t["Vmean_chg"] - t["Vmean_dchg"]
    t["excluded"] = t["cycle"].isin(st.excluded_cycles)
    warns.append(Warn("warning", "summary_only",
                      "연속 기록이 없어 cycle 지표를 장비 요약 파일 값으로만 만들었습니다 (용량·에너지·마지막 전압 = 장비 값, "
                      "평균 전압 = 장비 에너지/장비 용량, CE = 용량으로 계산). 전압 곡선·dQ/dV·전류·CV·DCIR 은 없습니다.",
                      meta.cell_id))
    lack = [f"cycle {r['cycle']}" for _, r in t.iterrows() if r["n_chg_segments"] == 0 or r["n_dchg_segments"] == 0]
    if lack:
        warns.append(Warn("warning", "missing_branch", "요약 값이 0 이거나 없는 branch — " + ", ".join(lack[:15])
                          + " (대체하지 않고 비워 둠)", meta.cell_id))
    return t


def analyze(parsed: ParseResult, meta: CellMeta, st: AnalysisSettings) -> Analysis:
    warns: list[Warn] = []
    cell_id = meta.cell_id or (parsed.records["cell_id"].iloc[0] if len(parsed.records) else "")
    rec = parsed.records
    norm, w = resolve_normalization(meta, st.normalization)
    warns += w
    if len(rec) == 0:
        return _analyze_summary_only(parsed, meta, st, norm, warns, cell_id)
    seg = build_segments(rec, st)
    bad = seg[(seg["state"].isin([STATE_CHARGE, STATE_DISCHARGE])) & (~seg["q_monotonic"])]
    for _, r in bad.iterrows():
        warns.append(Warn("warning", "q_nonmonotonic", f"cycle {r['cycle']} {r['state_raw']}: 용량이 감소하는 기록이 있습니다.", cell_id))
    cyc = build_cycle_table(seg, parsed.summary, norm, meta, st, warns)
    available = [int(c) for c in cyc["cycle"].tolist()] if len(cyc) else []
    info = add_retention(cyc, st, cell_id, warns) if len(cyc) else {}
    rs = rate_summary(cyc, meta) if len(cyc) else pd.DataFrame()
    if len(cyc):
        detect_anomalies(cyc, rs)
    one_c, why = one_c_current_mA(meta)
    info["one_c_mA"] = one_c
    info["one_c_source"] = why
    src = set(s for s in seg["current_source"] if s)
    info["current_source"] = "measured" if src == {"measured"} else ("derived" if src else "none")
    if info["current_source"] == "derived":
        info["current_note"] = "전류는 측정값이 아니라 ΔQ/Δt 계산값입니다. DCIR 은 이 전류와 기록 간격(첫 점 ≥10 s)에 의존하는 추정값입니다."
    sel = [c for c in st.selected_cycles if c not in st.excluded_cycles]
    missing_sel = [c for c in sel if c not in available]
    if missing_sel:
        warns.append(Warn("warning", "selected_missing", f"선택한 cycle 중 데이터에 없는 번호: {_ranges(missing_sel)}", cell_id))
    sel = [c for c in sel if c in available]
    vc = voltage_curves(rec, seg, sel, norm, cell_id, warns)
    dq = dqdv_curves(rec, seg, sel, norm, st, cell_id, warns)
    return Analysis(cell_id, meta, st, norm, seg, cyc, rs, info, vc, dq, warns, available, dict(parsed.provenance))


def _analyze_summary_only(parsed: ParseResult, meta: CellMeta, st: AnalysisSettings, norm: Normalization,
                          warns: list[Warn], cell_id: str) -> Analysis:
    seg = pd.DataFrame(columns=SEG_KEYS)
    if parsed.summary is None or not len(parsed.summary):
        warns.append(Warn("error", "no_data", "연속 기록도 요약 파일도 없어 계산할 수 없습니다.", cell_id))
        cyc = pd.DataFrame()
    else:
        cyc = cycle_table_from_summary(parsed.summary, norm, meta, st, warns)
    available = [int(c) for c in cyc["cycle"].tolist()] if len(cyc) else []
    info = add_retention(cyc, st, cell_id, warns) if len(cyc) else {}
    rs = rate_summary(cyc, meta) if len(cyc) else pd.DataFrame()
    if len(cyc):
        detect_anomalies(cyc, rs)
    one_c, why = one_c_current_mA(meta)
    info["one_c_mA"] = one_c
    info["one_c_source"] = why
    info["current_source"] = "none"
    info["current_note"] = "연속 기록이 없어 전류 정보가 없습니다 (rate 묶음 구분 불가)."
    if st.selected_cycles:
        warns.append(Warn("info", "no_curves", "연속 기록이 없어 선택한 cycle 의 전압 곡선·dQ/dV 를 만들 수 없습니다.", cell_id))
    return Analysis(cell_id, meta, st, norm, seg, cyc, rs, info, [], [], warns, available, dict(parsed.provenance))


def multi_cell_stats(analyses: list[Analysis], column: str = "Q_dchg") -> pd.DataFrame:
    """여러 셀의 cycle 번호 기준 평균 ± SD (n 포함). 정렬 기준: 원본 cycle 번호."""
    frames = []
    for a in analyses:
        if len(a.cycles):
            v = a.cycles[~a.cycles["excluded"]]
            frames.append(v.set_index("cycle")[column].rename(a.cell_id))
    if not frames:
        return pd.DataFrame()
    m = pd.concat(frames, axis=1)
    return pd.DataFrame({"cycle": m.index, "mean": m.mean(axis=1).to_numpy(),
                         "sd": m.std(axis=1, ddof=1).to_numpy(), "n": m.notna().sum(axis=1).to_numpy()})
