"""분석 결과 → 그래프 명세(GraphSpec).

같은 명세를 Matplotlib 미리보기와 Origin worker 가 함께 사용한다.
cycle 수, curve 수, 열 개수는 전부 선택 데이터에서 동적으로 정해진다.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, asdict
from typing import Optional

import numpy as np

from ..calculations.core import Analysis, multi_cell_stats
from ..models.schema import STATE_CHARGE
from .preset import colors_for

GRAPH_KINDS = {
    "voltage": "Voltage profile",
    "dqdv": "dQ/dV",
    "capacity": "Capacity vs cycle",
    "ce": "Coulombic efficiency",
    "retention": "Capacity retention",
    "rate": "Rate capability",
    "overlay_capacity": "Multi-cell 방전 용량 (overlay)",
    "mean_capacity": "Multi-cell 평균 ± SD",
}


@dataclass
class CurveSpec:
    label: str
    x: list
    y: list
    color: str = "#000000"
    mode: str = "line"            # line | symbol | line+symbol
    legend: bool = True
    dash: bool = False
    comment: str = ""             # 원본 대응: cell | cycle | state | segment | rows
    x_name: str = ""
    y_name: str = ""
    yerr: Optional[list] = None   # 워크북에만 기록 (오차 막대는 미리보기에서만)


@dataclass
class GraphSpec:
    id: str                       # 파일명/Origin 이름에 쓰는 안전한 id
    kind: str
    title: str
    xlabel: str
    ylabel: str
    curves: list[CurveSpec] = field(default_factory=list)
    x_range: Optional[tuple] = None   # (min, max, major)
    y_range: Optional[tuple] = None
    notes: list[str] = field(default_factory=list)
    cell_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "GraphSpec":
        d = dict(d)
        d["curves"] = [CurveSpec(**c) for c in d.get("curves", [])]
        for k in ("x_range", "y_range"):
            if d.get(k) is not None:
                d[k] = tuple(d[k])
        return cls(**d)


def safe_id(text: str, maxlen: int = 40) -> str:
    s = re.sub(r"[^0-9A-Za-z]+", "_", text).strip("_")
    return (s or "g")[:maxlen]


def nice_range(vals, pad: float = 0.04, include_zero: bool = False, target: int = 5) -> Optional[tuple]:
    a = np.asarray([v for v in vals if v is not None and np.isfinite(v)], dtype=float)
    if a.size == 0:
        return None
    lo, hi = float(a.min()), float(a.max())
    if include_zero:
        lo = min(lo, 0.0)
    if hi == lo:
        hi, lo = hi + (abs(hi) * 0.05 or 1.0), lo - (abs(lo) * 0.05 or 1.0)
    span = hi - lo
    raw = span / target
    mag = 10 ** math.floor(math.log10(raw))
    step = min((1, 2, 2.5, 5, 10), key=lambda m: abs(m * mag - raw)) * mag
    lo2 = math.floor((lo - pad * span) / step) * step if not (include_zero and lo == 0) else 0.0
    hi2 = math.ceil((hi + pad * span) / step) * step
    return (round(lo2, 10), round(hi2, 10), round(step, 10))


def _apply_preset_ranges(g: GraphSpec, preset: dict) -> None:
    for ax in ("x", "y"):
        r = getattr(g, f"{ax}_range")
        lo, hi, inc = preset.get(f"{ax}_min"), preset.get(f"{ax}_max"), preset.get(f"{ax}_major")
        if r is None and lo is not None and hi is not None:
            r = (lo, hi, inc or (hi - lo) / 5)
        elif r is not None:
            r = (lo if lo is not None else r[0], hi if hi is not None else r[1], inc if inc else r[2])
        setattr(g, f"{ax}_range", r)


def _ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


def build_graphs(analyses: list[Analysis], preset: dict, kinds: Optional[list[str]] = None,
                 overlay: bool = False, apply_user_ranges: bool = True) -> list[GraphSpec]:
    """선택된 분석들로 그래프 명세 목록 생성.

    overlay=False: 셀마다 그래프 세트.  overlay=True: 여러 셀을 한 그래프에 겹침(색 = 셀).
    """
    kinds = kinds or ["voltage", "dqdv", "capacity", "ce", "retention", "rate"]
    out: list[GraphSpec] = []
    pal = preset.get("palette", "")
    analyses = [a for a in analyses if a is not None]
    if not analyses:
        return out
    groups = [analyses] if overlay and len(analyses) > 1 else [[a] for a in analyses]
    for grp in groups:
        multi = len(grp) > 1
        tag = "overlay" if multi else safe_id(grp[0].cell_id, 24)
        ttl = "Overlay" if multi else grp[0].cell_id
        cu = grp[0].norm.cap_unit
        if multi and len({a.norm.cap_unit for a in grp}) > 1:
            unit_note = "셀마다 정규화 단위가 다릅니다: " + ", ".join(f"{a.cell_id}={a.norm.cap_unit}" for a in grp)
        else:
            unit_note = ""
        for kind in kinds:
            g = None
            if kind in ("voltage", "dqdv"):
                g = _curve_graph(grp, kind, tag, ttl, pal, multi)
            elif kind in ("capacity", "ce", "retention"):
                g = _cycle_graph(grp, kind, tag, ttl, pal, multi)
            elif kind == "rate":
                g = _rate_graph(grp, tag, ttl, pal, multi)
            if g is None or not g.curves:
                continue
            if unit_note:
                g.notes.append(unit_note)
            if multi:
                g.notes.append("셀 간 정렬 기준: 원본 cycle 번호. 정규화: " + ", ".join(sorted({a.norm.mode for a in grp})))
            g.cell_ids = [a.cell_id for a in grp]
            if apply_user_ranges and kind == "voltage":
                _apply_preset_ranges(g, preset)
            out.append(g)
        if multi and "mean_capacity" in kinds:
            g = _mean_graph(grp, pal)
            if g:
                g.cell_ids = [a.cell_id for a in grp]
                out.append(g)
        _ = cu
    # id 중복 방지
    seen = {}
    for g in out:
        if g.id in seen:
            seen[g.id] += 1
            g.id = f"{g.id}_{seen[g.id]}"
        else:
            seen[g.id] = 1
    return out


def _curve_graph(grp: list[Analysis], kind: str, tag: str, ttl: str, pal: str, multi: bool) -> Optional[GraphSpec]:
    a0 = grp[0]
    if kind == "voltage":
        g = GraphSpec(f"VP_{tag}", kind, f"{ttl} — Voltage profile", f"Capacity ({a0.norm.cap_unit})", "Voltage (V)")
    else:
        g = GraphSpec(f"dQdV_{tag}", kind, f"{ttl} — dQ/dV", "Voltage (V)", f"dQ/dV ({a0.norm.dqdv_unit})")
    items = []   # (analysis, cycle)
    for a in grp:
        curves = a.voltage if kind == "voltage" else a.dqdv
        for cyc in dict.fromkeys(c.cycle for c in curves):
            items.append((a, cyc))
    if not items:
        return None
    if multi:
        cell_colors = dict(zip([a.cell_id for a in grp], colors_for(len(grp), pal)))
    else:
        cols = colors_for(len(items), pal, [float(c) for _, c in items])
    for i, (a, cyc) in enumerate(items):
        color = cell_colors[a.cell_id] if multi else cols[i]
        curves = [c for c in (a.voltage if kind == "voltage" else a.dqdv) if c.cycle == cyc]
        first = True
        for c in curves:
            st = "Charge" if c.state == STATE_CHARGE else "Discharge"
            lab = (f"{a.cell_id} · " if multi else "") + _ordinal(cyc)
            g.curves.append(CurveSpec(
                label=lab, x=_clean(c.x, c.y)[0], y=_clean(c.x, c.y)[1], color=color, mode="line", legend=first,
                comment=f"{a.cell_id} | cycle {c.cycle} | {st} | segment {c.segment_id} | rows {c.row_first}-{c.row_last}",
                x_name=("Capacity" if kind == "voltage" else "Voltage") + f" c{c.cycle} {st[:3]}",
                y_name=f"Cycle {c.cycle} {st}"))
            first = False
            if c.note:
                g.notes.append(f"{a.cell_id} cycle {c.cycle} {st}: {c.note}")
    xs = [v for c in g.curves for v in c.x]
    ys = [v for c in g.curves for v in c.y]
    if kind == "voltage":
        g.x_range = nice_range(xs, include_zero=True, pad=0.02)
        g.y_range = nice_range(ys, pad=0.03)
    else:
        g.x_range = nice_range(xs, pad=0.02)
        # dQ/dV 는 CV 구간 근처의 극단값이 축을 지배하지 않도록 1~99 백분위 기준
        if ys:
            lo, hi = np.percentile(ys, [1, 99])
            g.y_range = nice_range([lo * 1.3, hi * 1.3])
            if min(ys) < g.y_range[0] or max(ys) > g.y_range[1]:
                g.notes.append("dQ/dV 축 범위는 1–99 백분위 기준 — 범위를 벗어난 극단값이 있습니다(데이터는 워크북에 모두 포함).")
    return g


def _clean(x, y):
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y)
    return x[ok].tolist(), y[ok].tolist()


def _cycle_graph(grp: list[Analysis], kind: str, tag: str, ttl: str, pal: str, multi: bool) -> Optional[GraphSpec]:
    a0 = grp[0]
    if kind == "capacity":
        g = GraphSpec(f"Cap_{tag}", kind, f"{ttl} — Capacity", "Cycle number", f"Capacity ({a0.norm.cap_unit})")
        series = [("Q_dchg", "Discharge", False)] if multi else [("Q_chg", "Charge", True), ("Q_dchg", "Discharge", False)]
    elif kind == "ce":
        g = GraphSpec(f"CE_{tag}", kind, f"{ttl} — Coulombic efficiency", "Cycle number", "Coulombic efficiency (%)")
        series = [("CE_pct", "CE", False)]
    else:
        g = GraphSpec(f"Ret_{tag}", kind, f"{ttl} — Capacity retention", "Cycle number", "Capacity retention (%)")
        series = [("retention_pct", "Retention", False)]
    cols = colors_for(max(len(grp), 2), pal)
    for i, a in enumerate(grp):
        t = a.cycles[~a.cycles["excluded"]] if len(a.cycles) else a.cycles
        if not len(t):
            continue
        for j, (col, name, hollow) in enumerate(series):
            x, y = _clean(t["cycle"], t[col])
            if not x:
                g.notes.append(f"{a.cell_id}: {name} 값 없음")
                continue
            color = cols[i] if multi else cols[j if len(series) > 1 else 0]
            g.curves.append(CurveSpec(label=(f"{a.cell_id}" if multi else name), x=x, y=y, color=color,
                                      mode="line+symbol", dash=hollow,
                                      comment=f"{a.cell_id} | {col} | 제외 cycle 미포함", x_name="Cycle", y_name=f"{name} {a.cell_id}"))
        if kind == "retention" and a.info.get("reference_cycle") is not None:
            g.notes.append(f"{a.cell_id}: 기준 cycle {a.info['reference_cycle']}" + (" (자동 선택)" if a.info.get("reference_auto") else ""))
    if not g.curves:
        return None
    xs = [v for c in g.curves for v in c.x]
    ys = [v for c in g.curves for v in c.y]
    g.x_range = nice_range(xs, include_zero=True, pad=0.03)
    g.y_range = nice_range(ys, include_zero=(kind == "capacity"), pad=0.08)
    return g


def _rate_graph(grp: list[Analysis], tag: str, ttl: str, pal: str, multi: bool) -> Optional[GraphSpec]:
    """방전 용량 vs cycle, 전류 묶음별로 색을 달리해 표시. 범례 = 방전 전류(측정/계산값) 또는 사용자 1C 기준 C-rate."""
    g = GraphSpec(f"Rate_{tag}", "rate", f"{ttl} — Rate capability", "Cycle number", f"Discharge capacity ({grp[0].norm.cap_unit})")
    for a in grp:
        if not len(a.rate) or not len(a.cycles):
            continue
        t = a.cycles[~a.cycles["excluded"]]
        cols = colors_for(len(a.rate), pal, list(range(len(a.rate))))
        for (_, r), color in zip(a.rate.iterrows(), cols):
            from ..calculations.core import parse_cycle_text
            cyc, _m = parse_cycle_text(r["cycles"])
            sub = t[t["cycle"].isin(cyc)]
            x, y = _clean(sub["cycle"], sub["Q_dchg"])
            if not x:
                continue
            if np.isfinite(r.get("C_rate_dchg", np.nan)):
                lab = f"{r['C_rate_dchg']:.3g}C"
            elif np.isfinite(r["I_dchg_mA"]):
                lab = f"{r['I_dchg_mA']:.3g} mA"
            else:
                lab = "전류 불명"
            g.curves.append(CurveSpec(label=(f"{a.cell_id} · " if multi else "") + lab, x=x, y=y, color=color, mode="line+symbol",
                                      comment=f"{a.cell_id} | cycles {r['cycles']} | I_dchg {r['I_dchg_mA']:.4g} mA ({a.info.get('current_source')})",
                                      x_name="Cycle", y_name=f"Q_dchg {lab}"))
        src = a.info.get("current_source")
        g.notes.append(f"{a.cell_id}: 범례의 전류는 {'측정값' if src == 'measured' else 'ΔQ/Δt 계산값'}"
                       + (f", C-rate 는 {a.info.get('one_c_source')}" if a.info.get("one_c_mA") else " (1C 미입력 → C-rate 표기 안 함)"))
    if not g.curves:
        return None
    g.x_range = nice_range([v for c in g.curves for v in c.x], include_zero=True, pad=0.03)
    g.y_range = nice_range([v for c in g.curves for v in c.y], include_zero=True, pad=0.08)
    return g


def _mean_graph(grp: list[Analysis], pal: str) -> Optional[GraphSpec]:
    m = multi_cell_stats(grp, "Q_dchg")
    if not len(m):
        return None
    g = GraphSpec("Mean_overlay", "mean_capacity", "Mean ± SD — Discharge capacity", "Cycle number",
                  f"Discharge capacity ({grp[0].norm.cap_unit})")
    ok = np.isfinite(m["mean"].to_numpy())
    sd = [None if not np.isfinite(v) else float(v) for v in m["sd"].to_numpy()[ok]]
    g.curves.append(CurveSpec(label=f"Mean (n = {int(m['n'].max())})", x=m["cycle"].to_numpy()[ok].astype(float).tolist(),
                              y=m["mean"].to_numpy()[ok].tolist(), color=colors_for(1, pal)[0], mode="line+symbol",
                              yerr=sd, comment="cells: " + ", ".join(a.cell_id for a in grp) + " | 표본 SD (ddof=1)",
                              x_name="Cycle", y_name="Mean Q_dchg"))
    nmin, nmax = int(m["n"].min()), int(m["n"].max())
    g.notes.append(f"n = {nmin}" + (f"–{nmax} (cycle 마다 다름)" if nmax != nmin else "") + ", SD 는 표본 표준편차. 정렬 기준: 원본 cycle 번호.")
    g.x_range = nice_range(g.curves[0].x, include_zero=True, pad=0.03)
    g.y_range = nice_range(g.curves[0].y, include_zero=True, pad=0.08)
    return g
