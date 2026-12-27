"""원아테크(WonATech) 보고서 텍스트 파서: <base>_DC.txt (연속 기록) + <base>_CYC.txt (cycle 요약).

파일 구조
- cp949, 탭 구분, CRLF. .wrd 원본에서 내보낸 보고서.
- 머리말: 0행 "일반 데이터 보고서"(DC) / "사이클 데이터 보고서"(CYC), 이어서 "  * 키 : 값" 행들
  (시험 데이타 파일 …\\<base>.wrd, 테스트 기간, 데이터 개수, 조건 파일명 ….cyc, 단계 개수).
  그 뒤 "Index\\t…" 헤더 행, 그 다음부터 데이터. 행 번호는 하드코딩하지 않고 헤더를 내용으로 찾는다.
- 컬럼명은 "이름(단위)" 형식. 용량 Ah, 에너지 Wh.
- DC: State 컬럼 없음 → 측정 전류 부호로 판정. CC/CV 구분 표시 없음.
- 시간 "D:HH:MM:SS.sss" (맨 앞이 '일').
- |Q|(Ah): 휴지 step 에서 0 으로 리셋되고, 같은 방향으로 이어지는 step(예: 정전류 step → 전류가 줄어드는
  다음 step) 사이에서는 이어서 누적된다. Acc.Q(Ah) 는 부호 있는 누적값(리셋 없음).
- 일부 셀은 _CYC.txt 만 있다 (연속 기록 없음 → cycle 지표만 가능).
- 파일 안에 제조사명은 없다. 제조사는 장비 사용자의 확인 기준.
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
from .continuation_csv import _dedupe, _quality_checks

_FILE_RE = re.compile(r"^(?P<base>.+)_(?P<kind>DC|CYC)\.txt$", re.IGNORECASE)
_COL_RE = re.compile(r"^(?P<name>.*?)\((?P<unit>[^()]*)\)$")

_UNIT_TO_MAH = {"ah": 1000.0, "mah": 1.0, "uah": 1e-3, "µah": 1e-3}
_UNIT_TO_A = {"a": 1.0, "ma": 1e-3, "ua": 1e-6, "µa": 1e-6}
_UNIT_TO_V = {"v": 1.0, "mv": 1e-3}
_UNIT_TO_WH = {"wh": 1.0, "mwh": 1e-3}
_UNIT_TO_S = {"s": 1.0, "sec": 1.0}

VENDOR = "WonATech (원아테크)"
VENDOR_EVIDENCE = ("파일 안에 제조사명은 없음. 근거: 장비 사용자의 확인(원아테크 장비), 보고서 머리말 형식"
                   "('일반/사이클 데이터 보고서', '시험 데이타 파일 : …\\<base>.wrd', '조건 파일명 : ….cyc'), "
                   "_DC/_CYC 파일명 쌍. (.wrd/.cyc 가 원아테크 WBCS 형식이라는 점은 일반 지식(문헌 미확인))")


# ---------------------------------------------------------------- 파일 단위 도우미
def _split_name(p: Path) -> Optional[tuple[str, str]]:
    m = _FILE_RE.match(p.name)
    return (m.group("base"), m.group("kind").upper()) if m else None


def _pair(folder: Path, base: str) -> tuple[Optional[Path], Optional[Path]]:
    dc = cyc = None
    for f in folder.iterdir():
        s = _split_name(f) if f.is_file() else None
        if s and s[0] == base:
            if s[1] == "DC":
                dc = f
            else:
                cyc = f
    return dc, cyc


def _head_ok(p: Path) -> bool:
    """앞부분 60행 안에 'Index\\t' 로 시작하고 Cycle_No. 를 포함한 헤더가 있는가."""
    try:
        with open(p, "r", encoding="cp949", errors="replace") as fh:
            for _ in range(60):
                line = fh.readline()
                if not line:
                    break
                if line.startswith("Index\t") and "Cycle_No." in line:
                    return True
    except OSError:
        return False
    return False


def _bases(folder: Path) -> dict[str, dict[str, Path]]:
    out: dict[str, dict[str, Path]] = {}
    for f in sorted(folder.iterdir()):
        s = _split_name(f) if f.is_file() else None
        if s:
            out.setdefault(s[0], {})[s[1]] = f
    return out


def _parse_time(s) -> float:
    """'D:HH:MM:SS.sss' → 초. 'H:MM:SS' 또는 숫자도 허용. 그 외 NaN."""
    try:
        parts = str(s).strip().split(":")
        if len(parts) == 4:
            return int(parts[0]) * 86400 + int(parts[1]) * 3600 + int(parts[2]) * 60 + float(parts[3])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        if len(parts) == 1 and parts[0]:
            return float(parts[0])
    except (ValueError, TypeError):
        pass
    return float("nan")


def _to_num(values) -> np.ndarray:
    return pd.to_numeric(pd.Series(values, dtype="object").str.strip(), errors="coerce").to_numpy(dtype=float)


def _read_report(path: Path) -> dict:
    """머리말/헤더/데이터를 읽는다. 헤더 행은 내용('Index\\t' + 'Cycle_No.')으로 찾는다."""
    for enc in ("cp949", "utf-8-sig"):
        try:
            with open(path, "r", encoding=enc, newline="") as fh:
                rows = list(csv.reader(fh, delimiter="\t"))
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover
        raise ParseError(f"인코딩을 판별할 수 없습니다: {path.name}")
    hidx = next((i for i, r in enumerate(rows[:200]) if r and r[0].strip() == "Index" and
                 any(c.strip() == "Cycle_No." for c in r)), None)
    if hidx is None:
        raise ParseError(f"헤더 행(Index, Cycle_No., …)을 찾지 못했습니다: {path.name}")
    meta: dict[str, str] = {}
    title = ""
    for r in rows[:hidx]:
        line = "\t".join(r).strip()
        if not line:
            continue
        if line.startswith("*"):
            k, _, v = line.lstrip("*").partition(":")
            meta[k.strip()] = v.strip()
        elif not title:
            title = line
    header_raw = [c.strip() for c in rows[hidx]]
    names, units = [], []
    for h in header_raw:
        m = _COL_RE.match(h)
        names.append(m.group("name").strip() if m else h)
        units.append(m.group("unit").strip() if m else "")
    body = [r for r in rows[hidx + 1:] if any(c.strip() for c in r)]
    return dict(title=title, meta=meta, header=header_raw, names=names, units=units,
                header_idx=hidx, data_idx=hidx + 1, body=body, encoding=enc)


def _frame(rep: dict, warns: list[Warn], cell_id: str, fname: str) -> pd.DataFrame:
    width = len(rep["header"])
    body = rep["body"]
    # 행 끝의 빈 칸 하나 정도 차이는 흔함 → 길이를 맞춘다. 실제로 값이 넘치는 행만 경고.
    over = [i for i, r in enumerate(body) if len(r) > width and any(c.strip() for c in r[width:])]
    short = [i for i, r in enumerate(body) if len(r) < width]
    if over or short:
        first = (over + short)[0]
        warns.append(Warn("warning", "ragged_rows",
                          f"{fname}: 열 개수가 헤더와 다른 행 {len(over) + len(short)}개 "
                          f"(첫 행: 원본 {rep['data_idx'] + first + 1}행). 부족한 값은 NaN 처리.", cell_id))
    body = [(r + [""] * width)[:width] for r in body]
    return pd.DataFrame(body, columns=_dedupe(rep["header"]))


def _col(rep: dict, name: str) -> Optional[int]:
    return next((i for i, n in enumerate(rep["names"]) if n == name), None)


def _check_count(rep: dict, n: int, warns: list[Warn], cell_id: str, fname: str) -> None:
    v = rep["meta"].get("데이터 개수", "")
    try:
        declared = int(v)
    except ValueError:
        return
    if declared < 0:   # 머리말에 '-1' 로 기록되는 경우가 있음 → 비교하지 않는다
        return
    # CYC 의 '데이터 개수'는 연속 기록 행 수로 보이므로(CYC/DC 머리말 값 동일) DC 에서만 비교한다.
    if declared != n:
        warns.append(Warn("warning", "row_count_mismatch",
                          f"{fname}: 머리말 '데이터 개수 : {declared}' 와 읽은 데이터 행 수 {n} 가 다릅니다.", cell_id))


# ---------------------------------------------------------------- 파서
class WonatechParser(ParserBase):
    name = "wonatech_txt"
    version = "1.0"
    description = "원아테크(WonATech) 보고서 텍스트 <base>_DC.txt / <base>_CYC.txt"

    # --- 대상 판별
    def detect(self, path: Path) -> float:
        path = Path(path)
        if path.is_file():
            return 0.9 if _split_name(path) and _head_ok(path) else 0.0
        if path.is_dir():
            for files in _bases(path).values():
                f = files.get("DC") or files.get("CYC")
                if _head_ok(f):
                    return 0.9
        return 0.0

    def cells(self, path: Path) -> list[Path]:
        """셀 하나 = base 하나. 대표 경로는 _DC.txt (없으면 _CYC.txt)."""
        path = Path(path)
        if path.is_file():
            s = _split_name(path)
            if not s:
                return []
            dc, cyc = _pair(path.parent, s[0])
            return [dc or cyc]
        out = []
        for files in _bases(path).values():
            f = files.get("DC") or files.get("CYC")
            if _head_ok(f):
                out.append(f)
        return out

    def cell_name(self, path: Path) -> str:
        s = _split_name(Path(path))
        return s[0] if s else Path(path).name

    # --- 읽기
    def _resolve(self, path: Path) -> tuple[str, Optional[Path], Optional[Path]]:
        path = Path(path)
        if path.is_file():
            s = _split_name(path)
            if not s:
                raise ParseError(f"파일명이 <이름>_DC.txt / <이름>_CYC.txt 형식이 아닙니다: {path.name}")
            dc, cyc = _pair(path.parent, s[0])
            return s[0], dc, cyc
        bases = _bases(path)
        if not bases:
            raise ParseError(f"_DC.txt / _CYC.txt 파일이 없습니다: {path}")
        if len(bases) > 1:
            raise ParseError(f"폴더에 셀(base 이름)이 {len(bases)}개 있습니다: {', '.join(bases)} — 파일 단위로 지정하세요.")
        base, files = next(iter(bases.items()))
        return base, files.get("DC"), files.get("CYC")

    def parse(self, path: Path, cell_id: Optional[str] = None) -> ParseResult:
        base, dc, cyc = self._resolve(path)
        cell_id = cell_id or base
        warns: list[Warn] = []
        files: list[Path] = []
        meta: dict = {}
        summary = None
        if cyc is not None:
            try:
                summary, cyc_rep, cyc_raw = self._parse_summary(cyc, warns, cell_id)
                files.append(cyc)
                meta.update({f"[CYC] {k}": v for k, v in cyc_rep["meta"].items()})
                meta["[CYC] 보고서"] = cyc_rep["title"]
            except ParseError as e:
                if dc is None:
                    raise
                warns.append(Warn("warning", "summary_unreadable", f"{cyc.name} 를 읽지 못함: {e}", cell_id))
        else:
            warns.append(Warn("info", "summary_missing", f"{base}_CYC.txt 없음 — 연속 기록만으로 계산합니다.", cell_id))

        if dc is not None:
            rec, mapping, prov, raw, rep = self._parse_records(dc, cell_id, warns)
            files.insert(0, dc)
            meta.update({f"[DC] {k}": v for k, v in rep["meta"].items()})
            meta["[DC] 보고서"] = rep["title"]
            preview = raw.copy()
            preview.insert(0, "원본 행", rec["source_row"].astype(int).to_numpy())
        else:
            rec = empty_records(0)
            rec["state_raw"] = pd.Series(dtype=object)
            mapping = [{"원본 컬럼": "(없음)", "원본 단위": "-", "표준 컬럼": "연속 기록 전체",
                        "변환": f"{base}_DC.txt 없음 → 연속 기록 0행", "구분": "absent"}]
            prov = {c: "absent" for c in ("voltage_V", "current_A", "capacity_mAh", "elapsed_time_s", "temperature_C", "energy_Wh")}
            warns.append(Warn("warning", "records_missing",
                              f"연속 기록 파일({base}_DC.txt)이 없습니다. 장비 요약(_CYC) 의 cycle 지표(용량·에너지·CE·마지막 전압)만 "
                              "제공하며, 전압 곡선·dQ/dV·CV 판정·DCIR·전류는 만들 수 없습니다 (대체하지 않음).", cell_id))
            preview = cyc_raw.copy()
            preview.insert(0, "원본 행", summary.drop_duplicates("source_row")["source_row"].astype(int).to_numpy())
        if summary is not None:
            mapping += self._summary_mapping
        wrd = next((v for k, v in meta.items() if k.endswith("시험 데이타 파일")), "")
        if wrd:
            meta["원본 .wrd (머리말 기재)"] = wrd

        return ParseResult(
            parser_name=self.name, parser_version=self.version, records=rec, summary=summary,
            metadata=meta, column_mapping=mapping, provenance=prov, warnings=warns,
            source_files=[str(f) for f in files], vendor=VENDOR, vendor_evidence=VENDOR_EVIDENCE,
            raw_preview=preview,
        )

    # --- 연속 기록 (_DC)
    def _parse_records(self, path: Path, cell_id: str, warns: list[Warn]):
        rep = _read_report(path)
        raw = _frame(rep, warns, cell_id, path.name)
        n = len(raw)
        if n == 0:
            raise ParseError(f"데이터 행이 없습니다: {path.name}")
        _check_count(rep, n, warns, cell_id, path.name)
        names, units = rep["names"], rep["units"]

        def get(name):
            i = _col(rep, name)
            return (None, "", "") if i is None else (raw.iloc[:, i], units[i], rep["header"][i])

        rec = empty_records(n)
        rec["cell_id"] = cell_id
        rec["source_file"] = path.name
        rec["source_row"] = np.arange(n) + rep["data_idx"] + 1  # 1-based 원본 행 번호
        mapping, prov, used = [], {}, set()

        def note(src, dst, unit, conv, kind="measured"):
            mapping.append({"원본 컬럼": src, "원본 단위": unit or "-", "표준 컬럼": dst, "변환": conv, "구분": kind})
            used.add(src)
            if dst and dst != "-":
                for d in dst.split(" / "):
                    prov[d] = kind

        def need(name, table, what):
            s, u, h = get(name)
            if s is None:
                raise ParseError(f"{path.name}: {name} 컬럼이 없습니다.")
            k = table.get(u.lower())
            if k is None:
                raise ParseError(f"{path.name}: {h} 의 단위 '{u}' 를 알 수 없습니다 ({what}).")
            return _to_num(s) * k, k, u, h

        # Index 연속성
        s, _, h = get("Index")
        if s is not None:
            idx = _to_num(s)
            d = np.diff(idx)
            if np.any(d != 1):
                warns.append(Warn("warning", "index_gap", f"{h} 이 1씩 증가하지 않는 지점 {int(np.sum(d != 1))}곳", cell_id))
            used.add(h)
        # 시간
        for src, dst in (("Test_Time", "elapsed_time_s"), ("Cycle_Time", "cycle_time_s"), ("Step_Time", "step_time_s")):
            s, u, h = get(src)
            if s is None:
                if dst == "elapsed_time_s":
                    raise ParseError(f"{path.name}: Test_Time 컬럼이 없습니다.")
                continue
            if u.lower() not in _UNIT_TO_S:
                warns.append(Warn("warning", "unit_unknown", f"{h} 단위 '{u}' 확인 필요", cell_id))
            rec[dst] = s.map(_parse_time).to_numpy(dtype=float)
            note(h, dst, u, "'일:시:분:초.sss' → 초 (헤더 단위 표기는 s)")
        # cycle / step
        s, u, h = get("Cycle_No.")
        rec["cycle"] = _to_num(s)
        note(h, "cycle", u, "그대로 (원본 cycle 번호)")
        s, u, h = get("Step_No.")
        if s is None:
            raise ParseError(f"{path.name}: Step_No. 컬럼이 없습니다.")
        rec["step"] = _to_num(s)
        note(h, "step", u, "그대로 (원본 step 번호 = 장비 조건 파일의 단계 번호)")
        # 전압 / 전류
        rec["voltage_V"], k, u, h = need("Voltage", _UNIT_TO_V, "전압")
        note(h, "voltage_V", u, f"× {k:g} → V")
        cur, k, u, h = need("Current", _UNIT_TO_A, "전류")
        rec["current_A"] = cur
        note(h, "current_A", u, f"× {k:g} → A (측정 전류, 부호: +충전 / −방전)")
        # 상태: Step 구간(같은 cycle·step 이 이어지는 행)별 전류 중앙값의 부호
        state, state_raw, mixed = _classify(rec["cycle"].to_numpy(), rec["step"].to_numpy(), cur)
        rec["state"] = state
        rec["state_raw"] = state_raw
        note("(Current 부호)", "state", "-", "Step 구간별 전류 중앙값 > 0 → charge, < 0 → discharge, = 0 → rest. "
             "원본에 State/CC·CV 표시 없음 (state_raw 에 'Step n: I>0' 형식으로 근거 보존)", "derived")
        if mixed:
            warns.append(Warn("warning", "mixed_sign_step",
                              f"한 Step 안에서 전류 부호가 섞인 구간 {len(mixed)}개 (예: {mixed[:5]}). "
                              "Step 전체를 중앙값 부호로 판정했습니다.", cell_id))
        _assign_ids(rec)
        # 용량: |Q| (step 단위 절대 용량)
        q, k, u, h = need("|Q|", _UNIT_TO_MAH, "용량")
        q_raw = q
        q, n_reset = _stitch_capacity(q, rec["segment_id"].to_numpy(), rec["step"].to_numpy())
        rec["capacity_mAh"] = q
        # 구간 기준점: 구간 직전 행의 |Q| 가 0 (장비 리셋이 기록으로 확인됨)이면 0, 아니면 NaN → 계산부는 첫 기록점 사용
        seg_ids = rec["segment_id"].to_numpy()
        start = np.r_[True, seg_ids[1:] != seg_ids[:-1]]
        prev_zero = np.r_[False, q_raw[:-1] == 0]
        base_at_start = np.where(start & prev_zero, 0.0, np.nan)
        rec["capacity_base_mAh"] = pd.Series(np.where(start, base_at_start, np.nan)).groupby(seg_ids).transform("first").to_numpy()
        n_base = int(np.sum(start & prev_zero))
        note("(|Q| 리셋 기록)", "capacity_base_mAh", "-",
             f"구간 직전 행의 |Q| 가 0 인 구간 {n_base}개는 기준점 0 (첫 기록점 이전 용량 포함), 나머지는 첫 기록점 기준", "derived")
        conv = f"× {k:g} → mAh (휴지 step 에서 0 리셋, 같은 방향 step 사이에서는 이어서 누적)"
        if n_reset:
            conv += f"; 같은 방향 연속 step 에서 리셋된 {n_reset}곳은 직전 값을 더해 이어 붙임(계산값)"
            warns.append(Warn("warning", "q_step_reset",
                              f"같은 방향으로 이어지는 step 사이에서 |Q| 가 리셋된 곳 {n_reset}곳 — 직전 값을 더해 이어 붙였습니다.", cell_id))
        note(h, "capacity_mAh", u, conv, "derived" if n_reset else "measured")
        st = rec["state"].to_numpy()
        rec["charge_capacity_mAh"] = np.where(st == STATE_CHARGE, q, np.nan)
        rec["discharge_capacity_mAh"] = np.where(st == STATE_DISCHARGE, q, np.nan)
        note(h, "charge_capacity_mAh / discharge_capacity_mAh", u, "state 에 따라 분리, 그 외 NaN", "derived")
        # 온도
        s, u, h = get("Temp.")
        if s is not None:
            t = _to_num(s)
            if np.all(np.nan_to_num(t) == 0):
                note(h, "temperature_C", u, "모든 값이 0.00 → 미측정으로 보고 NaN 처리 (해석) (원값은 원본 표에 보존)", "absent")
                warns.append(Warn("info", "temp_all_zero",
                                  f"{h} 값이 전부 0.00 입니다. 온도 센서 미연결로 보이므로(확인 필요) 온도로 사용하지 않습니다.", cell_id))
            else:
                rec["temperature_C"] = t
                note(h, "temperature_C", u, "그대로 ('C = °C)")
        else:
            prov["temperature_C"] = "absent"
        prov.setdefault("energy_Wh", "absent")
        mapping.append({"원본 컬럼": "(없음)", "원본 단위": "-", "표준 컬럼": "energy_Wh",
                        "변환": "연속 기록에 에너지 컬럼 없음 → NaN (cycle 에너지는 ∫V dQ 계산, 장비 값은 _CYC 요약)", "구분": "absent"})
        for h, u in zip(rep["header"], units):
            if h not in used:
                extra = " — 부호 있는 누적 용량" if h.startswith("Acc.Q") else ""
                mapping.append({"원본 컬럼": h, "원본 단위": u or "-", "표준 컬럼": "-",
                                "변환": f"매핑 안 됨 (원본 표에서 확인 가능){extra}", "구분": "unmapped"})

        _quality_checks(rec, warns, cell_id)
        if prov.get("current_A") == "measured":
            warns.append(Warn("info", "current_ok", "측정 전류 컬럼(Current) 사용", cell_id))
        return rec, mapping, prov, raw, rep

    # --- cycle 요약 (_CYC)
    _summary_mapping = [
        {"원본 컬럼": "[CYC] Chg.Q / Dischg.Q", "원본 단위": "Ah", "표준 컬럼": "summary.capacity_mAh",
         "변환": "× 1000 → mAh (장비 요약값)", "구분": "device"},
        {"원본 컬럼": "[CYC] Chg.E / Dischg.E", "원본 단위": "Wh", "표준 컬럼": "summary.energy_Wh",
         "변환": "그대로 (장비 에너지 값)", "구분": "device"},
        {"원본 컬럼": "[CYC] C_Eff. / E_Eff.", "원본 단위": "%", "표준 컬럼": "summary.device_C_eff_pct / device_E_eff_pct",
         "변환": "그대로 (장비가 계산한 효율, 참고용)", "구분": "device"},
        {"원본 컬럼": "[CYC] Chg.Q_s / Dischg.Q_s", "원본 단위": "Ah/g", "표준 컬럼": "summary.device_Q_specific_Ah_g",
         "변환": "그대로 — 장비에 입력된 질량 기준 장비 계산값. CellStudio 정규화(사용자 질량)에는 쓰지 않음", "구분": "device"},
    ]

    def _parse_summary(self, path: Path, warns: list[Warn], cell_id: str):
        rep = _read_report(path)
        raw = _frame(rep, warns, cell_id, path.name)
        if len(raw) == 0:
            raise ParseError(f"요약 데이터 행이 없습니다: {path.name}")
        units = rep["units"]

        def num(name, table=None):
            i = _col(rep, name)
            if i is None:
                return np.full(len(raw), np.nan), None
            v = _to_num(raw.iloc[:, i])
            if table is None:
                return v, units[i]
            k = table.get(units[i].lower())
            if k is None:
                raise ParseError(f"{path.name}: {rep['header'][i]} 의 단위 '{units[i]}' 를 알 수 없습니다.")
            return v * k, units[i]

        cyc, _ = num("Cycle_No.")
        if _col(rep, "Chg.Q") is None or _col(rep, "Dischg.Q") is None:
            raise ParseError(f"{path.name}: Chg.Q / Dischg.Q 컬럼이 없습니다.")
        qc, _ = num("Chg.Q", _UNIT_TO_MAH)
        qd, _ = num("Dischg.Q", _UNIT_TO_MAH)
        ec, _ = num("Chg.E", _UNIT_TO_WH) if _col(rep, "Chg.E") is not None else (np.full(len(raw), np.nan), None)
        ed, _ = num("Dischg.E", _UNIT_TO_WH) if _col(rep, "Dischg.E") is not None else (np.full(len(raw), np.nan), None)
        ceff, _ = num("C_Eff.")
        eeff, _ = num("E_Eff.")
        vmax, _ = num("Max.V", _UNIT_TO_V) if _col(rep, "Max.V") is not None else (np.full(len(raw), np.nan), None)
        vlc, _ = num("Chg.LastV", _UNIT_TO_V) if _col(rep, "Chg.LastV") is not None else (np.full(len(raw), np.nan), None)
        vld, _ = num("Dischg.LastV", _UNIT_TO_V) if _col(rep, "Dischg.LastV") is not None else (np.full(len(raw), np.nan), None)
        qsc, _ = num("Chg.Q_s")
        qsd, _ = num("Dischg.Q_s")
        src = np.arange(len(raw)) + rep["data_idx"] + 1
        common = dict(source_row=src, cycle=cyc, device_C_eff_pct=ceff, device_E_eff_pct=eeff, max_voltage_V=vmax)
        chg = pd.DataFrame(dict(common, state=STATE_CHARGE, capacity_mAh=qc, energy_Wh=ec, last_voltage_V=vlc,
                                device_Q_specific_Ah_g=qsc))
        dch = pd.DataFrame(dict(common, state=STATE_DISCHARGE, capacity_mAh=qd, energy_Wh=ed, last_voltage_V=vld,
                                device_Q_specific_Ah_g=qsd))
        out = pd.concat([chg, dch]).sort_values(["source_row", "state"], kind="stable").reset_index(drop=True)
        if len(set(cyc[np.isfinite(cyc)])) != int(np.isfinite(cyc).sum()):
            warns.append(Warn("warning", "summary_cycle_dup", f"{path.name}: 같은 Cycle_No. 가 여러 행에 있습니다.", cell_id))
        return out, rep, raw


# ---------------------------------------------------------------- 내부 함수
def _runs(cycle: np.ndarray, step: np.ndarray) -> np.ndarray:
    """같은 (cycle, step) 이 이어지는 구간 번호 (0부터)."""
    c = pd.Series(cycle)
    s = pd.Series(step)
    change = (c != c.shift()) | (s != s.shift())
    return (change.cumsum() - 1).to_numpy()


def _classify(cycle: np.ndarray, step: np.ndarray, cur: np.ndarray):
    run = _runs(cycle, step)
    med = pd.Series(cur).groupby(run).transform("median").to_numpy()
    state = np.where(med > 0, STATE_CHARGE, np.where(med < 0, STATE_DISCHARGE, STATE_REST))
    state = np.where(np.isfinite(med), state, "unknown")
    sign = np.where(med > 0, "I>0", np.where(med < 0, "I<0", "I=0"))
    step_txt = pd.Series(step).map(lambda x: str(int(x)) if np.isfinite(x) else "?").to_numpy()
    state_raw = np.char.add(np.char.add(np.char.add("Step ", step_txt.astype(str)), ": "), sign)
    # 부호가 섞인 Step 구간 (0 은 섞인 것으로 보지 않음)
    df = pd.DataFrame({"run": run, "pos": cur > 0, "neg": cur < 0, "cycle": cycle, "step": step})
    g = df.groupby("run").agg(pos=("pos", "any"), neg=("neg", "any"), cycle=("cycle", "first"), step=("step", "first"))
    mixed = [f"cycle {int(r.cycle)} step {int(r.step)}" for r in g.itertuples() if r.pos and r.neg]
    return state, state_raw, mixed


def _assign_ids(rec: pd.DataFrame) -> None:
    """segment_id: (cycle, state) 가 바뀔 때마다 증가 — 같은 방향으로 이어지는 step(예: 정전류 → 전류 감소 step)은
    하나의 충전/방전 구간으로 묶는다 (|Q| 가 이 사이에서 이어서 누적된다).
    cycle_uid: 원본 cycle 번호가 바뀔 때마다 증가. step 은 원본 Step_No. 를 유지한다."""
    key = rec[["cycle", "state"]]
    change = (key != key.shift()).any(axis=1)
    rec["segment_id"] = change.cumsum().astype(int)
    cyc_change = rec["cycle"] != rec["cycle"].shift()
    rec["cycle_uid"] = cyc_change.cumsum().astype(int)


def _stitch_capacity(q: np.ndarray, seg: np.ndarray, step: np.ndarray) -> tuple[np.ndarray, int]:
    """같은 segment 안에서 step 이 바뀔 때 |Q| 가 줄어들면(리셋) 직전 값을 더해 이어 붙인다."""
    q = q.copy()
    n = 0
    offset = 0.0
    for i in range(1, len(q)):
        if seg[i] != seg[i - 1]:
            offset = 0.0
        elif step[i] != step[i - 1] and np.isfinite(q[i]) and np.isfinite(q[i - 1]) and q[i] + offset < q[i - 1] - 1e-9:
            offset = q[i - 1]
            n += 1
        if offset:
            q[i] = q[i] + offset
    return q, n


register(WonatechParser())
