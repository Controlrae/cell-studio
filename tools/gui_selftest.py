"""실제 GUI 를 띄워 조작하고 화면을 캡처하는 점검 스크립트.

    python tools/gui_selftest.py [--origin]

입력은 examples/ 의 합성 데모 셀이다. --origin 을 주면 실제 Origin 으로 .opju 생성까지 점검한다(Origin 설치 필요).

결과: outputs/_selftest/ 아래 screenshots/*.png, report.json
대화상자는 자동 응답으로 대체하고 그 내용을 기록한다.
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from PySide6.QtCore import QTimer, Qt                       # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox     # noqa: E402

from cellstudio.ui.main_window import MainWindow            # noqa: E402
from cellstudio.origin.worker import origin_pids            # noqa: E402

SAMPLE = str(ROOT / "examples" / "SYNTHETIC_rate_test")
DO_ORIGIN = "--origin" in sys.argv
OUT = ROOT / "outputs" / "_selftest"
SHOTS = OUT / "screenshots"
SHOTS.mkdir(parents=True, exist_ok=True)
report = {"checks": [], "dialogs": [], "started": time.strftime("%Y-%m-%d %H:%M:%S")}

app = QApplication(sys.argv)
app.setStyle("Fusion")
f = app.font(); f.setFamily("Malgun Gothic"); f.setPointSize(9); app.setFont(f)


def fake(kind, ret):
    def _f(parent, title, text, *a, **k):
        report["dialogs"].append({"kind": kind, "title": title, "text": text})
        print(f"   [dialog:{kind}] {title}: {text[:120]!r}")
        return ret
    return staticmethod(_f)


QMessageBox.information = fake("information", QMessageBox.Ok)
QMessageBox.warning = fake("warning", QMessageBox.Ok)
QMessageBox.critical = fake("critical", QMessageBox.Ok)
QMessageBox.question = fake("question", QMessageBox.Discard)

w = MainWindow()
w.show()

# 이벤트 루프 지연 측정 (GUI 응답성)
lat = {"last": time.perf_counter(), "max": 0.0, "on": False}


def tick():
    now = time.perf_counter()
    if lat["on"]:
        lat["max"] = max(lat["max"], now - lat["last"] - 0.02)
    lat["last"] = now


tm = QTimer(); tm.setInterval(20); tm.timeout.connect(tick); tm.start()


def pump(sec=0.2):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


def wait(cond, timeout=60.0, what=""):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            app.processEvents()     # 작업 스레드가 끝난 직후 대기열에 남은 결과 signal 까지 반영
            return True
        time.sleep(0.005)
    print("   TIMEOUT waiting:", what)
    return False


def idle():
    return not (w._load_worker and w._load_worker.isRunning()) and not w._analyze_timer.isActive()


def shot(name):
    pump(0.4)
    w.grab().save(str(SHOTS / f"{name}.png"))


def check(name, ok, detail=""):
    report["checks"].append({"name": name, "ok": bool(ok), "detail": str(detail)})
    print(("PASS " if ok else "FAIL ") + name + (f" — {detail}" if detail else ""))


def main():
    pump(0.5)
    shot("01_empty")
    check("빈 상태 안내 표시", not w.project.cells and w.btn_origin.isEnabled() is False and not w.btn_open_opju.isEnabled())

    # 잘못된 입력
    w.import_paths([str(OUT / "없는 경로" / "x")])
    w.import_paths([str(ROOT / "cellstudio")])
    check("없는 경로/미지원 폴더 거부", not w.project.cells, f"dialogs={len(report['dialogs'])}")

    # 가져오기
    t0 = time.time()
    w.import_paths([SAMPLE])
    ok = wait(lambda: w.project.cells and w.project.cells[0].analysis is not None and idle(), 90, "import")
    pump(0.5); wait(idle, 60)
    c = w.project.cells[0]
    a = c.analysis
    check("데모 셀 가져오기 + 자동 분석", ok and a is not None, f"{time.time() - t0:.1f}s, cycles={a.available_cycles if a else None}")
    check("cycle 목록 자동 표시", w.cycle_list.count() == len(a.available_cycles), w.cycle_list.count())
    check("분석 직후 그래프 표시", w.panels["voltage"].has_data and w.panels["capacity"].has_data)
    w.tabs.setCurrentIndex(0); shot("02_data_raw")
    w.tabs.widget(0).findChild(type(w.plot_tabs)).setCurrentIndex(1); shot("03_data_mapping")
    w.tabs.widget(0).findChild(type(w.plot_tabs)).setCurrentIndex(3); shot("04_data_fileinfo")
    w.tabs.setCurrentIndex(1); shot("05_meta_form")
    w.tabs.setCurrentIndex(2)
    for i, nm in enumerate(["voltage", "dqdv", "capacity", "ce", "retention", "rate"]):
        w.plot_tabs.setCurrentIndex(i); shot(f"06_plot_{nm}")
    w.plot_tabs.setCurrentIndex(7); shot("07_cycle_table")
    w.plot_tabs.setCurrentIndex(9); shot("08_summary")

    # cycle 선택: 1개 / 여러 개 / 전체 / 잘못된 입력
    for text, n_cyc in (("2", 1), ("2,7,16-18", 5)):
        w.cycle_text.setText(text); w._on_cycle_text_applied()
        wait(lambda: not idle(), 3); wait(idle, 60); pump(0.3)
        a = c.analysis
        check(f"cycle 선택 '{text}'", a.settings.selected_cycles == sorted(a.settings.selected_cycles) and len(a.settings.selected_cycles) == n_cyc
              and len({k.cycle for k in a.voltage}) == n_cyc, f"curves={len(a.voltage)}")
    w.plot_tabs.setCurrentIndex(0); shot("09_selection_2_7_16-18")
    w._set_selection("all"); wait(lambda: not idle(), 3); wait(idle, 60); pump(0.3)
    a = c.analysis
    check("cycle 전체 선택", len({k.cycle for k in a.voltage}) == len(a.available_cycles), f"curves={len(a.voltage)} (cycle 19 는 충전만)")
    check("누락 branch 경고", any("branch 없음" in x.message or "branch 누락" in x.message for x in a.warnings))
    w.cycle_text.setText("2,abc,99"); w._on_cycle_text_applied(); wait(lambda: not idle(), 3); wait(idle, 60)
    check("잘못된 cycle 입력 안내", "abc" in w.cycle_msg.text() and "99" in w.cycle_msg.text(), w.cycle_msg.text())
    shot("10_bad_cycle_input")

    # 정규화: 질량 없이 active mass 선택 → 절대값 유지 + 경고
    w.cycle_text.setText("2,7,13"); w._on_cycle_text_applied(); wait(lambda: not idle(), 3); wait(idle, 60)
    w.norm_combo.setCurrentIndex(w.norm_combo.findData("active_mass")); wait(lambda: not idle(), 3); wait(idle, 60)
    a = c.analysis
    check("질량 미입력 시 절대값 유지", a.norm.mode == "absolute" and a.norm.cap_unit == "mAh", a.norm.note)
    q_abs = float(a.cycles.loc[a.cycles.cycle == 2, "Q_dchg"].iloc[0])
    # 단위 환산 검증용 시험값 (실제 셀 값이 아님 — 검증 후 지움)
    w.meta_widgets["active_mass_mg"].setText("20"); w._on_meta_changed(); wait(lambda: not idle(), 3); wait(idle, 60)
    a = c.analysis
    q_g = float(a.cycles.loc[a.cycles.cycle == 2, "Q_dchg"].iloc[0])
    check("정규화 환산 (시험값 20 mg → ×50)", a.norm.cap_unit == "mAh/g" and abs(q_g - q_abs * 50) < 1e-9 * max(1, q_g), f"{q_abs:.6f} mAh → {q_g:.4f} mAh/g")
    w.meta_widgets["active_mass_mg"].setText(""); w._on_meta_changed()
    w.norm_combo.setCurrentIndex(w.norm_combo.findData("absolute")); wait(lambda: not idle(), 3); wait(idle, 60)
    check("시험값 제거 후 절대값 복귀", c.meta.active_mass_mg is None and c.analysis.norm.cap_unit == "mAh")

    # 프로젝트 저장 (한글·공백 경로) / 복원
    proj = OUT / "한글 경로 테스트" / "프로젝트 1.csproj.json"
    if proj.exists():
        proj.unlink()
    check("프로젝트 저장 (한글/공백 경로)", w.save_project_as(str(proj)) and proj.exists(), proj)

    if DO_ORIGIN:
        before = origin_pids()
        w.tabs.setCurrentIndex(3)
        check("생성 전 열기 버튼 비활성", not w.btn_open_opju.isEnabled())
        w.export_checks["png"].setChecked(True)
        pump(0.2)
        lat.update(max=0.0, on=True, last=time.perf_counter())
        w.generate_origin()
        pump(1.0); shot("11_origin_running")
        check("Origin 작업 중 취소 버튼 활성", w.btn_origin_cancel.isEnabled() and not w.btn_origin.isEnabled())
        ok = wait(lambda: w._origin_worker is None, 400, "origin")
        lat["on"] = False
        st = w.project.origin_status()
        r = w.project.origin_result
        check("Origin .opju 생성", ok and st == "fresh" and Path(r.get("project", "")).exists(), r.get("project"))
        check("재열기 검증 일치", r.get("verify", {}).get("match") is True, r.get("verify", {}).get("pages"))
        check("Origin 작업 중 GUI 응답 (이벤트 루프 최대 지연)", lat["max"] < 0.5, f"{lat['max'] * 1000:.0f} ms")
        check("생성 후 열기 버튼 활성", w.btn_open_opju.isEnabled())
        shot("12_origin_done")
        # 설정 변경 → 오래됨 표시
        w.preset_widgets["line_width"][1].setValue(3.0); pump(0.3)
        check("설정 변경 후 '오래됨' 표시", w.project.origin_status() == "stale" and "오래됨" in w.origin_status.text())
        shot("13_origin_stale")
        w.preset_widgets["line_width"][1].setValue(2.0); pump(0.3)
        check("설정 복귀 시 '최신'", w.project.origin_status() == "fresh")
        # timeout 처리
        n_dialog = len(report["dialogs"])
        w.timeout_spin.setValue(30)
        w._run_origin({**json.loads((w.project.origin_dir() / "job.json").read_text(encoding="utf-8")),
                       "out_dir": str(OUT / "timeout_case")}, timeout=6)
        wait(lambda: w._origin_worker is None, 120, "timeout case")
        pump(1.0)
        check("Origin timeout 처리 (6 s 제한)", any("제한 시간" in d["text"] for d in report["dialogs"][n_dialog:]))
        check("timeout 후 기존 결과물 유지", w.project.origin_status() == "fresh" and Path(r["project"]).exists())
        time.sleep(3)
        check("이 앱이 띄운 Origin 프로세스가 남지 않음", origin_pids() <= before, f"before={sorted(before)} after={sorted(origin_pids())}")
        w.timeout_spin.setValue(300)
    w.save_project()
    sel_before = list(c.settings.selected_cycles)
    w._dirty = False
    w.new_project(); pump(0.3)
    check("새 프로젝트 = 빈 상태", not w.project.cells)
    w.open_project(str(proj))
    wait(lambda: w.project.cells and w.project.cells[0].analysis is not None and idle(), 90, "reopen"); pump(0.5)
    c2 = w.project.cells[0]
    check("프로젝트 복원: 설정·결과", c2.settings.selected_cycles == sel_before and c2.analysis is not None and w.panels["voltage"].has_data,
          f"selected={c2.settings.selected_cycles}")
    if DO_ORIGIN:
        check("프로젝트 복원: Origin 결과 최신 여부", w.project.origin_status() == "fresh", w.project.origin_status())
    w.tabs.setCurrentIndex(2); w.plot_tabs.setCurrentIndex(0); shot("14_reopened")
    # 원본 이동 시뮬레이션 (프로젝트 사본의 경로만 바꿈 — 원본은 건드리지 않음)
    d = json.loads(proj.read_text(encoding="utf-8"))
    d["cells"][0]["source_path"] = str(OUT / "이동된 폴더" / "cell")
    moved = proj.with_name("이동된 원본.csproj.json")
    moved.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    w._dirty = False
    w.open_project(str(moved)); pump(0.5)
    check("원본 누락 표시 + 재연결 버튼", w.project.cells[0].missing and w.btn_relink.isEnabled() and "원본 없음" in w.cell_list.item(0).text())
    w.tabs.setCurrentIndex(0); shot("15_missing_source")
    w._dirty = False
    report["event_loop_max_latency_ms"] = round(lat["max"] * 1000)
    report["passed"] = sum(1 for x in report["checks"] if x["ok"])
    report["failed"] = sum(1 for x in report["checks"] if not x["ok"])
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n{report['passed']} passed, {report['failed']} failed → {OUT / 'report.json'}")
    w.close()
    app.exit(0 if report["failed"] == 0 else 1)


def guarded():
    try:
        main()
    except Exception:
        import traceback
        traceback.print_exc()
        app.exit(2)


QTimer.singleShot(300, guarded)
sys.exit(app.exec())
