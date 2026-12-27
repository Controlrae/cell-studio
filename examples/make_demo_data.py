"""Generate the SYNTHETIC demo cells in this folder.

    python examples/make_demo_data.py [output folder]

Nothing here is measured. A made-up open-circuit curve (linear term plus three logistic steps), a constant
resistance and a fixed random seed produce files in the two raw-data layouts the app can read:

  SYNTHETIC_rate_test/              ContinuationData.csv + CycleData.csv, no current column, 19 cycles.
                                    Cycle 19 has a charge only, to show how a missing branch is reported.
  SYNTHETIC_wonatech_txt/           <name>_DC.txt + <name>_CYC.txt (cp949, tab separated, current column)
    SYNTHETIC_A, SYNTHETIC_B        records and per-cycle summary, 10 cycles each
    SYNTHETIC_C                     per-cycle summary only (no records file)

The numbers do not describe any real material, electrode or cell.
"""
from __future__ import annotations

import math
import random
import sys
from pathlib import Path

SEED = 20260101
V_MIN, V_MAX = 3.0, 4.2
CHARGE_EFFICIENCY = 0.996      # made up: fraction of the charge capacity that is stored


# ------------------------------------------------------------------ made-up cell model
def _soc_of_v(v: float) -> float:
    steps = ((0.30, 3.62, 0.022), (0.28, 3.80, 0.030), (0.22, 4.02, 0.020))      # weight, centre (V), width (V)
    return 0.20 * (v - 2.9) / 1.35 + sum(w / (1.0 + math.exp(-(v - c) / s)) for w, c, s in steps)


_S0, _S1 = _soc_of_v(2.9), _soc_of_v(4.25)
_GRID = [2.9 + 1.35 * i / 2700 for i in range(2701)]
_SOC = [(_soc_of_v(v) - _S0) / (_S1 - _S0) for v in _GRID]


def ocv(soc: float) -> float:
    """Inverse of the made-up soc(V) curve, by bisection on a fixed grid."""
    lo, hi = 0, len(_SOC) - 1
    if soc <= 0:
        return _GRID[0]
    if soc >= 1:
        return _GRID[-1]
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if _SOC[mid] <= soc:
            lo = mid
        else:
            hi = mid
    f = (soc - _SOC[lo]) / (_SOC[hi] - _SOC[lo])
    return _GRID[lo] + f * (_GRID[hi] - _GRID[lo])


