"""README 용 화면 캡처: examples/ 의 합성 데모 셀을 실제 MainWindow 에 불러와 docs/images/*.png 로 저장한다.

    python tools/make_screenshots.py

창은 화면에 띄우지 않는다(WA_DontShowOnScreen). Origin 은 실행하지 않는다.
"""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)                      # 화면에 절대 경로가 나오지 않도록 상대 경로로 불러온다

from PySide6.QtCore import Qt                   # noqa: E402
from PySide6.QtWidgets import QApplication      # noqa: E402

from cellstudio.ui.main_window import MainWindow   # noqa: E402

OUT = Path("docs/images")
OUT.mkdir(parents=True, exist_ok=True)

app = QApplication(sys.argv)
app.setStyle("Fusion")
font = app.font()
font.setFamily("Malgun Gothic")
font.setPointSize(9)
app.setFont(font)
w = MainWindow()
w.setAttribute(Qt.WA_DontShowOnScreen, True)
w.resize(1400, 900)
w.show()


def settle(timeout: float = 60.0) -> None:
    """로딩/재계산이 끝나고 잠시 조용해질 때까지 이벤트를 돌린다."""
    end, quiet = time.time() + timeout, time.time()
    while time.time() < end:
        app.processEvents()
        busy = (w._load_worker and w._load_worker.isRunning()) or w._analyze_timer.isActive()
        quiet = time.time() if busy else quiet
        if time.time() - quiet > 0.8:
            return
        time.sleep(0.01)
    raise TimeoutError("분석이 제한 시간 안에 끝나지 않았습니다.")


def shot(name: str) -> None:
    settle()
    f = OUT / f"{name}.png"
    if not w.grab().save(str(f)):
        raise OSError(f"저장 실패: {f}")
    print(f.as_posix(), f"{f.stat().st_size:,} bytes")


w.import_paths(["examples/SYNTHETIC_rate_test", "examples/SYNTHETIC_wonatech_txt"])
settle()
w.meta_widgets["one_c_current_mA"].setText("2")     # 데모용 1C 정의: 2 mA → C-rate 표시
w._on_meta_changed()
settle()
w.tabs.setCurrentIndex(2)
w.cycle_text.setText("1,4,7,10,13")
w._on_cycle_text_applied()
w.plot_tabs.setCurrentWidget(w.panels["voltage"])
shot("01_voltage_profile")
w.cycle_text.setText("1,7,18")
w._on_cycle_text_applied()
w.plot_tabs.setCurrentWidget(w.panels["dqdv"])
shot("02_dqdv")
w.plot_tabs.setCurrentWidget(w.panels["rate"])
shot("03_rate_capability")
w.tabs.setCurrentIndex(3)
shot("04_origin_export")
w.cell_list.setCurrentRow(1)                        # 원아테크 형식 셀
w.tabs.setCurrentIndex(0)
w.data_stack.findChild(type(w.tabs)).setCurrentIndex(1)
shot("05_column_mapping")
w._dirty = False
w.close()
