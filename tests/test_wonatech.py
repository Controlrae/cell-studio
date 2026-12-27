"""원아테크(WonATech) _DC/_CYC 파서 테스트. 합성 fixture(cp949, 탭, CRLF)."""
import hashlib
from pathlib import Path

import numpy as np
import pytest

from cellstudio import parsers
from cellstudio.calculations import analyze
from cellstudio.models.schema import AnalysisSettings, CellMeta
from cellstudio.parsers.wonatech import _parse_time

DC_HEADER = ("Index\tTest_Time(s)\tCycle_No.\tCycle_Time(s)\tStep_No.\tStep_Time(s)\tCurrent(A)\tVoltage(V)\tIR(ohm)\t"
             "AuxV1(V)\tAuxV2(V)\tAuxV3(V)\tTemp.('C)\tOCP(V)\tPower(W)\tLoad(Ohm)\tAcc.Q(Ah)\t|Q|(Ah)\tRange")
CYC_HEADER = ("Index\tCycle_No.\tChg.Q(Ah)\tDischg.Q(Ah)\tAcc.Q(Ah)\tChg.E(Wh)\tDischg.E(Wh)\tAcc.E(Wh)\tC_Eff.(%)\t"
              "E_Eff.(%)\tMax.V(V)\tChg.LastV(V)\tDischg.LastV(V)\tChg.Q_s(Ah/g)\tDischg.Q_s(Ah/g)")


def _head(title: str, base: str, n: int, extra_meta: int = 0) -> list[str]:
    lines = [title, f"  * 시험 데이타 파일 : DATA\\{base}.wrd", "  * 테스트 기간 : 2026-01-01 00:00:00~2026-01-02 00:00:00",
             f"  * 데이터 개수 : {n}", "  * 시험자 성명 : ", "  * 상품 번호 : ", "  * 메모 : ",
             "  * 조건 파일명 : DATA\\조건.cyc"]
    lines += [f"  * 추가 항목{i} : x" for i in range(extra_meta)]
    return lines + ["  * 단계 개수 : 6", ""]


def _dhms(t: float) -> str:
    d, r = divmod(t, 86400)
    h, r = divmod(r, 3600)
    m, s = divmod(r, 60)
    return f"{int(d)}:{int(h):02d}:{int(m):02d}:{s:06.3f}"


def make_plan(n_cycles=2, i_chg=1e-3, i_dchg=1e-3, q_chg_cc=2e-3, q_cv=0.2e-3, q_dchg=2.0e-3, reset_in_cv=False):
    """step 계획: 휴지(1) → [CC 충전, CV 형 충전(전류 감소), 휴지, CC 방전, 휴지] × n.
    반환: list of (cycle, step, current_A, voltage_V, |Q|_Ah, step_time_s, dt)"""
    out = []
    step = 1
    out.append(("rest", 1, step, 0.0, 3.0, 600.0))
    for c in range(1, n_cycles + 1):
        out.append(("cc_chg", c, step + 1, i_chg, q_chg_cc, None))
        out.append(("cv_chg", c, step + 2, i_chg, q_cv, None))
        out.append(("rest", c, step + 3, 0.0, 4.2, 600.0))
        out.append(("cc_dchg", c, step + 4, -i_dchg, q_dchg, None))
        out.append(("rest", c, step + 5, 0.0, 3.0, 600.0))
        step += 5
    return out, reset_in_cv


