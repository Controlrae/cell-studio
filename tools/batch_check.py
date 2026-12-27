"""여러 셀 일괄 처리 + overlay Origin 생성 점검 (Origin 설치 필요).

    python tools/batch_check.py "<상위 폴더>" "<이름 필터>" "<cycle 선택>"
    python tools/batch_check.py examples/SYNTHETIC_wonatech_txt SYNTHETIC "1,5,10"
실패한 셀은 건너뛰고 나머지를 계속한다.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from cellstudio import parsers                                    # noqa: E402
from cellstudio.calculations import analyze, parse_cycle_text    # noqa: E402
from cellstudio.models.schema import AnalysisSettings, CellMeta   # noqa: E402
from cellstudio.origin import build_graphs, default_preset, run_job  # noqa: E402

root, flt, sel_text = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
OUT = Path(__file__).resolve().parents[1] / "outputs" / "_check" / "batch_overlay"
analyses, failed = [], []
for folder in (c for c in parsers.find_cell_folders(root) if flt in parsers.cell_name(c)):
    name = parsers.cell_name(folder)
    try:
        parsed = parsers.load(folder)
        a0 = analyze(parsed, CellMeta(cell_id=name), AnalysisSettings())
        sel, msgs = parse_cycle_text(sel_text, a0.available_cycles)
        a = analyze(parsed, CellMeta(cell_id=name), AnalysisSettings(selected_cycles=sel))
        analyses.append(a)
        print(f"OK   {name}: {len(parsed.records)} rows, cycles {a.available_cycles[0]}-{a.available_cycles[-1]} "
              f"({len(a.available_cycles)}), selected {sel} {msgs or ''}")
    except Exception as e:
        failed.append(name)
        print(f"FAIL {name}: {e}")
print(f"성공 {len(analyses)}, 실패 {len(failed)} {failed}")
preset = default_preset()
preset["export_formats"] = ["png"]
graphs = build_graphs(analyses, preset, ["voltage", "capacity", "mean_capacity"], overlay=True)
for g in graphs:
    print(f"  {g.id}: {len(g.curves)} curves; notes={g.notes}")
r = run_job({"out_dir": str(OUT), "project_name": "batch_overlay.opju", "preset": preset,
             "graphs": [g.to_dict() for g in graphs]}, timeout_s=400)
print("Origin:", {k: r.get(k) for k in ("ok", "exit_code", "elapsed_s", "project", "error")}, r.get("verify", {}).get("pages"))
sys.exit(0 if r["ok"] else 1)
