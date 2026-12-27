"""합성 fixture 생성기 — 파일 구조의 여러 변형을 시험한다.

실제 장비 데이터가 아니라, 같은 파일 양식으로 만든 계산용 가상 데이터다.
"""
from pathlib import Path


def hms(sec: float) -> str:
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def write_cell(folder: Path, plan: list[dict], dt: float = 10.0, with_summary: bool = True, cap_unit: str = "mAh") -> Path:
    """plan: [{"cycle":1, "mode":1, "steps":[("Charge", I_mA, n_points), ("Cha-Rest", 0, n), ("Discharge", I_mA, n)]}, ...]
    전압: 충전 3.0 → 4.2 V 선형, 방전 4.2 → 3.0 V 선형. 용량: I × t (단계별 0 리셋)."""
    folder.mkdir(parents=True, exist_ok=True)
    k = 1.0 if cap_unit == "mAh" else 0.001
    head = [",Examination name,SYNTH,,,,Start date,2000/01/01 00:00:00", ",Comment,", ",Weight[g],1",
            "Time,Cycle,Mode,State,Cycle Time,Mode Time,Voltage,Capacity", "1ch,1ch,1ch,1ch,1ch,1ch,1ch,1ch",
            "-,-,-,-,-,-,-,-", f"[],[],[],[],[Sec],[Sec],[V],[{cap_unit}]"]
    rows, summ = [], []
    t = 0.0
    for c in plan:
        ct = 0.0
        q_hold = 0.0
        for state, i_ma, n in c["steps"]:
            for j in range(n):
                st = j * dt
                if state == "Charge":
                    v, q = 3.0 + 1.2 * j / max(n - 1, 1), i_ma * st / 3600.0
                elif state == "Discharge":
                    v, q = 4.2 - 1.2 * j / max(n - 1, 1), i_ma * st / 3600.0
                else:
                    v, q = 3.6, q_hold
                rows.append(f"{hms(t + st)},{c['cycle']},{c.get('mode', 1)},{state},{ct + st:g},{st:g},{v:.4f},{q * k:.10g}")
            dur = (n - 1) * dt
            if state in ("Charge", "Discharge"):
                q_hold = i_ma * dur / 3600.0
                summ.append(f"{hms(t + dur)},{c['cycle']},{c.get('mode', 1)},{state},{hms(ct + dur)},{hms(dur)},{q_hold * k:.10g},{dur / 3600:.6g},3.6,{q_hold * k:.10g}")
            t += dur
            ct += dur
    (folder / "ContinuationData.csv").write_text("\r\n".join(head + rows) + "\r\n", encoding="ascii")
    if with_summary:
        sh = head[:3] + ["Time,Cycle,Mode,State,Cycle Time,Mode Time,Capacity,Time,Average Voltage,Capacity absolute value",
                         ",".join(["1ch"] * 10), ",".join(["-"] * 10), f"[],[],[],[],[],[],[{cap_unit}],[Hr],[V],[{cap_unit}]"]
        (folder / "CycleData.csv").write_text("\r\n".join(sh + summ) + "\r\n", encoding="ascii")
    return folder


def simple_plan(n_cycles: int, i_chg: float = 1.0, i_dchg: float = 1.0, n_chg: int = 40, n_dchg: int = 37, start: int = 1) -> list[dict]:
    return [{"cycle": start + i, "mode": 1,
             "steps": [("Charge", i_chg, n_chg + i), ("Cha-Rest", 0, 7), ("Discharge", i_dchg, n_dchg + 2 * i), ("Dis-Rest", 0, 7)]}
            for i in range(n_cycles)]