def run_branch(sign: int, i_ma: float, soc: float, cap_mah: float, r_ohm: float, n_rec: int,
               cv_stop: float | None = None) -> tuple[list[tuple[float, float, float, float]], float]:
    """Constant current to the voltage limit, then optionally constant voltage until the current is below
    cv_stop * i_ma. Returns records (time s, current mA, voltage V, step capacity mAh) and the final state of charge."""
    eff = CHARGE_EFFICIENCY if sign > 0 else 1.0
    dt = 3600.0 * cap_mah / i_ma / 4000.0
    pts, t, q, limit = [(0.0, i_ma, ocv(soc) + sign * i_ma * r_ohm / 1000.0, 0.0)], 0.0, 0.0, (V_MAX if sign > 0 else V_MIN)
    while True:
        t, q, soc = t + dt, q + i_ma * dt / 3600.0, soc + sign * eff * i_ma * dt / 3600.0 / cap_mah
        v = ocv(soc) + sign * i_ma * r_ohm / 1000.0
        if sign * (v - limit) >= 0:
            pts.append((t, i_ma, limit, q))
            break
        pts.append((t, i_ma, v, q))
    every = max(1, len(pts) // n_rec)
    rec = pts[::every]
    if rec[-1] is not pts[-1]:
        rec.append(pts[-1])
    i = i_last = i_ma
    while cv_stop and i > cv_stop * i_ma:               # constant voltage: a new record each time the current drops by 12 %
        i = (V_MAX - ocv(soc)) * 1000.0 / r_ohm
        t, q, soc = t + 2.0, q + i * 2.0 / 3600.0, soc + eff * i * 2.0 / 3600.0 / cap_mah
        if i <= 0.88 * i_last or i <= cv_stop * i_ma:
            rec.append((t, i, V_MAX, q))
            i_last = i
    return rec, soc


def rest_records(v0: float, v1: float, seconds: float, n: int) -> list[tuple[float, float]]:
    return [(seconds * j / (n - 1), v1 + (v0 - v1) * math.exp(-6.0 * j / (n - 1))) for j in range(n)]


# ------------------------------------------------------------------ layout 1: ContinuationData.csv / CycleData.csv
def _hms(sec: float) -> str:
    c = int(round(sec * 100))
    return f"{c // 360000}:{c // 6000 % 60:02d}:{c // 100 % 60:02d}.{c % 100:02d}"


def write_rate_cell(folder: Path, rng: random.Random) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    cap, r_ohm = 2.0, 150.0
    plan = [i for i in (0.2, 0.4, 1.0, 2.0, 4.0, 0.2) for _ in range(3)] + [0.2]          # discharge current, mA
    rows, summ, t0, soc = [], [], 0.0, 0.02
    for cyc, i_d in enumerate(plan, start=1):
        c, block, ct = cap * (1.0 - 0.002 * (cyc - 1)), (cyc - 1) // 3 + 1, 0.0

        def add(state, recs):
            nonlocal t0, ct
            for t, v, q in recs:
                rows.append(f"{_hms(t0 + t)},{cyc},{block},{state},{ct + t:.2f},{t:.2f},{v:.4f},{q:.6f}")
            t0, ct = t0 + recs[-1][0], ct + recs[-1][0]

        def branch(state, rest, sign, i, cv):
            nonlocal soc
            recs, soc_end = run_branch(sign, i, soc, c, r_ohm, 95, cv)
            soc = soc_end
            out = [(t, v if v in (V_MAX, V_MIN) else v + rng.gauss(0.0, 0.0002), q) for t, _, v, q in recs]
            add(state, out)
            dur, q_end = out[-1][0], out[-1][2]
            v_avg = sum((b[2] - a[2]) * (a[1] + b[1]) / 2 for a, b in zip(out, out[1:])) / q_end
            summ.append(f"{_hms(t0)},{cyc},{block},{state},{_hms(ct)},{_hms(dur)},{q_end:.6f},{dur / 3600:.6f},{v_avg:.4f},{q_end:.6f}")
            add(rest, [(t, v, q_end) for t, v in rest_records(out[-1][1], ocv(soc), 600.0, 6)])

        branch("Charge", "Cha-Rest", +1, 0.4, 0.1)
        if cyc < len(plan):
            branch("Discharge", "Dis-Rest", -1, i_d, None)
    head = [",Examination name,SYNTHETIC DEMO (not measured),,,,Start date,2000/01/01 00:00:00", ",Comment,synthetic", ",Weight[g],1"]

    def block_head(names: str, units: str) -> list[str]:
        n = names.count(",") + 1
        return head + [names, ",".join(["1ch"] * n), ",".join(["-"] * n), units]

    cont = block_head("Time,Cycle,Mode,State,Cycle Time,Mode Time,Voltage,Capacity", "[],[],[],[],[Sec],[Sec],[V],[mAh]") + rows
    cycd = block_head("Time,Cycle,Mode,State,Cycle Time,Mode Time,Capacity,Time,Average Voltage,Capacity absolute value",
                      "[],[],[],[],[],[],[mAh],[Hr],[V],[mAh]") + summ
    (folder / "ContinuationData.csv").write_bytes(("\r\n".join(cont) + "\r\n").encode("ascii"))
    (folder / "CycleData.csv").write_bytes(("\r\n".join(cycd) + "\r\n").encode("ascii"))


# ------------------------------------------------------------------ layout 2: WonATech text report
DC_HEADER = ("Index\tTest_Time(s)\tCycle_No.\tCycle_Time(s)\tStep_No.\tStep_Time(s)\tCurrent(A)\tVoltage(V)\tIR(ohm)\t"
             "AuxV1(V)\tAuxV2(V)\tAuxV3(V)\tTemp.('C)\tOCP(V)\tPower(W)\tLoad(Ohm)\tAcc.Q(Ah)\t|Q|(Ah)\tRange")
CYC_HEADER = ("Index\tCycle_No.\tChg.Q(Ah)\tDischg.Q(Ah)\tAcc.Q(Ah)\tChg.E(Wh)\tDischg.E(Wh)\tAcc.E(Wh)\tC_Eff.(%)\t"
              "E_Eff.(%)\tMax.V(V)\tChg.LastV(V)\tDischg.LastV(V)\tChg.Q_s(Ah/g)\tDischg.Q_s(Ah/g)")


def _dhms(sec: float) -> str:
    ms = int(round(sec * 1000))
    return f"{ms // 86400000}:{ms // 3600000 % 24:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def _report_head(title: str, base: str, n: int) -> list[str]:
    return [title, f"  * 시험 데이타 파일 : SYNTHETIC\\{base}.wrd", "  * 테스트 기간 : 2000-01-01 00:00:00~2000-01-02 00:00:00",
            f"  * 데이터 개수 : {n}", "  * 메모 : SYNTHETIC DEMO (not measured)", "  * 조건 파일명 : SYNTHETIC\\demo.cyc",
            "  * 단계 개수 : 41", ""]


def write_wonatech_cell(folder: Path, base: str, rng: random.Random, cap: float, fade: float, with_records: bool = True,
                        n_cycles: int = 10, i_ma: float = 1.0) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    rows, summ, t0, step, soc, acc, acc_e = [], [], 0.0, 0, 0.03, 0.0, 0.0
    for cyc in range(1, n_cycles + 1):
        c, ct, e = cap * (1.0 - fade * (cyc - 1)), 0.0, {}

        def add(recs, sign):
            """recs: (time in step, current mA, voltage V, |Q| mAh); the first record is one interval after the step start."""
            nonlocal t0, ct, step, acc
            step += 1
            for t, i, v, q in recs:
                cur, a = sign * i / 1000.0, (acc + sign * q) / 1000.0
                rows.append([_dhms(t0 + t), str(cyc), _dhms(ct + t), str(step), _dhms(t), f"{cur:.5E}", f"{v:.5E}", "", "0", "0", "0",
                             "0.00", f"{v:.5E}", f"{cur * v:.5E}", "0", f"{a:.5E}", f"{q / 1000.0:.7E}", "2mA"])
            t0, ct, acc = t0 + recs[-1][0], ct + recs[-1][0], acc + sign * recs[-1][3]

        if cyc == 1:                    # initial rest: the recorded |Q| = 0 gives the first charge its baseline
            add([(120.0 * j, 0.0, ocv(soc), 0.0) for j in range(1, 5)], 0)
        q_end = {}
        for name, sign, cv in (("chg", +1, 0.1), ("dchg", -1, None)):
            recs, soc_end = run_branch(sign, i_ma, soc, c, 60.0, 50, cv)
            soc = soc_end
            recs = [(t, i, v if v in (V_MAX, V_MIN) else v + rng.gauss(0.0, 0.0002), q) for t, i, v, q in recs]
            e[name] = sum((b[3] - a[3]) * (a[2] + b[2]) / 2 for a, b in zip(recs, recs[1:]))
            q_end[name] = recs[-1][3]
            add(recs[1:], sign)
            add([(t + 120.0, 0.0, v, 0.0) for t, v in rest_records(recs[-1][2], ocv(soc), 480.0, 5)], 0)
        qc, qd = q_end["chg"], q_end["dchg"]
        acc_e += e["chg"] - e["dchg"]
        summ.append("\t".join([str(cyc), str(cyc), f"{qc / 1000:.7E}", f"{qd / 1000:.7E}", f"{acc / 1000:.5E}", f"{e['chg'] / 1000:.5E}",
                               f"{e['dchg'] / 1000:.5E}", f"{acc_e / 1000:.5E}", f"{100 * qd / qc:.3f}", f"{100 * e['dchg'] / e['chg']:.3f}",
                               f"{V_MAX:.5E}", f"{V_MAX:.5E}", f"{V_MIN:.5E}", "0", "0"]))
    if with_records:
        lines = _report_head("일반 데이터 보고서", base, len(rows)) + [DC_HEADER]
        lines += ["\t".join([str(k)] + r) for k, r in enumerate(rows, start=1)]
        (folder / f"{base}_DC.txt").write_bytes(("\r\n".join(lines) + "\r\n").encode("cp949"))
    lines = _report_head("사이클 데이터 보고서", base, len(rows)) + [CYC_HEADER] + summ
    (folder / f"{base}_CYC.txt").write_bytes(("\r\n".join(lines) + "\r\n").encode("cp949"))


def main(out: Path) -> None:
    rng = random.Random(SEED)
    write_rate_cell(out / "SYNTHETIC_rate_test", rng)
    w = out / "SYNTHETIC_wonatech_txt"
    write_wonatech_cell(w, "SYNTHETIC_A", rng, cap=2.00, fade=0.004)
    write_wonatech_cell(w, "SYNTHETIC_B", rng, cap=1.94, fade=0.007)
    write_wonatech_cell(w, "SYNTHETIC_C", rng, cap=2.05, fade=0.005, with_records=False)
    for f in sorted(out.glob("SYNTHETIC_*/*")):
        print(f"{f.relative_to(out).as_posix()}  {f.stat().st_size:,} bytes")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent)
