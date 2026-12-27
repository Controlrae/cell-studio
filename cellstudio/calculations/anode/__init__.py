"""Anode half-cell: 장비 기준 방전(리튬화)이 먼저인 경우가 일반적이므로
CE = Q_charge / Q_discharge 를 권장 기본값으로 둔다. (일반 지식 — 실제 장비 부호 규약은 사용자가 확인)"""
DEFAULTS = {"ce_definition": "chg/dchg"}
DESCRIPTION = "CE = 충전 용량 / 방전 용량 (장비 부호 규약 확인 필요)"
