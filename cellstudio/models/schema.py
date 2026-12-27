"""내부 표준 데이터 모델.

원칙
- 누락은 0이 아니라 NaN/None.
- 측정값(measured) / 계산값(derived) / 사용자 입력(user) 을 provenance 로 구분.
- 원본 cycle 번호(cycle)와 내부 고유 식별자(cycle_uid, segment_id)를 분리.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Optional

import pandas as pd

# 연속 기록 표준 컬럼. 파서는 가진 것만 채우고 나머지는 NaN 으로 둔다.
RECORD_COLUMNS = [
    "cell_id", "source_file", "source_row",
    "cycle", "cycle_uid", "block", "segment_id", "step", "state",
    "elapsed_time_s", "cycle_time_s", "step_time_s",
    "voltage_V", "current_A",
    "capacity_mAh", "charge_capacity_mAh", "discharge_capacity_mAh",
    "energy_Wh", "temperature_C",
]

STATE_CHARGE = "charge"
STATE_DISCHARGE = "discharge"
STATE_REST = "rest"
STATES = (STATE_CHARGE, STATE_DISCHARGE, STATE_REST)

NORMALIZATIONS = {
    "absolute": "절대값 (mAh)",
    "active_mass": "활물질 질량 기준 (mAh/g)",
    "electrode_mass": "전극 질량 기준 (mAh/g)",
    "area": "면적 기준 (mAh/cm²)",
}


@dataclass
class Warn:
    """데이터 품질/계산 경고."""
    level: str          # info | warning | error
    code: str
    message: str
    cell_id: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ParseResult:
    """파서 출력."""
    parser_name: str
    parser_version: str
    records: pd.DataFrame                 # RECORD_COLUMNS
    summary: Optional[pd.DataFrame]       # 장비 요약 파일(있으면). cycle,state,capacity_mAh,...
    metadata: dict[str, Any]              # 파일 헤더 메타데이터(원문 그대로)
    column_mapping: list[dict[str, str]]  # 원본컬럼 -> 표준컬럼, 단위, 변환, provenance
    provenance: dict[str, str]            # 표준컬럼 -> measured|derived|absent
    warnings: list[Warn] = field(default_factory=list)
    source_files: list[str] = field(default_factory=list)
    vendor: str = "미확정"
    vendor_evidence: str = ""
    raw_preview: Optional[pd.DataFrame] = None  # 원본 표(문자열 그대로)


@dataclass
class CellMeta:
    """셀별 사용자 입력. 값이 없으면 None — 임의 기본값을 넣지 않는다."""
    cell_id: str = ""
    electrode_role: str = ""            # cathode | anode | full-cell | ""(미지정)
    cell_type: str = ""
    counter_electrode: str = ""
    electrolyte: str = ""
    temperature_C: Optional[float] = None
    active_mass_mg: Optional[float] = None
    active_fraction: Optional[float] = None
    electrode_mass_mg: Optional[float] = None
    electrode_mass_definition: str = ""
    collector_mass_mg: Optional[float] = None
    area_cm2: Optional[float] = None
    loading_mg_cm2: Optional[float] = None
    thickness: Optional[float] = None
    thickness_unit: str = "µm"
    density: Optional[float] = None
    density_unit: str = "g/cm³"
    reference_capacity_mAh_g: Optional[float] = None
    one_c_definition: str = ""          # 사용자 서술
    one_c_current_mA: Optional[float] = None
    voltage_min_V: Optional[float] = None
    voltage_max_V: Optional[float] = None
    formation_cycles: Optional[int] = None
    formation_rate: str = ""
    rate_protocol_note: str = ""        # 사용자 정의 rate protocol 서술
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "CellMeta":
        known = {k: v for k, v in (d or {}).items() if k in cls.__dataclass_fields__}
        return cls(**known)


@dataclass
class AnalysisSettings:
    normalization: str = "absolute"
    selected_cycles: list[int] = field(default_factory=list)   # 빈 리스트 = 아직 선택 안 함
    excluded_cycles: list[int] = field(default_factory=list)
    reference_cycle: Optional[int] = None
    dqdv_bin_V: float = 0.005
    dqdv_window: int = 9
    dqdv_order: int = 2
    fade_fit_start: Optional[int] = None
    fade_fit_end: Optional[int] = None
    cv_voltage_tol_V: float = 0.003     # CV 판정: 최대전압 대비 허용 편차
    cv_current_drop: float = 0.97       # CV 판정: CC 전류 대비 이 비율 미만이면 감소로 봄
    ce_definition: str = "dchg/chg"     # 또는 "chg/dchg" (예: anode half-cell)
    capacity_source: str = "records"    # records(연속 기록 마지막 값) | summary(장비 요약 파일)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "AnalysisSettings":
        known = {k: v for k, v in (d or {}).items() if k in cls.__dataclass_fields__}
        return cls(**known)
