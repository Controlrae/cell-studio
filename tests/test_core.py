import json
from pathlib import Path

import numpy as np
import pytest

from cellstudio import parsers
from cellstudio.calculations import analyze, dqdv_branch, parse_cycle_text
from cellstudio.models.schema import AnalysisSettings, CellMeta
from cellstudio.origin import build_graphs, default_preset
from cellstudio.projects import CellState, Project

from synth import simple_plan, write_cell

def run(folder, **st):
    p = parsers.load(folder)
    return p, analyze(p, CellMeta(cell_id=Path(folder).name), AnalysisSettings(**st))


# ------------------------------------------------------------------ 합성 fixture
@pytest.mark.parametrize("n", [1, 3, 12])
def test_variable_cycle_count(tmp_path, n):
    write_cell(tmp_path / "c", simple_plan(n))
    _, a = run(tmp_path / "c", selected_cycles=list(range(1, n + 1)))
    assert a.available_cycles == list(range(1, n + 1))
    assert len(a.voltage) == 2 * n
    # 용량 = I × t : 충전 (40+i-1)*10 s × 1 mA
    for i, q in enumerate(a.cycles["Q_chg"]):
        assert q == pytest.approx((40 + i - 1) * 10 / 3600, rel=1e-6)
    assert a.cycles["I_chg_mA"].iloc[0] == pytest.approx(1.0, rel=1e-6)
    assert not a.cycles["cv_detected"].any()               # CV 꼬리 없음 → 감지 안 됨


def test_missing_branch_and_no_summary(tmp_path):
    plan = simple_plan(3)
    plan[1]["steps"] = [s for s in plan[1]["steps"] if s[0] != "Discharge"]      # cycle 2 방전 없음
    write_cell(tmp_path / "c", plan, with_summary=False)
    p, a = run(tmp_path / "c", selected_cycles=[1, 2, 3])
    assert p.summary is None and any(w.code == "summary_missing" for w in p.warnings)
    t = a.cycles.set_index("cycle")
    assert np.isnan(t.loc[2, "Q_dchg"]) and np.isnan(t.loc[2, "CE_pct"])
    assert len(a.voltage) == 5                                                     # 누락 branch 를 대체하지 않음
    assert any(w.code == "branch_missing_in_plot" for w in a.warnings)
    assert "branch 누락" in t.loc[2, "anomaly"]


def test_cycle_number_reset_and_gap(tmp_path):
    plan = simple_plan(2) + simple_plan(2, start=1) + simple_plan(1, start=7)      # 1,2,1,2,7
    write_cell(tmp_path / "c", plan, with_summary=False)
    p, a = run(tmp_path / "c")
    codes = {w.code for w in p.warnings}
    assert {"cycle_reuse", "cycle_reset", "cycle_gap"} <= codes
    assert list(a.cycles["cycle"]) == [1, 2, 1, 2, 7]
    assert list(a.cycles["cycle_uid"]) == [1, 2, 3, 4, 5]                          # 내부 고유 식별자는 겹치지 않음


def test_unit_conversion_Ah(tmp_path):
    write_cell(tmp_path / "a", simple_plan(2), cap_unit="mAh")
    write_cell(tmp_path / "b", simple_plan(2), cap_unit="Ah")
    _, a = run(tmp_path / "a")
    _, b = run(tmp_path / "b")
    assert np.allclose(a.cycles["Q_dchg"], b.cycles["Q_dchg"], rtol=1e-8)


