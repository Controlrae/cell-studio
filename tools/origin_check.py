"""명령줄 검증: 데이터 → 분석 → Origin .opju 생성 (Origin 설치 필요).

    python tools/origin_check.py smoke
    python tools/origin_check.py examples/SYNTHETIC_rate_test "2" "2,7,13" "all"     # cycle 선택을 바꿔 가며 생성
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from cellstudio import parsers                                    # noqa: E402
from cellstudio.calculations import analyze, parse_cycle_text    # noqa: E402
from cellstudio.models.schema import AnalysisSettings, CellMeta   # noqa: E402
from cellstudio.origin import build_graphs, default_preset, run_job, smoke_job  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "outputs" / "_check"


def show(ev):
    if ev.get("event") in ("labtalk_failed", "warning", "error", "saved", "verify", "exported", "version"):
        print("   ", json.dumps(ev, ensure_ascii=False))


def main():
    if sys.argv[1] == "smoke":
        r = run_job(smoke_job(OUT / "smoke"), timeout_s=120, on_event=show)
        print("SMOKE", {k: r.get(k) for k in ("ok", "exit_code", "timed_out", "elapsed_s", "project", "verify", "error")})
        return 0 if r["ok"] else 1
    parsed = parsers.load(sys.argv[1])
    cell = parsers.cell_name(sys.argv[1])
    rc = 0
    for text in sys.argv[2:]:
        st0 = AnalysisSettings()
        a0 = analyze(parsed, CellMeta(cell_id=cell), st0)
        sel = a0.available_cycles if text == "all" else parse_cycle_text(text, a0.available_cycles)[0]
        a = analyze(parsed, CellMeta(cell_id=cell), AnalysisSettings(selected_cycles=sel))
        preset = default_preset()
        preset["export_formats"] = ["png"]
        graphs = build_graphs([a], preset)
        tag = "sel_" + ("all" if text == "all" else text.replace(",", "_").replace("-", "to"))
        job = {"out_dir": str(OUT / tag), "project_name": f"{tag}.opju", "preset": preset,
               "graphs": [g.to_dict() for g in graphs], "per_graph_projects": False}
        r = run_job(job, timeout_s=300, on_event=show)
        vp = next(g for g in graphs if g.kind == "voltage")
        print(f"[{text}] cycles={len(sel)} VP curves={len(vp.curves)} ok={r['ok']} exit={r['exit_code']} "
              f"{r['elapsed_s']}s verify={r.get('verify', {}).get('pages')} failed_lt={len(r.get('failed_labtalk', []))} err={r.get('error')}")
        rc |= 0 if r["ok"] else 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
