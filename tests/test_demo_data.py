"""examples/ 의 합성(SYNTHETIC) 데모 파일로 하는 전체 경로 점검. 파서와 무관하게 직접 읽은 값과 대조한다."""
import csv
import hashlib
from pathlib import Path

import numpy as np
import pytest

from cellstudio import parsers
from cellstudio.calculations import analyze
from cellstudio.models.schema import AnalysisSettings, CellMeta
from cellstudio.origin import build_graphs, default_preset

EX = Path(__file__).resolve().parents[1] / "examples"
RATE = EX / "SYNTHETIC_rate_test"
WON = EX / "SYNTHETIC_wonatech_txt"


def run(path, meta=None, **st):
    p = parsers.load(path)
    return p, analyze(p, CellMeta(cell_id=parsers.cell_name(path), **(meta or {})), AnalysisSettings(**st))


def hashes(folder: Path) -> dict:
    return {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(folder.iterdir())}


def test_find_cells_and_sources_stay_untouched():
    before = {d.name: hashes(d) for d in (RATE, WON)}
    cells = parsers.find_cell_folders(EX)
    assert [parsers.cell_name(c) for c in cells] == ["SYNTHETIC_rate_test", "SYNTHETIC_A", "SYNTHETIC_B", "SYNTHETIC_C"]
    for c in cells:
        run(c, selected_cycles=[1, 2])
    assert {d.name: hashes(d) for d in (RATE, WON)} == before


def test_rate_cell_against_raw_csv():
    """csv 모듈로 직접 읽은 각 단계의 마지막 행과 대조한다."""
    with open(RATE / "ContinuationData.csv", encoding="ascii", newline="") as fh:
        rows = list(csv.reader(fh))[7:]
    last = {(int(r[1]), r[3]): r for r in rows}
    p, a = run(RATE)
    assert len(p.records) == len(rows)
    assert p.provenance["current_A"] == "absent" and p.vendor == "미확정"
    t = a.cycles.set_index("cycle")
    for c in range(1, 19):
        qc, qd = float(last[(c, "Charge")][7]), float(last[(c, "Discharge")][7])
        assert t.loc[c, "Q_chg"] == pytest.approx(qc, rel=1e-12)
        assert t.loc[c, "Q_dchg"] == pytest.approx(qd, rel=1e-12)
        assert t.loc[c, "CE_pct"] == pytest.approx(100 * qd / qc, rel=1e-12)
        assert t.loc[c, "Vcut_dchg"] == pytest.approx(float(last[(c, "Discharge")][6]))
    # cycle 19 는 충전만: 방전 값은 0 이 아니라 NaN
    assert np.isnan(t.loc[19, "Q_dchg"]) and np.isnan(t.loc[19, "CE_pct"])
    assert any(w.code == "missing_branch" for w in a.warnings)


def test_rate_cell_derived_current_groups_and_cv():
    _, a = run(RATE)
    t = a.cycles.set_index("cycle")
    assert a.info["current_source"] == "derived"
    assert [round(t.loc[c, "I_dchg_mA"], 1) for c in (1, 4, 7, 10, 13, 16)] == [0.2, 0.4, 1.0, 2.0, 4.0, 0.2]
    assert t["cv_detected"].astype(bool).all()
    assert np.isnan(t["C_rate_dchg"]).all()                 # 1C 미입력 → C-rate 를 만들어내지 않는다
    assert list(a.rate["cycles"]) == ["1-3", "4-6", "7-9", "10-12", "13-15", "16-18", "19"]
    _, b = run(RATE, meta={"one_c_current_mA": 2.0})
    assert b.rate["C_rate_dchg"].iloc[:6].round(2).tolist() == [0.1, 0.2, 0.5, 1.0, 2.0, 0.1]


@pytest.mark.parametrize("sel,n_curves", [([2], 2), ([2, 7, 13], 6), (list(range(1, 20)), 37)])
def test_rate_cell_selection_counts(sel, n_curves):
    _, a = run(RATE, selected_cycles=sel)
    g = build_graphs([a], default_preset(), ["voltage", "dqdv"])
    assert len(g[0].curves) == n_curves and len(g[1].curves) == n_curves
    assert sum(c.legend for c in g[0].curves) == len(sel)


def test_summary_source_option(tmp_path):
    """요약 파일 값이 연속 기록과 다르면 경고만 하고, 사용자가 고른 경우에만 요약 값을 쓴다."""
    (tmp_path / "ContinuationData.csv").write_bytes((RATE / "ContinuationData.csv").read_bytes())
    lines = (RATE / "CycleData.csv").read_text(encoding="ascii").splitlines()
    i = next(k for k, s in enumerate(lines) if ",5," in s[:20] and ",Discharge," in s)
    cols = lines[i].split(",")
    cols[6] = "1.500000"
    lines[i] = ",".join(cols)
    (tmp_path / "CycleData.csv").write_text("\n".join(lines) + "\n", encoding="ascii")
    _, a = run(tmp_path)
    _, b = run(tmp_path, capacity_source="summary")
    assert a.cycles.set_index("cycle").loc[5, "Q_dchg"] != pytest.approx(1.5, abs=0.1)
    assert any(w.code == "summary_diff" and w.level == "warning" for w in a.warnings)
    assert b.cycles.set_index("cycle").loc[5, "Q_dchg"] == pytest.approx(1.5)


@pytest.mark.parametrize("base", ["SYNTHETIC_A", "SYNTHETIC_B"])
def test_wonatech_cells_match_their_summary_file(base):
    p, a = run(WON / f"{base}_DC.txt")
    assert a.info["current_source"] == "measured"
    lines = (WON / f"{base}_CYC.txt").read_text(encoding="cp949").splitlines()
    h = next(i for i, s in enumerate(lines) if s.startswith("Index\t"))
    t = a.cycles.set_index("cycle")
    for r in (s.split("\t") for s in lines[h + 1:] if s.strip()):
        c = int(r[1])
        assert t.loc[c, "Q_chg"] == pytest.approx(float(r[2]) * 1000, rel=1e-6)
        assert t.loc[c, "Q_dchg"] == pytest.approx(float(r[3]) * 1000, rel=1e-6)
        assert t.loc[c, "CE_pct"] == pytest.approx(float(r[8]), abs=0.002)
        # 용량 기준점이 0 인 구간은 에너지도 같은 범위를 적분해야 한다 (첫 기록점 이전 구간 누락 방지)
        assert t.loc[c, "E_chg"] == pytest.approx(float(r[5]) * 1000, rel=1e-3)
        assert t.loc[c, "E_dchg"] == pytest.approx(float(r[6]) * 1000, rel=1e-3)