def test_normalization_and_energy(tmp_path):
    write_cell(tmp_path / "c", simple_plan(2))
    p = parsers.load(tmp_path / "c")
    a0 = analyze(p, CellMeta(cell_id="c"), AnalysisSettings())
    a1 = analyze(p, CellMeta(cell_id="c", active_mass_mg=5.0), AnalysisSettings(normalization="active_mass"))
    a2 = analyze(p, CellMeta(cell_id="c", area_cm2=2.0), AnalysisSettings(normalization="area"))
    a3 = analyze(p, CellMeta(cell_id="c"), AnalysisSettings(normalization="active_mass"))
    assert a1.norm.cap_unit == "mAh/g" and np.allclose(a1.cycles["Q_dchg"], a0.cycles["Q_dchg"] * 200)
    assert a2.norm.cap_unit == "mAh/cm²" and np.allclose(a2.cycles["Q_dchg"], a0.cycles["Q_dchg"] / 2)
    assert a3.norm.mode == "absolute" and any(w.code == "norm_fallback" for w in a3.warnings)
    # 선형 전압(3.0→4.2) 에서 ∫V dQ = Q × 3.6 → 평균 전압 3.6 V, mWh/g = Wh/kg
    assert a0.cycles["Vmean_chg"].iloc[0] == pytest.approx(3.6, abs=1e-3)
    assert a0.cycles["E_chg"].iloc[0] == pytest.approx(a0.cycles["Q_chg"].iloc[0] * 3.6, rel=1e-3)
    assert a1.norm.energy_unit == "Wh/kg" and a1.cycles["E_chg"].iloc[0] == pytest.approx(a0.cycles["E_chg"].iloc[0] * 200)
    assert a0.cycles["Vmedian_chg"].iloc[0] == pytest.approx(3.6, abs=1e-3)
    assert a0.cycles["hysteresis_V"].iloc[0] == pytest.approx(0.0, abs=2e-3)


def test_user_one_c_gives_c_rate(tmp_path):
    write_cell(tmp_path / "c", simple_plan(2, i_chg=1.0, i_dchg=2.0))
    p = parsers.load(tmp_path / "c")
    a = analyze(p, CellMeta(cell_id="c", one_c_current_mA=4.0), AnalysisSettings())
    assert a.cycles["C_rate_dchg"].iloc[0] == pytest.approx(0.5, rel=1e-4)
    assert a.cycles["C_rate_chg"].iloc[0] == pytest.approx(0.25, rel=1e-4)


def test_retention_reference_and_exclusion(tmp_path):
    write_cell(tmp_path / "c", simple_plan(5))
    p = parsers.load(tmp_path / "c")
    a = analyze(p, CellMeta(cell_id="c"), AnalysisSettings(reference_cycle=3, excluded_cycles=[1]))
    t = a.cycles.set_index("cycle")
    assert t.loc[3, "retention_pct"] == pytest.approx(100.0)
    assert bool(t.loc[1, "excluded"]) and a.info["reference_cycle"] == 3 and not a.info["reference_auto"]
    assert a.info["fce_cycle"] == 2


# ------------------------------------------------------------------ dQ/dV 정답 fixture
def test_dqdv_known_answer_linear_and_quadratic():
    v = np.linspace(3.0, 4.2, 601)
    x, y, msgs = dqdv_branch(v, 5.0 * (v - 3.0), 0.01, 9, 2)           # Q = 5(V-3) → dQ/dV = 5
    assert np.allclose(y, 5.0, atol=1e-9) and not msgs
    q = 2.0 * (v - 3.0) + 1.5 * (v - 3.0) ** 2                         # dQ/dV = 2 + 3(V-3)
    x, y, _ = dqdv_branch(v, q, 0.01, 1, 2)
    assert np.allclose(y, 2.0 + 3.0 * (x - 3.0), atol=1e-9)            # 중앙차분은 2차식에서 정확
    x, y, _ = dqdv_branch(v, q, 0.01, 11, 2)
    # SG 는 등간격을 가정한다. 채택점 간격이 bin 근처에서 조금씩 달라 1차식도 근사적으로만 보존된다(여기서는 0.5 % 이내).
    assert np.allclose(y, 2.0 + 3.0 * (x - 3.0), atol=2e-2)
    xd, yd, _ = dqdv_branch(v[::-1], 5.0 * (4.2 - v[::-1]), 0.01, 1, 2)
    assert np.allclose(yd, -5.0)                                       # 방전: dQ>0, dV<0 → 음수