def write_wonatech(folder: Path, base: str, n_cycles=2, with_dc=True, with_cyc=True, reset_in_cv=False,
                   extra_meta=0, temp=0.0, dt=30.0) -> dict:
    """합성 _DC/_CYC 파일 작성. 반환: cycle 별 기대 충/방전 용량(mAh)."""
    folder.mkdir(parents=True, exist_ok=True)
    plan, _ = make_plan(n_cycles)
    rows, expect = [], {}
    t, acc = 0.0, 0.0
    cyc_t = {}
    for kind, c, step, cur, arg, dur in plan:
        q = 0.0          # 장비 |Q|: 휴지에서 0 리셋, CC→CV 사이에서는 이어서 누적
        if kind == "cv_chg" and not reset_in_cv:
            q = expect[c]["q_cc"]
        if kind in ("cc_chg", "cc_dchg"):
            total = arg
            nstep = int(round(total / (abs(cur) * dt / 3600.0)))
            segs = [(abs(cur), dt)] * nstep
        elif kind == "cv_chg":
            segs, rem, i_now = [], arg, abs(cur) * 0.9
            while rem > 1e-12:
                dq = min(rem, i_now * dt / 3600.0)
                segs.append((i_now, dt))
                rem -= dq
                i_now *= 0.97      # 합이 arg 를 넘어야 루프가 끝난다 (0.85 면 수렴값이 모자라 끝나지 않음)
        else:
            segs = [(0.0, dur / 4)] * 4
        st = 0.0
        sign = 1.0 if kind.endswith("chg") and "dchg" not in kind else (-1.0 if "dchg" in kind else 0.0)
        for i_abs, d in segs:
            t += d
            st += d
            cyc_t[c] = cyc_t.get(c, 0.0) + d
            dq = i_abs * d / 3600.0
            if kind == "cv_chg":
                dq = min(dq, arg - (q - (0 if reset_in_cv else expect[c]["q_cc"])))
            q += dq
            acc += sign * dq
            if kind.startswith("cc_chg") or kind == "cv_chg":
                v = 3.5 + 0.7 * min(1.0, (q * 1000) / 2.2) if kind == "cc_chg" else 4.2
            elif kind == "cc_dchg":
                v = 4.1 - 1.1 * (q * 1000) / 2.0
            else:
                v = arg
            rows.append([c, step, sign * i_abs, v, q, st, t, cyc_t[c], acc])
        e = expect.setdefault(c, {"chg": 0.0, "dchg": 0.0})
        if kind == "cc_chg":
            e["q_cc"] = q
        if kind == "cv_chg":
            e["chg"] = (q + (e["q_cc"] if reset_in_cv else 0.0)) * 1000
        if kind == "cc_dchg":
            e["dchg"] = q * 1000
    if with_dc:
        lines = _head("일반 데이터 보고서", base, len(rows), extra_meta) + [DC_HEADER]
        for k, (c, step, cur, v, q, st, tt, ct, acc) in enumerate(rows, 1):
            lines.append("\t".join([str(k), _dhms(tt), str(c), _dhms(ct), str(step), _dhms(st), f"{cur:.5E}", f"{v:.5E}", "",
                                    "0.00000E+000", "0.00000E+000", "0.00000E+000", f"{temp:.2f}", f"{v:.5E}", f"{cur * v:.5E}",
                                    "0.00000E+000", f"{acc:.5E}", f"{q:.5E}", "1mA"]))
        (folder / f"{base}_DC.txt").write_bytes(("\r\n".join(lines) + "\r\n").encode("cp949"))
    if with_cyc:
        lines = _head("사이클 데이터 보고서", base, len(rows), extra_meta) + [CYC_HEADER]
        for c in range(1, n_cycles + 1):
            qc, qd = expect[c]["chg"] / 1000, expect[c]["dchg"] / 1000
            lines.append("\t".join([str(c), str(c), f"{qc:.5E}", f"{qd:.5E}", f"{qc - qd:.5E}", f"{qc * 3.9:.5E}", f"{qd * 3.6:.5E}",
                                    "0", f"{100 * qd / qc:.3f}", "90.000", "4.20000E+000", "4.20000E+000", "3.00000E+000",
                                    f"{qc:.5E}", f"{qd:.5E}"]))
        (folder / f"{base}_CYC.txt").write_bytes(("\r\n".join(lines) + "\r\n").encode("cp949"))
    return {c: (v["chg"], v["dchg"]) for c, v in expect.items()}


def run(path, **st):
    p = parsers.load(path)
    return p, analyze(p, CellMeta(cell_id=parsers.cell_name(path)), AnalysisSettings(**st))


# ------------------------------------------------------------------ 합성 fixture
def test_time_format_day_first():
    assert _parse_time("0:00:30:00.000") == 1800.0
    assert _parse_time("2:03:04:05.500") == pytest.approx(2 * 86400 + 3 * 3600 + 4 * 60 + 5.5)
    assert _parse_time("1:02:03") == 3723.0
    assert np.isnan(_parse_time("abc"))


