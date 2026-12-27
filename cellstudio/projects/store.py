"""프로젝트 저장/복원 (JSON).

저장 내용: 셀별 설정·원본 경로·fingerprint·parser 버전·선택 cycle·정규화/계산 설정·
Origin preset·그래프 구성·생성 결과와 최신 여부.
분석 결과 자체는 저장하지 않고, 열 때 원본에서 다시 계산한다(원본이 바뀌면 fingerprint 로 알린다).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..calculations.core import Analysis
from ..models.schema import AnalysisSettings, CellMeta, ParseResult
from ..origin.preset import default_preset, merged

PROJECT_VERSION = 1
import sys as _sys

# 단독 실행형에서는 exe 가 있는 폴더, 개발 환경에서는 저장소 루트
APP_ROOT = Path(_sys.executable).parent if getattr(_sys, "frozen", False) else Path(__file__).resolve().parents[2]


@dataclass
class CellState:
    cell_id: str
    source_path: str
    meta: CellMeta = field(default_factory=CellMeta)
    settings: AnalysisSettings = field(default_factory=AnalysisSettings)
    fingerprint: dict = field(default_factory=dict)
    parser_name: str = ""
    parser_version: str = ""
    checked: bool = True
    # 실행 중 상태 (저장 안 함)
    parsed: Optional[ParseResult] = None
    analysis: Optional[Analysis] = None
    error: str = ""
    source_changed: bool = False

    @property
    def missing(self) -> bool:
        return not Path(self.source_path).exists()

    def to_dict(self) -> dict:
        return {"cell_id": self.cell_id, "source_path": self.source_path, "meta": self.meta.to_dict(),
                "settings": self.settings.to_dict(), "fingerprint": self.fingerprint,
                "parser_name": self.parser_name, "parser_version": self.parser_version, "checked": self.checked}

    @classmethod
    def from_dict(cls, d: dict) -> "CellState":
        return cls(cell_id=d.get("cell_id", ""), source_path=d.get("source_path", ""),
                   meta=CellMeta.from_dict(d.get("meta", {})), settings=AnalysisSettings.from_dict(d.get("settings", {})),
                   fingerprint=d.get("fingerprint", {}), parser_name=d.get("parser_name", ""),
                   parser_version=d.get("parser_version", ""), checked=d.get("checked", True))


@dataclass
class Project:
    path: Optional[Path] = None
    cells: list[CellState] = field(default_factory=list)
    preset: dict = field(default_factory=default_preset)
    graph_kinds: list[str] = field(default_factory=lambda: ["voltage", "dqdv", "capacity", "ce", "retention", "rate"])
    overlay: bool = False
    origin_result: dict = field(default_factory=dict)   # {"project": path, "hash": ..., "generated_at": ..., "images": {...}}
    created: float = field(default_factory=time.time)
    _session_id: str = field(default_factory=lambda: time.strftime("%Y%m%d_%H%M%S"))

    # ---- 경로
    @property
    def name(self) -> str:
        if not self.path:
            return "제목 없음"
        stem = self.path.stem
        return stem[:-7] if stem.lower().endswith(".csproj") else stem

    def output_root(self) -> Path:
        """프로젝트별 출력 폴더. 저장 전에는 앱 outputs/untitled_<세션> 을 쓴다."""
        if self.path:
            return self.path.parent / f"{self.name}_outputs"
        return APP_ROOT / "outputs" / f"untitled_{self._session_id}"

    def origin_dir(self) -> Path:
        return self.output_root() / "origin"

    def cell(self, cell_id: str) -> Optional[CellState]:
        return next((c for c in self.cells if c.cell_id == cell_id), None)

    def unique_cell_id(self, base: str) -> str:
        ids = {c.cell_id for c in self.cells}
        if base not in ids:
            return base
        i = 2
        while f"{base} ({i})" in ids:
            i += 1
        return f"{base} ({i})"

    # ---- 최신 여부
    def state_hash(self) -> str:
        """Origin 산출물에 영향을 주는 모든 설정의 해시."""
        payload = {"cells": [c.to_dict() for c in self.cells if c.checked], "preset": self.preset,
                   "kinds": self.graph_kinds, "overlay": self.overlay}
        return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:16]

    def origin_status(self) -> str:
        """none | fresh | stale | missing"""
        r = self.origin_result
        if not r or not r.get("project"):
            return "none"
        if not Path(r["project"]).exists():
            return "missing"
        return "fresh" if r.get("hash") == self.state_hash() else "stale"

    # ---- 저장/열기
    def to_dict(self) -> dict:
        return {"cellstudio_project": PROJECT_VERSION, "created": self.created, "saved": time.time(),
                "cells": [c.to_dict() for c in self.cells], "preset": self.preset,
                "graph_kinds": self.graph_kinds, "overlay": self.overlay, "origin_result": self.origin_result}

    def save(self, path=None) -> Path:
        old_root = self.output_root()
        if path:
            self.path = Path(path)
        if not self.path:
            raise ValueError("저장 경로가 없습니다.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)
        _ = old_root
        return self.path

    @classmethod
    def load(cls, path) -> "Project":
        path = Path(path)
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as e:
            raise ValueError(f"프로젝트 파일을 읽을 수 없습니다: {e}")
        if "cellstudio_project" not in d:
            raise ValueError("Cell Studio 프로젝트 파일이 아닙니다.")
        p = cls(path=path)
        p.cells = [CellState.from_dict(c) for c in d.get("cells", [])]
        p.preset = merged(d.get("preset"))
        p.graph_kinds = d.get("graph_kinds", p.graph_kinds)
        p.overlay = bool(d.get("overlay", False))
        p.origin_result = d.get("origin_result", {})
        p.created = d.get("created", time.time())
        return p


def safe_filename(text: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", text).strip() or "project"
