"""ContinuationData.csv + CycleData.csv 형식 파서.

파일 구조
- ASCII, 쉼표 구분. 앞쪽 메타데이터 행(",Examination name,..." 등) → 헤더 행("Time,Cycle,...")
  → 채널 행("171ch,...") → "-" 행 → 단위 행("[],[Sec],[V],[mAh]") → 데이터.
- 전류/에너지/온도/CC·CV 표시 컬럼 없음.
- Capacity 는 Charge/Discharge 시작마다 0 으로 리셋되는 단계별 용량.
- 파일 안에 제조사명은 없다 → vendor 는 "미확정".

행 위치를 하드코딩하지 않고 헤더 행을 내용으로 찾는다. 컬럼도 이름으로 찾는다.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from ..models.schema import ParseResult, Warn, STATE_CHARGE, STATE_DISCHARGE, STATE_REST
from .base import ParserBase, ParseError, register, empty_records

CONT_NAME = "ContinuationData.csv"
CYC_NAME = "CycleData.csv"

# 원본 State 문자열 -> 표준 state. 여기에 없는 값은 경고 후 "unknown".
STATE_MAP = {
    "charge": STATE_CHARGE,
    "discharge": STATE_DISCHARGE,
    "rest": STATE_REST,
    "cha-rest": STATE_REST,
    "dis-rest": STATE_REST,
}

_UNIT_TO_SECONDS = {"sec": 1.0, "s": 1.0, "min": 60.0, "hr": 3600.0, "h": 3600.0}
_UNIT_TO_MAH = {"mah": 1.0, "ah": 1000.0, "uah": 1e-3, "µah": 1e-3}
_UNIT_TO_V = {"v": 1.0, "mv": 1e-3}


def _hms_to_seconds(s: str) -> float:
    """'183:11:04.00' -> 초. 형식이 다르면 NaN."""
    try:
        parts = str(s).strip().split(":")
        if len(parts) != 3:
            return float("nan")
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except (ValueError, TypeError):
        return float("nan")


def _read_layout(path: Path) -> dict:
    """헤더/단위/데이터 시작 위치를 내용으로 찾는다."""
    for enc in ("utf-8-sig", "cp949", "latin-1"):
        try:
            with open(path, "r", encoding=enc, newline="") as fh:
                rows = list(csv.reader(fh))
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover
        raise ParseError(f"인코딩을 판별할 수 없습니다: {path}")
    header_idx = None
    for i, r in enumerate(rows[:200]):
        cells = [c.strip() for c in r]
        if "Cycle" in cells and "State" in cells and cells and cells[0] == "Time":
            header_idx = i
            break
    if header_idx is None:
        raise ParseError(f"헤더 행(Time,Cycle,...,State)을 찾지 못했습니다: {path.name}")
    header = [c.strip() for c in rows[header_idx]]
    meta = {}
    for r in rows[:header_idx]:
        cells = [c.strip() for c in r]
        # ",key,value,,,,key2,value2" 형태
        j = 1
        while j < len(cells):
            if cells[j]:
                key = cells[j]
                val = cells[j + 1] if j + 1 < len(cells) else ""
                meta[key] = val
                j += 2
            else:
                j += 1
    channel, units, data_idx = None, None, None
    for i in range(header_idx + 1, min(header_idx + 10, len(rows))):
        cells = [c.strip() for c in rows[i]]
        if not cells:
            continue
        if all(re.fullmatch(r"\[.*\]", c) for c in cells if c != "") and any(cells):
            units = [c.strip("[]") for c in cells]
            data_idx = i + 1
            break
        if channel is None and all(c == cells[0] for c in cells) and cells[0] not in ("-", ""):
            channel = cells[0]
    if units is None:
        raise ParseError(f"단위 행([..])을 찾지 못했습니다: {path.name}")
    units += [""] * (len(header) - len(units))
    return dict(rows=rows, header=header, header_idx=header_idx, units=units,
                data_idx=data_idx, meta=meta, channel=channel, encoding=enc)


def _col(header: list[str], name: str, nth: int = 0) -> Optional[int]:
    idx = [i for i, h in enumerate(header) if h == name]
    return idx[nth] if len(idx) > nth else None


def _to_num(values) -> np.ndarray:
    return pd.to_numeric(pd.Series(values, dtype="object"), errors="coerce").to_numpy(dtype=float)


class ContinuationCsvParser(ParserBase):
    name = "continuation_cycle_csv"
    version = "1.0"
    description = "ContinuationData.csv / CycleData.csv (제조사 미확정)"

    def _folder(self, path: Path) -> Path:
        return path if path.is_dir() else path.parent

    def detect(self, path: Path) -> float:
        folder = self._folder(path)
        f = folder / CONT_NAME
        if not f.is_file():
            return 0.0
        try:
            lay = _read_layout_head(f)
        except Exception:
            return 0.0
        return 0.9 if lay else 0.0

    def parse(self, path: Path, cell_id: Optional[str] = None) -> ParseResult:
        folder = self._folder(path)
        cont = folder / CONT_NAME
        cyc = folder / CYC_NAME
        if not cont.is_file():
            raise ParseError(f"{CONT_NAME} 가 없습니다: {folder}")
        cell_id = cell_id or folder.name
        warns: list[Warn] = []
        lay = _read_layout(cont)
        header, units = lay["header"], lay["units"]
        body = [r for r in lay["rows"][lay["data_idx"]:] if any(c.strip() for c in r)]
        n = len(body)
        if n == 0:
            raise ParseError(f"데이터 행이 없습니다: {cont.name}")
        width = len(header)
        bad = [i for i, r in enumerate(body) if len(r) != width]
        if bad:
            warns.append(Warn("warning", "ragged_rows",
                              f"열 개수가 헤더와 다른 행 {len(bad)}개 (첫 행: 원본 {lay['data_idx'] + bad[0] + 1}행). 부족한 값은 NaN 처리.", cell_id))
            body = [(r + [""] * width)[:width] for r in body]
        raw = pd.DataFrame(body, columns=_dedupe(header))

        def get(name, nth=0):
            i = _col(header, name, nth)
            return (None, "") if i is None else (raw.iloc[:, i], units[i])

        rec = empty_records(n)
        rec["cell_id"] = cell_id
        rec["source_file"] = cont.name
        rec["source_row"] = np.arange(n) + lay["data_idx"] + 1  # 1-based 원본 행 번호
        mapping, prov = [], {}

        def note(src, dst, unit, conv, kind="measured"):
            mapping.append({"원본 컬럼": src, "원본 단위": unit or "-", "표준 컬럼": dst, "변환": conv, "구분": kind})
            if dst and dst != "-":
                prov[dst] = kind

        # Time (누적 h:mm:ss)
        s, u = get("Time")
        if s is not None:
            rec["elapsed_time_s"] = s.map(_hms_to_seconds).to_numpy()
            note("Time", "elapsed_time_s", u, "h:mm:ss.ss → 초")
        # Cycle
        s, u = get("Cycle")
        if s is None:
            raise ParseError("Cycle 컬럼이 없습니다.")
        rec["cycle"] = _to_num(s)
        note("Cycle", "cycle", u, "그대로 (원본 cycle 번호)")
        # Mode -> block
        s, u = get("Mode")
        if s is not None:
            rec["block"] = _to_num(s)
            note("Mode", "block", u, "그대로 (프로토콜 블록 번호로 보임 — step 번호 아님)")
        # State
        s, u = get("State")
        raw_state = s.astype(str).str.strip()
        mapped = raw_state.str.lower().map(STATE_MAP)
        unknown = sorted(set(raw_state[mapped.isna()]))
        if unknown:
            warns.append(Warn("warning", "unknown_state", f"알 수 없는 State 값: {unknown} → 'unknown' 처리", cell_id))
        rec["state"] = mapped.fillna("unknown").to_numpy()
        rec["state_raw"] = raw_state.to_numpy()
        note("State", "state", u, "Charge→charge, Discharge→discharge, Rest/Cha-Rest/Dis-Rest→rest (원문은 state_raw 보존)")
        # Cycle Time / Mode Time
        for src, dst in (("Cycle Time", "cycle_time_s"), ("Mode Time", "step_time_s")):
            s, u = get(src)
            if s is not None:
                k = _UNIT_TO_SECONDS.get(u.lower())
                if k is None:
                    warns.append(Warn("warning", "unit_unknown", f"{src} 단위 '{u}' 를 알 수 없어 변환하지 않음", cell_id))
                    k = 1.0
                rec[dst] = _to_num(s) * k
                note(src, dst, u, f"× {k:g} → 초")
        # Voltage
        s, u = get("Voltage")
        if s is None:
            raise ParseError("Voltage 컬럼이 없습니다.")
        k = _UNIT_TO_V.get(u.lower())
        if k is None:
            raise ParseError(f"Voltage 단위 '{u}' 를 알 수 없습니다.")
        rec["voltage_V"] = _to_num(s) * k
        note("Voltage", "voltage_V", u, f"× {k:g} → V")
        # Capacity
        s, u = get("Capacity")
        if s is None:
            raise ParseError("Capacity 컬럼이 없습니다.")
        k = _UNIT_TO_MAH.get(u.lower())
        if k is None:
            raise ParseError(f"Capacity 단위 '{u}' 를 알 수 없습니다.")
        cap = _to_num(s) * k
        rec["capacity_mAh"] = cap
        note("Capacity", "capacity_mAh", u, f"× {k:g} → mAh (단계별 용량, Charge/Discharge 시작 시 0 리셋)")
        st = rec["state"].to_numpy()
        rec["charge_capacity_mAh"] = np.where(st == STATE_CHARGE, cap, np.nan)
        rec["discharge_capacity_mAh"] = np.where(st == STATE_DISCHARGE, cap, np.nan)
        note("Capacity", "charge_capacity_mAh / discharge_capacity_mAh", u, "state 에 따라 분리, 그 외 NaN", "derived")
        # 선택적 측정 컬럼 (없으면 absent 로 기록)
        for src, dst, table in (("Current", "current_A", {"a": 1.0, "ma": 1e-3, "ua": 1e-6}),
                                ("Temperature", "temperature_C", {"c": 1.0, "℃": 1.0, "degc": 1.0}),
                                ("Energy", "energy_Wh", {"wh": 1.0, "mwh": 1e-3})):
            s, u = get(src)
            if s is not None and u.lower() in table:
                rec[dst] = _to_num(s) * table[u.lower()]
                note(src, dst, u, f"× {table[u.lower()]:g}")
            else:
                prov[dst] = "absent"
                mapping.append({"원본 컬럼": "(없음)", "원본 단위": "-", "표준 컬럼": dst, "변환": "파일에 없음 → NaN", "구분": "absent"})
        used = {"Time", "Cycle", "Mode", "State", "Cycle Time", "Mode Time", "Voltage", "Capacity", "Current", "Temperature", "Energy"}
        for h, u in zip(header, units):
            if h not in used:
                mapping.append({"원본 컬럼": h, "원본 단위": u or "-", "표준 컬럼": "-", "변환": "매핑 안 됨 (원본 표에서 확인 가능)", "구분": "unmapped"})

        # 내부 고유 식별자
        _assign_ids(rec)
        _quality_checks(rec, warns, cell_id)

        # 요약 파일
        summary = None
        files = [cont]
        if cyc.is_file():
            try:
                summary = self._parse_summary(cyc, warns, cell_id)
                files.append(cyc)
            except ParseError as e:
                warns.append(Warn("warning", "summary_unreadable", f"{CYC_NAME} 를 읽지 못함: {e}", cell_id))
        else:
            warns.append(Warn("info", "summary_missing", f"{CYC_NAME} 없음 — 연속 기록만으로 계산합니다.", cell_id))

        meta = dict(lay["meta"])
        if lay["channel"]:
            meta["Channel"] = lay["channel"]
        if "Weight[g]" in meta:
            warns.append(Warn("info", "weight_meta",
                              f"파일 메타데이터 Weight[g]={meta['Weight[g]']} — 의미가 확인되지 않아 질량으로 사용하지 않습니다.", cell_id))
        warns.append(Warn("info", "no_current", "측정 전류 컬럼이 없습니다. 전류는 ΔQ/Δt 계산값으로만 제공됩니다.", cell_id)
                     if prov.get("current_A") == "absent" else Warn("info", "current_ok", "측정 전류 컬럼 사용", cell_id))

        preview = raw.copy()
        preview.insert(0, "원본 행", rec["source_row"].astype(int).to_numpy())
        return ParseResult(
            parser_name=self.name, parser_version=self.version, records=rec, summary=summary,
            metadata=meta, column_mapping=mapping, provenance=prov, warnings=warns,
            source_files=[str(f) for f in files], vendor="미확정",
            vendor_evidence="파일 내에 제조사명이 없음. 파일명(ContinuationData/CycleData), 'Examination name', "
                            "'Cha-Rest/Dis-Rest' 표기만 확인됨.",
            raw_preview=preview,
        )

    def _parse_summary(self, path: Path, warns: list[Warn], cell_id: str) -> pd.DataFrame:
        lay = _read_layout(path)
        header, units = lay["header"], lay["units"]
        body = [(r + [""] * len(header))[:len(header)] for r in lay["rows"][lay["data_idx"]:] if any(c.strip() for c in r)]
        raw = pd.DataFrame(body, columns=_dedupe(header))
        out = pd.DataFrame()
        out["source_row"] = np.arange(len(raw)) + lay["data_idx"] + 1
        out["cycle"] = _to_num(raw.iloc[:, _col(header, "Cycle")])
        i = _col(header, "Mode")
        out["block"] = _to_num(raw.iloc[:, i]) if i is not None else np.nan
        out["state"] = raw.iloc[:, _col(header, "State")].astype(str).str.strip().str.lower().map(STATE_MAP).fillna("unknown")
        i = _col(header, "Capacity")
        if i is None:
            raise ParseError("요약 파일에 Capacity 컬럼이 없습니다.")
        k = _UNIT_TO_MAH.get(units[i].lower())
        if k is None:
            raise ParseError(f"요약 Capacity 단위 '{units[i]}' 를 알 수 없습니다.")
        out["capacity_mAh"] = _to_num(raw.iloc[:, i]) * k
        i = _col(header, "Average Voltage")
        out["average_voltage_V"] = _to_num(raw.iloc[:, i]) * _UNIT_TO_V.get(units[i].lower(), np.nan) if i is not None else np.nan
        i = _col(header, "Mode Time")
        out["step_time_s"] = raw.iloc[:, i].map(_hms_to_seconds) if i is not None else np.nan
        i = _col(header, "Time", 0)
        out["end_time_s"] = raw.iloc[:, i].map(_hms_to_seconds) if i is not None else np.nan
        return out


def _read_layout_head(path: Path) -> bool:
    with open(path, "r", encoding="latin-1") as fh:
        head = [next(fh, "") for _ in range(60)]
    return any(l.startswith("Time,") and ",Cycle," in l and ",State," in l for l in head)


def _dedupe(header: list[str]) -> list[str]:
    seen, out = {}, []
    for h in header:
        if h in seen:
            seen[h] += 1
            out.append(f"{h} ({seen[h]})")
        else:
            seen[h] = 1
            out.append(h)
    return out


def _assign_ids(rec: pd.DataFrame) -> None:
    """segment_id: (cycle, block, state_raw) 가 바뀔 때마다 증가하는 연속 구간 번호.
    cycle_uid: 원본 cycle 번호가 바뀔 때마다 증가 — 번호 리셋/재사용에도 고유.
    step: cycle_uid 안에서의 segment 순번 (1부터)."""
    key = rec[["cycle", "block", "state_raw"]]
    change = (key != key.shift()).any(axis=1)
    rec["segment_id"] = change.cumsum().astype(int)
    cyc_change = rec["cycle"] != rec["cycle"].shift()
    rec["cycle_uid"] = cyc_change.cumsum().astype(int)
    first_seg = rec.groupby("cycle_uid")["segment_id"].transform("min")
    rec["step"] = (rec["segment_id"] - first_seg + 1).astype(int)


def _quality_checks(rec: pd.DataFrame, warns: list[Warn], cell_id: str) -> None:
    for c in ("cycle", "voltage_V", "capacity_mAh", "elapsed_time_s"):
        n = int(rec[c].isna().sum())
        if n:
            warns.append(Warn("warning", "nan_values", f"{c} 에 숫자로 읽히지 않는 값 {n}개 (NaN 처리)", cell_id))
    t = rec["elapsed_time_s"].to_numpy()
    back = int(np.sum(np.diff(t) < 0))
    if back:
        warns.append(Warn("warning", "time_backward", f"누적 시간이 뒤로 가는 지점 {back}곳", cell_id))
    # 완전 중복 행 (segment 경계의 같은 시각 행은 state 가 달라 중복이 아님)
    dup = int(rec.duplicated(subset=["elapsed_time_s", "cycle", "block", "state_raw", "step_time_s", "voltage_V", "capacity_mAh"]).sum())
    if dup:
        warns.append(Warn("warning", "duplicate_rows", f"완전히 동일한 기록 {dup}행 (제거하지 않음)", cell_id))
    # cycle 번호 리셋/누락/재등장
    seq = rec.groupby("cycle_uid")["cycle"].first().to_numpy()
    if len(seq) != len(set(seq)):
        warns.append(Warn("warning", "cycle_reuse", "같은 cycle 번호가 떨어진 구간에 다시 나타납니다 (번호 리셋 가능). 내부 cycle_uid 로 구분합니다.", cell_id))
    d = np.diff(seq)
    if np.any(d < 0):
        warns.append(Warn("warning", "cycle_reset", f"cycle 번호가 감소하는 지점 {int(np.sum(d < 0))}곳", cell_id))
    gaps = [(int(a), int(b)) for a, b in zip(seq[:-1], seq[1:]) if b - a > 1]
    if gaps:
        warns.append(Warn("warning", "cycle_gap", f"cycle 번호 누락 구간: {gaps[:10]}", cell_id))
    # 기록 간격 큰 공백
    for seg, g in rec.groupby("segment_id"):
        dt = np.diff(g["elapsed_time_s"].to_numpy())
        if len(dt) > 5:
            med = np.median(dt)
            if med > 0 and dt.max() > 10 * med:
                warns.append(Warn("warning", "record_gap",
                                  f"cycle {int(g['cycle'].iloc[0])} {g['state_raw'].iloc[0]} 구간에 기록 공백 (최대 {dt.max():.0f}s, 중앙값 {med:.0f}s)", cell_id))


register(ContinuationCsvParser())
