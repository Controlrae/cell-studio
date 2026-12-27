"""Pluggable parser 구조.

새 제조사 추가 방법:
1. ParserBase 를 상속해 detect() / parse() 구현
2. 모듈 끝에서 register(MyParser()) 호출
3. parsers/__init__.py 에 import 한 줄 추가
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from ..models.schema import ParseResult, RECORD_COLUMNS


class ParseError(Exception):
    pass


class ParserBase:
    name: str = "base"
    version: str = "0"
    description: str = ""

    def detect(self, path: Path) -> float:
        """0~1 신뢰도. 0 이면 이 파서 대상이 아님. path 는 폴더 또는 파일."""
        raise NotImplementedError

    def parse(self, path: Path, cell_id: Optional[str] = None) -> ParseResult:
        raise NotImplementedError

    def cells(self, path: Path) -> list[Path]:
        """path(폴더 또는 파일) 안의 셀 단위 경로 목록. 기본: 셀 하나 = 폴더 하나.
        한 폴더에 여러 셀 파일이 섞이는 형식은 이 메서드를 재정의해 셀마다 대표 파일 경로를 돌려준다."""
        path = Path(path)
        return [path if path.is_dir() else path.parent]

    def cell_name(self, path: Path) -> str:
        """cells() 가 돌려준 경로의 기본 셀 이름."""
        return Path(path).name


_REGISTRY: list[ParserBase] = []


def register(p: ParserBase) -> None:
    if not any(q.name == p.name for q in _REGISTRY):
        _REGISTRY.append(p)


def parsers() -> list[ParserBase]:
    return list(_REGISTRY)


def detect(path: Path) -> list[tuple[float, ParserBase]]:
    out = []
    for p in _REGISTRY:
        try:
            s = float(p.detect(Path(path)))
        except Exception:
            s = 0.0
        if s > 0:
            out.append((s, p))
    return sorted(out, key=lambda t: -t[0])


def load(path, cell_id: Optional[str] = None, parser_name: Optional[str] = None) -> ParseResult:
    path = Path(path)
    if not path.exists():
        raise ParseError(f"경로를 찾을 수 없습니다: {path}")
    if parser_name:
        for p in _REGISTRY:
            if p.name == parser_name:
                return p.parse(path, cell_id)
        raise ParseError(f"등록되지 않은 파서: {parser_name}")
    cands = detect(path)
    if not cands:
        names = ", ".join(p.name for p in _REGISTRY)
        raise ParseError(f"지원되는 형식을 찾지 못했습니다: {path}\n(등록된 파서: {names})")
    return cands[0][1].parse(path, cell_id)


def empty_records(n: int) -> pd.DataFrame:
    df = pd.DataFrame(index=range(n), columns=RECORD_COLUMNS)
    for c in RECORD_COLUMNS:
        if c in ("cell_id", "source_file", "state"):
            df[c] = ""
        else:
            df[c] = np.nan
    return df


def fingerprint(files: list[Path]) -> dict:
    """원본 재연결/변경 감지용 fingerprint (크기 + sha256)."""
    out = {}
    for f in files:
        f = Path(f)
        h = hashlib.sha256()
        with open(f, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        out[f.name] = {"size": f.stat().st_size, "sha256": h.hexdigest()}
    return out


def _cells_of(path: Path) -> list[Path]:
    cands = detect(path)
    if not cands:
        return []
    try:
        return [Path(p) for p in cands[0][1].cells(Path(path))]
    except Exception:
        return []


def cell_name(path) -> str:
    """셀 경로의 기본 이름 (인식한 파서가 정함. 예: 원아테크 '<base>_DC.txt' → '<base>')."""
    cands = detect(Path(path))
    return cands[0][1].cell_name(Path(path)) if cands else Path(path).name


def find_cell_folders(root: Path) -> list[Path]:
    """root 자체 또는 하위 폴더 중 어떤 파서든 인식하는 셀 경로 목록 (batch 용).
    셀 경로는 보통 폴더이지만, 한 폴더에 여러 셀이 들어 있는 형식(원아테크 _DC/_CYC)은 셀마다 대표 파일 경로."""
    root = Path(root)
    own = _cells_of(root)
    if own:
        return own
    out = []
    if root.is_dir():
        for sub in sorted(root.iterdir()):
            if sub.is_dir():
                out.extend(_cells_of(sub))
    return out