def test_pair_parse_and_mapping(tmp_path):
    exp = write_wonatech(tmp_path, "#1_cell_001", n_cycles=2)
    dc = tmp_path / "#1_cell_001_DC.txt"
    before = hashlib.sha256(dc.read_bytes()).hexdigest()
    p, a = run(dc, selected_cycles=[1, 2])
    assert hashlib.sha256(dc.read_bytes()).hexdigest() == before        # 원본 불변
    assert p.parser_name == "wonatech_txt" and p.vendor.startswith("WonATech")
    assert p.provenance["current_A"] == "measured"
    assert p.provenance["temperature_C"] == "absent" and p.records["temperature_C"].isna().all()
    assert any(w.code == "temp_all_zero" for w in p.warnings)
    assert set(p.records["state"]) == {"charge", "discharge", "rest"}
    # 시간: 일:시:분:초 → 초, 단조 증가
    assert np.all(np.diff(p.records["elapsed_time_s"]) > 0)
    # CC step + CV 형 step 은 하나의 충전 구간으로 묶이고 원본 step 번호는 유지
    chg = p.records[(p.records["cycle"] == 1) & (p.records["state"] == "charge")]
    assert chg["segment_id"].nunique() == 1 and set(chg["step"]) == {2, 3}
    # 용량 Ah → mAh, 요약 값과 일치 (|Q| 리셋 기준점 0 사용)
    t = a.cycles.set_index("cycle")
    for c, (qc, qd) in exp.items():
        assert t.loc[c, "Q_chg"] == pytest.approx(qc, rel=1e-4)
        assert t.loc[c, "Q_dchg"] == pytest.approx(qd, rel=1e-4)
        assert t.loc[c, "Q_summary_chg"] == pytest.approx(qc, rel=1e-4)
    assert a.info["current_source"] == "measured"
    assert t.loc[1, "I_chg_mA"] == pytest.approx(1.0, rel=1e-3)
    assert bool(t.loc[1, "cv_detected"])
    assert len(a.voltage) == 4 and len(a.dqdv) > 0
    # 장비 계산 specific capacity 는 summary 에만, 정규화와 섞지 않음
    assert "device_Q_specific_Ah_g" in p.summary.columns
    assert a.norm.mode == "absolute"


def test_cyc_only(tmp_path):
    exp = write_wonatech(tmp_path, "#2_only", n_cycles=3, with_dc=False)
    p, a = run(tmp_path / "#2_only_CYC.txt", selected_cycles=[1])
    assert len(p.records) == 0 and p.summary is not None
    codes = {w.code for w in p.warnings + a.warnings}
    assert {"records_missing", "summary_only", "no_curves"} <= codes
    assert a.available_cycles == [1, 2, 3]
    t = a.cycles.set_index("cycle")
    assert t.loc[2, "Q_dchg"] == pytest.approx(exp[2][1], rel=1e-4)
    assert t["I_dchg_mA"].isna().all() and a.voltage == [] and a.dqdv == []
    assert (t["capacity_source"] == "summary").all()


def test_folder_with_several_bases(tmp_path):
    write_wonatech(tmp_path, "#10_a_001")
    write_wonatech(tmp_path, "#11_b_002", with_cyc=False)
    write_wonatech(tmp_path, "#12_c_003", with_dc=False)
    (tmp_path / "memo.txt").write_text("관계없는 파일", encoding="utf-8")
    cells = parsers.find_cell_folders(tmp_path)
    assert [parsers.cell_name(c) for c in cells] == ["#10_a_001", "#11_b_002", "#12_c_003"]
    assert [c.name for c in cells] == ["#10_a_001_DC.txt", "#11_b_002_DC.txt", "#12_c_003_CYC.txt"]
    with pytest.raises(parsers.ParseError):
        parsers.load(tmp_path)                                  # 폴더에 셀이 여러 개 → 파일 단위로 지정해야 함
    p = parsers.load(tmp_path / "#11_b_002_DC.txt")
    assert p.summary is None and any(w.code == "summary_missing" for w in p.warnings)
    # _CYC 파일을 골라도 같은 base 의 _DC 를 함께 읽는다
    p2 = parsers.load(tmp_path / "#10_a_001_CYC.txt")
    assert len(p2.records) > 0 and p2.summary is not None


def test_parent_folder_batch(tmp_path):
    write_wonatech(tmp_path / "A", "#20_x")
    write_wonatech(tmp_path / "A", "#21_y")
    write_wonatech(tmp_path / "B", "#22_z", with_dc=False)
    cells = parsers.find_cell_folders(tmp_path)
    assert [parsers.cell_name(c) for c in cells] == ["#20_x", "#21_y", "#22_z"]


def test_header_found_by_content_and_reset_stitch(tmp_path):
    exp = write_wonatech(tmp_path, "#3_r", n_cycles=1, extra_meta=3, reset_in_cv=True, temp=25.0)
    p, a = run(tmp_path / "#3_r_DC.txt")
    assert any(w.code == "q_step_reset" for w in p.warnings)
    assert p.provenance["temperature_C"] == "measured" and (p.records["temperature_C"] == 25.0).all()
    t = a.cycles.set_index("cycle")
    assert t.loc[1, "Q_chg"] == pytest.approx(exp[1][0], rel=1e-4)
    assert np.all(np.diff(p.records.loc[p.records["state"] == "charge", "capacity_mAh"]) >= 0)


def test_continuation_parser_unaffected_by_registry(tmp_path):
    from synth import simple_plan, write_cell
    write_cell(tmp_path / "c", simple_plan(2))
    assert [parsers.cell_name(c) for c in parsers.find_cell_folders(tmp_path)] == ["c"]
    assert parsers.load(tmp_path / "c").parser_name == "continuation_cycle_csv"