def test_dqdv_nonmonotonic_not_sorted_and_warnings():
    v = np.concatenate([np.linspace(3.0, 3.6, 61), np.linspace(3.6, 3.4, 21)[1:], np.linspace(3.4, 4.0, 61)[1:]])
    q = np.linspace(0, 1, len(v))
    x, y, msgs = dqdv_branch(v, q, 0.01, 1, 2)
    assert any("비단조" in m for m in msgs)
    assert not np.all(np.diff(x) > 0)                                  # 전압 순으로 정렬하지 않았다
    assert (y < 0).any()                                               # 뒤집힌 구간이 그대로 드러난다
    _, _, m2 = dqdv_branch(np.linspace(3, 3.2, 50), np.linspace(0, 1, 50), 0.01, 51, 2)
    assert any("평활 생략" in m for m in m2)
    _, _, m3 = dqdv_branch(np.linspace(3, 3.004, 50), np.linspace(0, 1, 50), 0.01, 5, 2)
    assert m3 and "계산 불가" in m3[0]


def test_parse_cycle_text():
    assert parse_cycle_text("1,2,10-12")[0] == [1, 2, 10, 11, 12]
    assert parse_cycle_text(" 3 , 3, 5-4 ")[0] == [3, 4, 5]
    sel, msgs = parse_cycle_text("1,x,99", [1, 2, 3])
    assert sel == [1] and len(msgs) == 2


# ------------------------------------------------------------------ 프로젝트 / 그래프 명세
def test_project_roundtrip_korean_path(tmp_path):
    write_cell(tmp_path / "셀 폴더 A", simple_plan(3))
    pr = Project()
    c = CellState("셀 A", str(tmp_path / "셀 폴더 A"), meta=CellMeta(cell_id="셀 A", area_cm2=1.54))
    c.settings.selected_cycles = [1, 3]
    c.settings.reference_cycle = 2
    pr.cells.append(c)
    pr.preset["legend_pt"] = 18.0
    pr.origin_result = {"project": str(tmp_path / "x.opju"), "hash": pr.state_hash()}
    f = pr.save(tmp_path / "한글 프로젝트 이름.csproj.json")
    q = Project.load(f)
    assert q.cells[0].settings.selected_cycles == [1, 3] and q.cells[0].meta.area_cm2 == 1.54
    assert q.cells[0].meta.active_mass_mg is None                      # 미입력은 None 으로 유지
    assert q.preset["legend_pt"] == 18.0 and q.state_hash() == pr.state_hash()
    assert q.origin_status() == "missing"                              # 파일이 없으면 열기 불가 상태
    (tmp_path / "x.opju").write_bytes(b"x")
    assert q.origin_status() == "fresh"
    q.cells[0].settings.selected_cycles = [1]
    assert q.origin_status() == "stale"
    assert q.output_root().name == "한글 프로젝트 이름_outputs"
    with pytest.raises(ValueError):
        (tmp_path / "bad.json").write_text("{}", encoding="utf-8")
        Project.load(tmp_path / "bad.json")


def test_parser_errors(tmp_path):
    with pytest.raises(parsers.ParseError):
        parsers.load(tmp_path / "없는 폴더")
    (tmp_path / "e").mkdir()
    with pytest.raises(parsers.ParseError):
        parsers.load(tmp_path / "e")
    (tmp_path / "e" / "ContinuationData.csv").write_text("garbage\n1,2,3\n", encoding="ascii")
    assert parsers.detect(tmp_path / "e") == []


def test_overlay_and_mean_sd(tmp_path):
    for n, i in (("a", 1.0), ("b", 1.1), ("c", 0.9)):
        write_cell(tmp_path / n, simple_plan(4, i_dchg=i))
    al = [run(tmp_path / n, selected_cycles=[1, 4])[1] for n in "abc"]
    gs = build_graphs(al, default_preset(), ["voltage", "capacity", "mean_capacity"], overlay=True)
    kinds = {g.kind: g for g in gs}
    assert len(kinds["voltage"].curves) == 3 * 2 * 2
    m = kinds["mean_capacity"].curves[0]
    q = [a.cycles["Q_dchg"].iloc[0] for a in al]
    assert m.y[0] == pytest.approx(np.mean(q)) and m.yerr[0] == pytest.approx(np.std(q, ddof=1))
    assert "n = 3" in kinds["mean_capacity"].notes[0]
    json.dumps([g.to_dict() for g in gs])                               # worker 로 넘길 수 있어야 한다
