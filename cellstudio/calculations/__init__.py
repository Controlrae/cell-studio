"""계산 모듈.

core      : 전극 종류와 무관한 공통 계산
cathode / anode / full_cell : 전극 종류별 기본 정의(CE 방향 등)와 확장 지점
"""
from .core import (Analysis, Curve, Normalization, analyze, parse_cycle_text, default_cycle_selection,  # noqa: F401
                   multi_cell_stats, dqdv_branch, resolve_normalization, one_c_current_mA)
from . import cathode, anode, full_cell

ROLE_MODULES = {"cathode": cathode, "anode": anode, "full-cell": full_cell}


def role_defaults(role: str) -> dict:
    """전극 종류별 권장 기본 설정. 미지정이면 빈 dict."""
    mod = ROLE_MODULES.get(role)
    return dict(mod.DEFAULTS) if mod else {}
