"""Cell Studio 메인 창."""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QColor, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDockWidget, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
                               QSpinBox, QSplitter, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
                               QHeaderView)

from .. import __author__, __version__, parsers
from ..calculations import default_cycle_selection, parse_cycle_text, role_defaults
from ..calculations.core import _ranges
from ..models.schema import NORMALIZATIONS, CellMeta, Warn
from ..origin import GRAPH_KINDS, build_graphs, smoke_job
from ..origin.preset import (EXPORT_FORMATS, PALETTES, SYMBOLS, UNSUPPORTED, default_preset, load_preset, merged,
                             save_preset)
from ..projects import CellState, Project, safe_filename
from .widgets import OptFloat, PlotPanel, StackWithEmpty, dspin, make_table
from .workers import LoadAnalyzeWorker, OriginWorker

PLOT_KINDS = ["voltage", "dqdv", "capacity", "ce", "retention", "rate", "mean_capacity"]
LEVEL_KO = {"info": "정보", "warning": "경고", "error": "오류"}
LEVEL_COLOR = {"info": "#2c3e50", "warning": "#b9770e", "error": "#c0392b"}

CYCLE_COLUMNS = [
    ("cycle", "Cycle"), ("block", "블록(Mode)"), ("Q_chg", "충전 용량"), ("Q_dchg", "방전 용량"),
    ("Q_summary_chg", "충전(요약파일)"), ("Q_summary_dchg", "방전(요약파일)"),
    ("CE_pct", "CE (%)"), ("retention_pct", "Retention (%)"), ("Q_irr", "비가역 용량"),
    ("I_chg_mA", "충전 전류 (mA)"), ("I_dchg_mA", "방전 전류 (mA)"), ("C_rate_chg", "충전 C-rate"), ("C_rate_dchg", "방전 C-rate"),
    ("Vcut_chg", "충전 종료 V"), ("Vcut_dchg", "방전 종료 V"), ("cv_detected", "CV 감지"), ("cv_ratio_pct", "CV 용량비 (%)"),
    ("I_cv_end_mA", "CV 종료 전류 (mA)"), ("rest_after_chg_s", "충전 후 휴지 (s)"), ("rest_after_dchg_s", "방전 후 휴지 (s)"),
    ("E_chg", "충전 에너지"), ("E_dchg", "방전 에너지"), ("Vmean_chg", "평균 충전 V"), ("Vmean_dchg", "평균 방전 V"),
    ("Vmedian_dchg", "Median 방전 V"), ("hysteresis_V", "Hysteresis (V)"),
    ("dcir_chg_est_ohm", "추정 DCIR 충전 (Ω)"), ("dcir_dchg_est_ohm", "추정 DCIR 방전 (Ω)"),
    ("excluded", "제외"), ("anomaly", "이상 표시"),
]
RATE_COLUMNS = [("group", "묶음"), ("cycles", "Cycle"), ("n", "n"), ("I_chg_mA", "충전 전류 (mA)"), ("I_dchg_mA", "방전 전류 (mA)"),
                ("C_rate_chg", "충전 C-rate"), ("C_rate_dchg", "방전 C-rate"), ("Q_dchg_mean", "방전 용량 평균"),
                ("Q_dchg_sd", "SD"), ("CE_mean", "CE 평균 (%)"), ("retention_mean", "Retention 평균 (%)")]
SEG_COLUMNS = [("segment_id", "Segment"), ("cycle", "Cycle"), ("block", "블록"), ("step", "Step"), ("state_raw", "State(원문)"),
               ("state", "State"), ("n_points", "점 수"), ("row_first", "원본 첫 행"), ("row_last", "원본 끝 행"),
               ("duration_s", "지속 (s)"), ("record_interval_s", "기록 간격 (s)"), ("V_start", "시작 V"), ("V_end", "종료 V"),
               ("capacity_mAh", "용량 (mAh)"), ("current_mA", "전류 (mA)"), ("current_source", "전류 출처"),
               ("cv_detected", "CV"), ("cc_capacity_mAh", "CC 용량"), ("cv_capacity_mAh", "CV 용량"), ("energy_mWh", "에너지 (mWh)")]

# (key, 라벨, 종류, 옵션)
PRESET_FORM = [
    ("페이지 / 레이어", [
        ("template", "Origin 템플릿 (.otp/.otpu)", "file", None),
        ("page_width", "Page 너비", "float", (10, 2000, 1)), ("page_height", "Page 높이", "float", (10, 2000, 1)),
        ("page_unit", "Page 단위", "choice", ["mm", "cm", "inch", "pt"]),
        ("layer_left", "Layer Left", "float", (0, 2000, 1)), ("layer_top", "Layer Top", "float", (0, 2000, 1)),
        ("layer_width", "Layer Width", "float", (1, 2000, 1)), ("layer_height", "Layer Height", "float", (1, 2000, 1)),
        ("layer_unit", "Layer 단위", "choice", ["mm", "cm", "inch", "pt", "% page"]),
    ]),
    ("글꼴 / 제목 / 범례", [
        ("font", "글꼴", "choice", ["Arial", "Times New Roman", "Helvetica", "Calibri", "Malgun Gothic"]),
        ("title_on", "그래프 제목 표시", "bool", None), ("title_pt", "제목 크기 (pt)", "float", (4, 100, 1)),
        ("axis_title_pt", "축 제목 크기 (pt)", "float", (4, 100, 1)), ("tick_label_pt", "눈금 라벨 크기 (pt)", "float", (4, 100, 1)),
        ("legend_on", "범례 표시", "bool", None), ("legend_pt", "범례 크기 (pt)", "float", (4, 200, 1)),
        ("legend_auto_shrink", "항목이 많으면 범례 자동 축소", "bool", None),
        ("legend_frame", "범례 테두리", "bool", None),
        ("legend_x", "범례 위치 X (0–1)", "float", (-0.5, 1.5, 0.05)), ("legend_y", "범례 위치 Y (0–1)", "float", (-0.5, 1.5, 0.05)),
        ("legend_text", "범례 문구 (비우면 자동)", "text", None),
    ]),
    ("축", [
        ("x_min", "X 최소 (Voltage profile)", "opt", None), ("x_max", "X 최대", "opt", None), ("x_major", "X 주눈금 간격", "opt", None),
        ("y_min", "Y 최소 (Voltage profile)", "opt", None), ("y_max", "Y 최대", "opt", None), ("y_major", "Y 주눈금 간격", "opt", None),
        ("minor_ticks", "보조 눈금 수", "int", (0, 9)), ("tick_direction", "눈금 방향", "choice", ["in", "out"]),
        ("tick_length", "눈금 길이", "float", (0, 40, 1)), ("axis_line_width", "축 선 두께", "float", (0.1, 10, 0.25)),
        ("frame", "위/오른쪽 축선 (box)", "bool", None), ("grid", "격자", "bool", None),
        ("x_log", "X 축 log", "bool", None), ("y_log", "Y 축 log", "bool", None),
    ]),
    ("선 / 기호 / 색", [
        ("line_width", "선 두께 (pt)", "float", (0.1, 10, 0.25)), ("symbol", "기호", "choice", list(SYMBOLS)),
        ("symbol_size", "기호 크기", "float", (1, 40, 1)), ("palette", "색 팔레트", "choice", list(PALETTES)),
    ]),
]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.project = Project()
        self.current: Optional[CellState] = None
        self._loading_form = False
        self._load_worker: Optional[LoadAnalyzeWorker] = None
        self._origin_worker: Optional[OriginWorker] = None
        self._origin_job_hash = ""
        self._origin_is_smoke = False
        self._dirty = False
        self._analyze_timer = QTimer(self)
        self._analyze_timer.setSingleShot(True)
        self._analyze_timer.setInterval(500)
        self._analyze_timer.timeout.connect(self._reanalyze_current)
        self.setAcceptDrops(True)
        self.resize(1480, 920)
        self._build_menu()
        self._build_ui()
        self._refresh_all()
        self.log(f"Cell Studio {__version__} 시작. 등록된 파서: " + ", ".join(p.name for p in parsers.parsers()))

    # ================================================================ UI 구성
    def _build_menu(self):
        m = self.menuBar().addMenu("프로젝트(&P)")
        for text, slot, key in (("새 프로젝트", self.new_project, "Ctrl+N"), ("열기…", self.open_project, "Ctrl+O"),
                                ("저장", self.save_project, "Ctrl+S"), ("다른 이름으로 저장…", self.save_project_as, "Ctrl+Shift+S")):
            a = QAction(text, self)
            a.setShortcut(key)
            a.triggered.connect(slot)
            m.addAction(a)
        m.addSeparator()
        a = QAction("끝내기", self)
        a.triggered.connect(self.close)
        m.addAction(a)
        m = self.menuBar().addMenu("데이터(&D)")
        for text, slot in (("셀 폴더 가져오기…", self.import_folder), ("파일 가져오기…", self.import_files),
                           ("폴더 일괄 가져오기 (하위 폴더의 여러 셀)…", self.import_folder),
                           ("선택 셀 원본 재연결…", self.relink_current), ("선택 셀 제거", self.remove_current)):
            a = QAction(text, self)
            a.triggered.connect(slot)
            m.addAction(a)
        m = self.menuBar().addMenu("서식 preset(&F)")
        for text, slot in (("preset 불러오기 (JSON)…", self.import_preset), ("preset 내보내기 (JSON)…", self.export_preset),
                           ("기본값으로 되돌리기", self.reset_preset)):
            a = QAction(text, self)
            a.triggered.connect(slot)
            m.addAction(a)
        m = self.menuBar().addMenu("도움말(&H)")
        a = QAction("정보 (About)", self)
        a.triggered.connect(self._about)
        m.addAction(a)

    def _about(self):
        QMessageBox.about(self, "Cell Studio 정보",
                          f"<b>Cell Studio</b> v{__version__}<br><br>"
                          f"원작자 (Author): <b>{__author__}</b><br>"
                          f"ⓒ 2026 {__author__}. All rights reserved.")

    def _build_ui(self):
        # ---- 왼쪽: 셀 목록
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(6, 6, 6, 6)
        ll.addWidget(QLabel("<b>셀 목록</b>  <span style='color:#777'>(체크 = 비교·Origin 대상)</span>"))
        self.cell_list = QListWidget()
        self.cell_list.currentRowChanged.connect(self._on_cell_selected)
        self.cell_list.itemChanged.connect(self._on_cell_checked)
        self.cell_empty = StackWithEmpty(self.cell_list, "아직 셀이 없습니다.\n\n폴더/파일을 이 창에 끌어다 놓거나\n아래 버튼으로 가져오세요.")
        ll.addWidget(self.cell_empty, 1)
        row = QHBoxLayout()
        b = QPushButton("폴더 가져오기…")
        b.clicked.connect(self.import_folder)
        row.addWidget(b)
        b = QPushButton("파일…")
        b.clicked.connect(self.import_files)
        row.addWidget(b)
        ll.addLayout(row)
        row = QHBoxLayout()
        self.btn_relink = QPushButton("원본 재연결…")
        self.btn_relink.clicked.connect(self.relink_current)
        row.addWidget(self.btn_relink)
        self.btn_remove = QPushButton("제거")
        self.btn_remove.clicked.connect(self.remove_current)
        row.addWidget(self.btn_remove)
        ll.addLayout(row)
        self.load_progress = QProgressBar()
        self.load_progress.setVisible(False)
        ll.addWidget(self.load_progress)

        # ---- 가운데: 탭
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_data_tab(), "① 데이터")
        self.tabs.addTab(self._build_meta_tab(), "② 셀 정보")
        self.tabs.addTab(self._build_analysis_tab(), "③ 분석")
        self.tabs.addTab(self._build_origin_tab(), "④ Origin")

        split = QSplitter(Qt.Horizontal)
        split.addWidget(left)
        split.addWidget(self.tabs)
        split.setStretchFactor(1, 1)
        split.setSizes([230, 1250])
        self.setCentralWidget(split)

        # ---- 아래: 경고 / 로그
        dock = QDockWidget("경고 · 작업 로그", self)
        dock.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)
        self.bottom_tabs = QTabWidget()
        self.warn_table = QTableWidget(0, 3)
        self.warn_table.setHorizontalHeaderLabels(["수준", "셀", "내용"])
        self.warn_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.warn_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.warn_table.verticalHeader().setVisible(False)
        self.warn_table.setWordWrap(True)
        self.warn_stack = StackWithEmpty(self.warn_table, "경고가 없습니다.")
        self.bottom_tabs.addTab(self.warn_stack, "경고")
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        self.bottom_tabs.addTab(self.log_view, "작업 로그")
        dock.setWidget(self.bottom_tabs)
        self.addDockWidget(Qt.BottomDockWidgetArea, dock)
        self.resizeDocks([dock], [190], Qt.Vertical)
        self.status = QLabel("")
        self.statusBar().addPermanentWidget(self.status)
        author = QLabel(f"© {__author__}")
        author.setStyleSheet("color:#889; padding:0 8px;")
        self.statusBar().addPermanentWidget(author)

    # ---------------------------------------------------------------- 탭 1: 데이터
    def _build_data_tab(self) -> QWidget:
        t = QTabWidget()
        self.raw_view, self.raw_model = make_table(False)
        t.addTab(self.raw_view, "원본 표")
        self.map_view, self.map_model = make_table()
        t.addTab(self.map_view, "컬럼 매핑")
        self.seg_view, self.seg_model = make_table(False)
        t.addTab(self.seg_view, "구간(segment)")
        self.file_info = QPlainTextEdit()
        self.file_info.setReadOnly(True)
        t.addTab(self.file_info, "파일 · 메타데이터")
        self.data_stack = StackWithEmpty(t, "데이터가 없습니다.\n\n왼쪽에서 셀 폴더를 가져오면 원본 표, 컬럼 매핑, 구간 정보가 여기에 표시됩니다.")
        return self.data_stack

    # ---------------------------------------------------------------- 탭 2: 셀 정보
    def _build_meta_tab(self) -> QWidget:
        w = QWidget()
        form_host = QVBoxLayout(w)
        note = QLabel("값을 모르면 비워 두세요. 비어 있는 값은 계산에 쓰이지 않으며, 임의의 기본값으로 채워지지 않습니다. "
                      "파일의 Weight[g] 메타데이터는 자동으로 적용되지 않습니다.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#555; padding:4px;")
        form_host.addWidget(note)
        cols = QHBoxLayout()
        self.meta_widgets: dict[str, QWidget] = {}

        def group(title, fields):
            g = QGroupBox(title)
            f = QFormLayout(g)
            for key, label, kind, opt in fields:
                if kind == "text":
                    wd = QLineEdit()
                    wd.setPlaceholderText(opt or "미입력")
                    wd.editingFinished.connect(self._on_meta_changed)
                elif kind == "opt":
                    wd = OptFloat("미입력", opt or "")
                    wd.editingFinished.connect(self._on_meta_changed)
                elif kind == "choice":
                    wd = QComboBox()
                    for value, text in opt:
                        wd.addItem(text, value)
                    wd.currentIndexChanged.connect(self._on_meta_changed)
                self.meta_widgets[key] = wd
                f.addRow(label, wd)
            return g

        c1 = QVBoxLayout()
        c1.addWidget(group("셀", [
            ("cell_id", "Cell ID", "text", None),
            ("electrode_role", "전극 종류", "choice", [("", "미지정"), ("cathode", "cathode"), ("anode", "anode"), ("full-cell", "full-cell")]),
            ("cell_type", "Cell type", "text", "예: coin 2032"), ("counter_electrode", "Counter electrode", "text", None),
            ("electrolyte", "Electrolyte", "text", None), ("temperature_C", "온도", "opt", "°C"),
            ("notes", "메모", "text", None)]))
        c1.addWidget(group("시험 조건 (사용자 정의)", [
            ("voltage_min_V", "Voltage window 하한", "opt", "V"), ("voltage_max_V", "Voltage window 상한", "opt", "V"),
            ("formation_cycles", "Formation cycle 수", "opt", "회"), ("formation_rate", "Formation rate", "text", None),
            ("rate_protocol_note", "Rate protocol (사용자 정의)", "text", "예: 0.1C×4, 0.3C×3 …")]))
        c1.addStretch(1)
        c2 = QVBoxLayout()
        c2.addWidget(group("전극 / 질량", [
            ("active_mass_mg", "활물질 질량", "opt", "mg"), ("active_fraction", "활물질 분율 (0–1)", "opt", ""),
            ("electrode_mass_mg", "전극 총 질량", "opt", "mg"), ("electrode_mass_definition", "전극 질량의 정의", "text", "예: 집전체 제외 합제"),
            ("collector_mass_mg", "집전체 질량", "opt", "mg"), ("area_cm2", "전극 면적", "opt", "cm²"),
            ("loading_mg_cm2", "Loading", "opt", "mg/cm²"), ("thickness", "두께", "opt", ""), ("thickness_unit", "두께 단위", "text", "µm"),
            ("density", "밀도", "opt", ""), ("density_unit", "밀도 단위", "text", "g/cm³")]))
        c2.addWidget(group("용량 기준", [
            ("reference_capacity_mAh_g", "이론/기준 용량", "opt", "mAh/g"), ("one_c_definition", "1C 정의 (설명)", "text", "예: 1C = 180 mA/g"),
            ("one_c_current_mA", "1C 전류", "opt", "mA")]))
        c2.addStretch(1)
        cols.addLayout(c1)
        cols.addLayout(c2)
        inner = QWidget()
        inner.setLayout(cols)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(inner)
        form_host.addWidget(sc, 1)
        self.meta_stack = StackWithEmpty(w, "셀을 선택하면 메타데이터 입력 폼이 표시됩니다.")
        return self.meta_stack

    # ---------------------------------------------------------------- 탭 3: 분석
    def _build_analysis_tab(self) -> QWidget:
        ctrl = QWidget()
        cl = QVBoxLayout(ctrl)
        cl.setContentsMargins(6, 6, 6, 6)
        g = QGroupBox("Cycle 선택")
        gl = QVBoxLayout(g)
        self.cycle_list = QListWidget()
        self.cycle_list.itemChanged.connect(self._on_cycle_list_changed)
        self.cycle_list.setMinimumHeight(170)
        gl.addWidget(self.cycle_list)
        row = QHBoxLayout()
        for text, slot in (("전체", lambda: self._set_selection("all")), ("해제", lambda: self._set_selection("none")),
                           ("기본", lambda: self._set_selection("default"))):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        gl.addLayout(row)
        self.cycle_text = QLineEdit()
        self.cycle_text.setPlaceholderText("예: 1,2,10-20  (Enter 로 적용)")
        self.cycle_text.returnPressed.connect(self._on_cycle_text_applied)
        gl.addWidget(self.cycle_text)
        self.cycle_msg = QLabel("")
        self.cycle_msg.setWordWrap(True)
        self.cycle_msg.setStyleSheet("color:#b9770e;")
        gl.addWidget(self.cycle_msg)
        f = QFormLayout()
        self.exclude_text = QLineEdit()
        self.exclude_text.setPlaceholderText("예: 1  (Enter 로 적용)")
        self.exclude_text.returnPressed.connect(self._on_settings_changed)
        self.exclude_text.editingFinished.connect(self._on_settings_changed)
        f.addRow("제외 cycle", self.exclude_text)
        self.ref_combo = QComboBox()
        self.ref_combo.currentIndexChanged.connect(self._on_settings_changed)
        f.addRow("기준 cycle (retention)", self.ref_combo)
        gl.addLayout(f)
        cl.addWidget(g)

        g = QGroupBox("계산 설정")
        f = QFormLayout(g)
        self.norm_combo = QComboBox()
        for k, v in NORMALIZATIONS.items():
            self.norm_combo.addItem(v, k)
        self.norm_combo.currentIndexChanged.connect(self._on_settings_changed)
        f.addRow("정규화", self.norm_combo)
        self.norm_note = QLabel("")
        self.norm_note.setWordWrap(True)
        self.norm_note.setStyleSheet("color:#555;")
        f.addRow(self.norm_note)
        self.capsrc_combo = QComboBox()
        self.capsrc_combo.addItem("연속 기록의 마지막 값", "records")
        self.capsrc_combo.addItem("장비 요약 파일 값", "summary")
        self.capsrc_combo.currentIndexChanged.connect(self._on_settings_changed)
        f.addRow("Cycle 용량 출처", self.capsrc_combo)
        self.ce_combo = QComboBox()
        self.ce_combo.addItem("방전 / 충전", "dchg/chg")
        self.ce_combo.addItem("충전 / 방전", "chg/dchg")
        self.ce_combo.currentIndexChanged.connect(self._on_settings_changed)
        f.addRow("CE 정의", self.ce_combo)
        self.bin_spin = dspin(0.0005, 0.2, 0.001, 4, "V")
        self.bin_spin.valueChanged.connect(self._on_settings_changed)
        f.addRow("dQ/dV voltage bin", self.bin_spin)
        self.sg_win = QSpinBox()
        self.sg_win.setRange(1, 201)
        self.sg_win.setSingleStep(2)
        self.sg_win.valueChanged.connect(self._on_settings_changed)
        f.addRow("Savitzky-Golay window (1 = 평활 없음)", self.sg_win)
        self.sg_order = QSpinBox()
        self.sg_order.setRange(1, 5)
        self.sg_order.valueChanged.connect(self._on_settings_changed)
        f.addRow("Savitzky-Golay 차수", self.sg_order)
        self.fit_a = OptFloat("자동")
        self.fit_b = OptFloat("자동")
        self.fit_a.editingFinished.connect(self._on_settings_changed)
        self.fit_b.editingFinished.connect(self._on_settings_changed)
        row = QHBoxLayout()
        row.addWidget(self.fit_a)
        row.addWidget(QLabel("~"))
        row.addWidget(self.fit_b)
        f.addRow("Fade fitting cycle 범위", row)
        cl.addWidget(g)
        self.compare_chk = QCheckBox("체크한 셀 모두 겹쳐 보기 (overlay)")
        self.compare_chk.toggled.connect(self._refresh_graphs)
        cl.addWidget(self.compare_chk)
        row = QHBoxLayout()
        self.btn_analyze = QPushButton("분석 실행")
        self.btn_analyze.setStyleSheet("font-weight:bold; padding:6px;")
        self.btn_analyze.clicked.connect(self._reanalyze_current)
        row.addWidget(self.btn_analyze)
        self.btn_apply_all = QPushButton("이 설정을 체크한 셀 전체에 적용")
        self.btn_apply_all.clicked.connect(self._apply_settings_to_all)
        row.addWidget(self.btn_apply_all)
        cl.addLayout(row)
        self.analysis_state = QLabel("")
        self.analysis_state.setWordWrap(True)
        cl.addWidget(self.analysis_state)
        cl.addStretch(1)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(ctrl)
        sc.setMinimumWidth(450)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self.plot_tabs = QTabWidget()
        self.panels: dict[str, PlotPanel] = {}
        for k in PLOT_KINDS:
            p = PlotPanel()
            self.panels[k] = p
            self.plot_tabs.addTab(p, GRAPH_KINDS.get(k, k))
        self.cyc_view, self.cyc_model = make_table(False)
        self.plot_tabs.addTab(self.cyc_view, "Cycle 표")
        self.rate_view, self.rate_model = make_table()
        self.plot_tabs.addTab(self.rate_view, "Rate 요약")
        self.summary_view = QPlainTextEdit()
        self.summary_view.setReadOnly(True)
        self.plot_tabs.addTab(self.summary_view, "요약 · 정의")

        sp = QSplitter(Qt.Horizontal)
        sp.addWidget(sc)
        sp.addWidget(self.plot_tabs)
        sp.setStretchFactor(1, 1)
        sp.setSizes([460, 770])
        self.analysis_stack = StackWithEmpty(sp, "분석할 셀이 없습니다.\n\n셀을 가져오면 사용 가능한 cycle 목록이 자동으로 표시되고, 분석 결과 그래프가 바로 나타납니다.")
        return self.analysis_stack

    # ---------------------------------------------------------------- 탭 4: Origin
    def _build_origin_tab(self) -> QWidget:
        self.preset_widgets: dict[str, tuple[str, QWidget]] = {}
        form = QWidget()
        fl = QVBoxLayout(form)
        self.preset_name = QLabel("")
        fl.addWidget(self.preset_name)
        for title, fields in PRESET_FORM:
            g = QGroupBox(title)
            f = QFormLayout(g)
            for key, label, kind, opt in fields:
                if kind == "float":
                    wd = dspin(opt[0], opt[1], opt[2], 2)
                    wd.valueChanged.connect(self._on_preset_changed)
                elif kind == "int":
                    wd = QSpinBox()
                    wd.setRange(opt[0], opt[1])
                    wd.valueChanged.connect(self._on_preset_changed)
                elif kind == "bool":
                    wd = QCheckBox()
                    wd.toggled.connect(self._on_preset_changed)
                elif kind == "choice":
                    wd = QComboBox()
                    wd.addItems(opt)
                    wd.currentIndexChanged.connect(self._on_preset_changed)
                elif kind == "opt":
                    wd = OptFloat("자동")
                    wd.editingFinished.connect(self._on_preset_changed)
                elif kind == "text":
                    wd = QLineEdit()
                    wd.editingFinished.connect(self._on_preset_changed)
                elif kind == "file":
                    wd = QLineEdit()
                    wd.setPlaceholderText("비우면 Origin 내장 line 템플릿")
                    wd.editingFinished.connect(self._on_preset_changed)
                    hb = QHBoxLayout()
                    hb.addWidget(wd)
                    b = QPushButton("찾기…")
                    b.clicked.connect(self._browse_template)
                    hb.addWidget(b)
                    self.preset_widgets[key] = (kind, wd)
                    f.addRow(label, hb)
                    continue
                self.preset_widgets[key] = (kind, wd)
                f.addRow(label, wd)
            fl.addWidget(g)
        g = QGroupBox("이미지 내보내기 (선택 사항 — 모두 끄면 .opju 만 생성)")
        f = QFormLayout(g)
        row = QHBoxLayout()
        self.export_checks: dict[str, QCheckBox] = {}
        for fmt in EXPORT_FORMATS:
            c = QCheckBox(fmt.upper())
            c.toggled.connect(self._on_preset_changed)
            self.export_checks[fmt] = c
            row.addWidget(c)
        row.addStretch(1)
        f.addRow("형식", row)
        self.dpi_spin = QSpinBox()
        self.dpi_spin.setRange(50, 1200)
        self.dpi_spin.setSingleStep(50)
        self.dpi_spin.valueChanged.connect(self._on_preset_changed)
        f.addRow("DPI (PNG/TIFF)", self.dpi_spin)
        self.transparent_chk = QCheckBox("투명 배경 — 미지원")
        self.transparent_chk.setEnabled(False)
        self.transparent_chk.setToolTip(UNSUPPORTED["transparent_background"])
        f.addRow(self.transparent_chk)
        fl.addWidget(g)
        note = QLabel("Origin 2020 에서 실측 확인한 옵션만 적용됩니다. 미지원: " + "; ".join(UNSUPPORTED.values()) +
                      "\n기본 preset 은 'Elsevier-inspired' 출발점이며 특정 저널의 공식 규격을 보장하지 않습니다.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#666; font-size:11px;")
        fl.addWidget(note)
        fl.addStretch(1)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(form)
        sc.setMinimumWidth(420)

        right = QWidget()
        rl = QVBoxLayout(right)
        g = QGroupBox("생성할 그래프")
        gl = QVBoxLayout(g)
        self.kind_checks: dict[str, QCheckBox] = {}
        row = QHBoxLayout()
        for k in ["voltage", "dqdv", "capacity", "ce", "retention", "rate"]:
            c = QCheckBox(GRAPH_KINDS[k])
            c.toggled.connect(self._on_origin_opts_changed)
            self.kind_checks[k] = c
            row.addWidget(c)
        gl.addLayout(row)
        self.overlay_chk = QCheckBox("체크한 셀을 한 그래프에 겹치기 (multi-cell overlay, 평균 ± SD 그래프 포함)")
        self.overlay_chk.toggled.connect(self._on_origin_opts_changed)
        gl.addWidget(self.overlay_chk)
        self.origin_plan = QLabel("")
        self.origin_plan.setWordWrap(True)
        self.origin_plan.setStyleSheet("color:#444;")
        gl.addWidget(self.origin_plan)
        rl.addWidget(g)

        g = QGroupBox("Origin 프로젝트 (.opju)")
        gl = QVBoxLayout(g)
        row = QHBoxLayout()
        self.btn_origin = QPushButton("Origin 프로젝트 생성")
        self.btn_origin.setStyleSheet("font-weight:bold; padding:8px;")
        self.btn_origin.clicked.connect(self.generate_origin)
        row.addWidget(self.btn_origin)
        self.btn_origin_cancel = QPushButton("취소")
        self.btn_origin_cancel.clicked.connect(self.cancel_origin)
        row.addWidget(self.btn_origin_cancel)
        self.btn_smoke = QPushButton("Origin 연결 점검 (smoke test)")
        self.btn_smoke.clicked.connect(self.run_smoke)
        row.addWidget(self.btn_smoke)
        gl.addLayout(row)
        f = QFormLayout()
        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(30, 3600)
        self.timeout_spin.setValue(300)
        self.timeout_spin.setSuffix(" s")
        f.addRow("제한 시간", self.timeout_spin)
        gl.addLayout(f)
        self.origin_progress = QProgressBar()
        self.origin_progress.setVisible(False)
        gl.addWidget(self.origin_progress)
        self.origin_status = QLabel("")
        self.origin_status.setWordWrap(True)
        self.origin_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        gl.addWidget(self.origin_status)
        row = QHBoxLayout()
        self.btn_open_opju = QPushButton(".opju 열기 (Origin)")
        self.btn_open_opju.clicked.connect(self.open_opju)
        row.addWidget(self.btn_open_opju)
        self.btn_open_dir = QPushButton("출력 폴더 열기")
        self.btn_open_dir.clicked.connect(self.open_output_dir)
        row.addWidget(self.btn_open_dir)
        row.addStretch(1)
        gl.addLayout(row)
        rl.addWidget(g)
        g = QGroupBox("Origin 내보내기 이미지 미리보기")
        gl = QVBoxLayout(g)
        self.img_combo = QComboBox()
        self.img_combo.currentIndexChanged.connect(self._show_origin_image)
        gl.addWidget(self.img_combo)
        self.img_label = QLabel("")
        self.img_label.setAlignment(Qt.AlignCenter)
        self.img_label.setMinimumHeight(260)
        self.img_label.setStyleSheet("background:#f4f5f7; color:#667;")
        gl.addWidget(self.img_label, 1)
        rl.addWidget(g, 1)

        sp = QSplitter(Qt.Horizontal)
        sp.addWidget(sc)
        sp.addWidget(right)
        sp.setStretchFactor(1, 1)
        sp.setSizes([450, 780])
        return sp

    # ================================================================ 로그 / 경고
    def log(self, msg: str, level: str = "info"):
        stamp = time.strftime("%H:%M:%S")
        prefix = {"info": "", "warning": "[경고] ", "error": "[오류] "}.get(level, "")
        self.log_view.appendPlainText(f"{stamp}  {prefix}{msg}")
        if level == "error":
            self.bottom_tabs.setCurrentWidget(self.log_view)

    def _refresh_warnings(self):
        rows: list[Warn] = []
        for c in self.project.cells:
            if c.missing:
                rows.append(Warn("error", "missing", f"원본을 찾을 수 없습니다: {c.source_path} — '원본 재연결'로 다시 지정하세요.", c.cell_id))
            if c.error:
                rows.append(Warn("error", "load", c.error.splitlines()[0], c.cell_id))
            if c.source_changed:
                rows.append(Warn("warning", "fingerprint", "원본 파일이 프로젝트 저장 시점과 다릅니다 (fingerprint 불일치).", c.cell_id))
            if c.parsed:
                rows += c.parsed.warnings
            if c.analysis:
                rows += c.analysis.warnings
        order = {"error": 0, "warning": 1, "info": 2}
        rows.sort(key=lambda w: order.get(w.level, 3))
        self.warn_table.setRowCount(len(rows))
        for i, w in enumerate(rows):
            for j, text in enumerate((LEVEL_KO.get(w.level, w.level), w.cell_id, w.message)):
                it = QTableWidgetItem(text)
                it.setForeground(QColor(LEVEL_COLOR.get(w.level, "#000")))
                self.warn_table.setItem(i, j, it)
        self.warn_table.resizeRowsToContents()
        self.warn_stack.show_content(bool(rows))
        n_w = sum(1 for w in rows if w.level != "info")
        self.bottom_tabs.setTabText(0, f"경고 ({n_w})" if n_w else "경고")

    # ================================================================ 프로젝트
    def _confirm_discard(self) -> bool:
        if not self._dirty or not self.project.cells:
            return True
        r = QMessageBox.question(self, "저장하지 않은 변경", "현재 프로젝트의 변경 내용을 저장할까요?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Cancel:
            return False
        if r == QMessageBox.Save:
            return self.save_project()
        return True

    def new_project(self):
        if not self._confirm_discard():
            return
        self.project = Project()
        self.current = None
        self._dirty = False
        self._refresh_all()
        self.log("새 프로젝트")

    def open_project(self, path: Optional[str] = None):
        if not path:
            if not self._confirm_discard():
                return
            path, _ = QFileDialog.getOpenFileName(self, "프로젝트 열기", "", "Cell Studio 프로젝트 (*.csproj.json *.json)")
            if not path:
                return
        try:
            self.project = Project.load(path)
        except ValueError as e:
            QMessageBox.critical(self, "열기 실패", str(e))
            self.log(f"프로젝트 열기 실패: {e}", "error")
            return
        self.current = None
        self._dirty = False
        self._refresh_all()
        self.log(f"프로젝트 열기: {path} (셀 {len(self.project.cells)}개)")
        todo = [c for c in self.project.cells if not c.missing]
        for c in self.project.cells:
            if c.missing:
                self.log(f"{c.cell_id}: 원본 없음 — {c.source_path}", "warning")
        if todo:
            self._start_load(todo)
        self._refresh_warnings()

    def save_project(self) -> bool:
        if not self.project.path:
            return self.save_project_as()
        self._pull_forms()
        try:
            self.project.save()
        except OSError as e:
            QMessageBox.critical(self, "저장 실패", str(e))
            return False
        self._dirty = False
        self._update_title()
        self.log(f"프로젝트 저장: {self.project.path}")
        return True

    def save_project_as(self, path: Optional[str] = None) -> bool:
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "프로젝트 저장", "project.csproj.json", "Cell Studio 프로젝트 (*.csproj.json)")
            if not path:
                return False
        if not path.endswith(".json"):
            path += ".csproj.json"
        self.project.path = Path(path)
        return self.save_project()

    def _mark_dirty(self):
        self._dirty = True
        self._update_title()
        self._update_origin_state()

    def _update_title(self):
        self.setWindowTitle(f"{self.project.name}{' *' if self._dirty else ''} — Cell Studio")

    # ================================================================ 가져오기
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            if len(paths) == 1 and paths[0].lower().endswith(".json"):
                if self._confirm_discard():
                    self.open_project(paths[0])
            else:
                self.import_paths(paths)

    def import_folder(self):
        d = QFileDialog.getExistingDirectory(self, "셀 폴더 (또는 여러 셀 폴더가 들어 있는 상위 폴더) 선택")
        if d:
            self.import_paths([d])

    def import_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "raw-data 파일 선택", "", "데이터 파일 (*.csv *.xlsx *.xls *.txt);;모든 파일 (*)")
        if files:
            self.import_paths(files)

    def import_paths(self, paths: list[str]):
        new_cells, seen = [], {str(Path(c.source_path)) for c in self.project.cells}
        for p in paths:
            p = Path(p)
            if not p.exists():
                self.log(f"경로 없음: {p}", "error")
                continue
            # 파일을 고르면 먼저 그 파일 자체(셀 단위 파일 형식), 아니면 그 폴더를 셀로 본다.
            folders = parsers.find_cell_folders(p)
            if not folders and p.is_file():
                folders = parsers.find_cell_folders(p.parent)
            if not folders:
                self.log(f"지원되는 형식을 찾지 못했습니다: {p}  (등록된 파서: {', '.join(x.name for x in parsers.parsers())})", "error")
                continue
            for f in folders:
                if str(f) in seen:
                    self.log(f"이미 가져온 셀입니다: {f}", "warning")
                    continue
                seen.add(str(f))
                cid = self.project.unique_cell_id(parsers.cell_name(f))
                cell = CellState(cell_id=cid, source_path=str(f), meta=CellMeta(cell_id=cid))
                self.project.cells.append(cell)
                new_cells.append(cell)
        if not new_cells:
            if paths:
                QMessageBox.warning(self, "가져오기", "가져올 수 있는 새 셀이 없습니다. 자세한 내용은 작업 로그를 확인하세요.")
            return
        self.log(f"셀 {len(new_cells)}개 가져오기 시작")
        self._rebuild_cell_list()
        self._mark_dirty()
        self._start_load(new_cells)

    def _start_load(self, cells: list[CellState], reparse: bool = True):
        if self._load_worker and self._load_worker.isRunning():
            self.log("이전 작업이 끝난 뒤 다시 시도하세요.", "warning")
            return
        self._load_worker = LoadAnalyzeWorker(cells, reparse, self)
        self._load_worker.cell_done.connect(self._on_cell_done)
        self._load_worker.progress.connect(self._on_load_progress)
        self._load_worker.finished_all.connect(self._on_load_finished)
        self.load_progress.setVisible(True)
        self.btn_analyze.setEnabled(False)
        self._load_worker.start()

    def _on_load_progress(self, done: int, total: int, cid: str):
        self.load_progress.setRange(0, max(total, 1))
        self.load_progress.setValue(done)
        self.load_progress.setFormat(f"{done}/{total}  {cid}")

    def _on_cell_done(self, cid: str, parsed, analysis, error: str):
        cell = self.project.cell(cid)
        if cell is None:
            return
        cell.error = error
        if error:
            cell.analysis = None
            self.log(f"{cid}: 실패 — {error.splitlines()[0]}", "error")
        else:
            first = cell.parsed is None
            cell.parsed = parsed
            cell.analysis = analysis
            cell.parser_name, cell.parser_version = parsed.parser_name, parsed.parser_version
            fp = getattr(parsed, "_fingerprint", None)
            if fp is None:
                fp = parsers.fingerprint([Path(f) for f in parsed.source_files])
                parsed._fingerprint = fp
            if cell.fingerprint and cell.fingerprint != fp:
                cell.source_changed = True
            elif not cell.fingerprint:
                cell.fingerprint = fp
            if first:
                self.log(f"{cid}: {len(parsed.records):,}행, cycle {len(analysis.available_cycles)}개 "
                         f"({_ranges(analysis.available_cycles)}), 파서 {parsed.parser_name} v{parsed.parser_version}")
            if not cell.settings.selected_cycles and analysis.available_cycles:
                # UI 기본값: cycle 8개 이하이면 전체, 아니면 균등 간격 8개
                cell.settings.selected_cycles = default_cycle_selection(analysis.available_cycles)
                self.log(f"{cid}: cycle 기본 선택(UI 기본값) → {_ranges(cell.settings.selected_cycles)}")
                cell._needs_reanalyze = True
        self._update_cell_item(cell)
        if self.current is cell or self.current is None:
            if self.current is None:
                self._select_cell(cell)
            else:
                self._show_cell(cell, keep_tab=True)

    def _on_load_finished(self, ok: int, fail: int):
        self.load_progress.setVisible(False)
        self.btn_analyze.setEnabled(True)
        self._refresh_warnings()
        again = [c for c in self.project.cells if getattr(c, "_needs_reanalyze", False)]
        for c in again:
            c._needs_reanalyze = False
        if again:
            self._start_load(again, reparse=False)
            return
        if ok + fail > 1 or fail:
            self.log(f"작업 완료: 성공 {ok}개, 실패 {fail}개" + (" — 실패한 셀은 목록에 ⚠ 로 표시됩니다." if fail else ""),
                     "warning" if fail else "info")
        self._refresh_graphs()
        self._update_origin_state()

    def relink_current(self):
        c = self.current
        if not c:
            return
        d = QFileDialog.getExistingDirectory(self, f"'{c.cell_id}' 의 원본 폴더 선택", str(Path(c.source_path).parent))
        if not d:
            return
        if not parsers.detect(Path(d)):
            QMessageBox.warning(self, "재연결", "선택한 폴더에서 지원되는 데이터 형식을 찾지 못했습니다.")
            return
        old = Path(c.source_path)
        if old.suffix and (Path(d) / old.name).is_file():
            d = str(Path(d) / old.name)   # 셀 단위 파일 형식(예: 원아테크 _DC.txt)은 같은 파일명을 다시 가리킨다
        folder = Path(d) if Path(d).is_dir() else Path(d).parent
        try:
            files = [folder / n for n in c.fingerprint] if c.fingerprint else []
            if files and all(f.exists() for f in files) and parsers.fingerprint(files) != c.fingerprint:
                r = QMessageBox.question(self, "재연결", "선택한 폴더의 파일이 저장된 fingerprint 와 다릅니다.\n그래도 연결할까요?")
                if r != QMessageBox.Yes:
                    return
                c.fingerprint = {}
        except OSError:
            pass
        c.source_path, c.parsed, c.analysis, c.error, c.source_changed = d, None, None, "", False
        self.log(f"{c.cell_id}: 원본 재연결 → {d}")
        self._mark_dirty()
        self._start_load([c])

    def remove_current(self):
        c = self.current
        if not c:
            return
        if QMessageBox.question(self, "셀 제거", f"'{c.cell_id}' 을(를) 프로젝트에서 제거할까요?\n(원본 파일은 건드리지 않습니다.)") != QMessageBox.Yes:
            return
        self.project.cells.remove(c)
        self.current = None
        self._mark_dirty()
        self._refresh_all()

    # ================================================================ 셀 목록
    def _rebuild_cell_list(self):
        self.cell_list.blockSignals(True)
        self.cell_list.clear()
        for c in self.project.cells:
            it = QListWidgetItem()
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setData(Qt.UserRole, c.cell_id)
            self.cell_list.addItem(it)
            self._style_item(it, c)
        self.cell_list.blockSignals(False)
        self.cell_empty.show_content(bool(self.project.cells))
        if self.current and self.current in self.project.cells:
            self.cell_list.blockSignals(True)
            self.cell_list.setCurrentRow(self.project.cells.index(self.current))
            self.cell_list.blockSignals(False)

    def _style_item(self, it: QListWidgetItem, c: CellState):
        self.cell_list.blockSignals(True)
        if c.missing:
            text, color, tip = f"⚠ {c.cell_id}  (원본 없음)", "#c0392b", c.source_path
        elif c.error:
            text, color, tip = f"⚠ {c.cell_id}  (읽기 실패)", "#c0392b", c.error
        elif c.analysis is None:
            text, color, tip = f"… {c.cell_id}", "#777", c.source_path
        else:
            n = len(c.analysis.available_cycles)
            text, color, tip = f"{c.cell_id}  ·  {n} cycles", "#1b2631", c.source_path
        it.setText(text)
        it.setForeground(QColor(color))
        it.setToolTip(tip)
        it.setCheckState(Qt.Checked if c.checked else Qt.Unchecked)
        self.cell_list.blockSignals(False)

    def _update_cell_item(self, c: CellState):
        if c in self.project.cells:
            it = self.cell_list.item(self.project.cells.index(c))
            if it:
                self._style_item(it, c)

    def _on_cell_checked(self, it: QListWidgetItem):
        c = self.project.cell(it.data(Qt.UserRole))
        if c:
            c.checked = it.checkState() == Qt.Checked
            self._mark_dirty()
            self._refresh_graphs()

    def _on_cell_selected(self, row: int):
        if 0 <= row < len(self.project.cells):
            self._pull_forms()
            self.current = self.project.cells[row]
            self.cycle_msg.setText("")
            self._show_cell(self.current)

    def _select_cell(self, c: CellState):
        self.current = c
        self.cell_list.blockSignals(True)
        self.cell_list.setCurrentRow(self.project.cells.index(c))
        self.cell_list.blockSignals(False)
        self._show_cell(c)

    # ================================================================ 화면 갱신
    def _refresh_all(self):
        self._rebuild_cell_list()
        self._load_preset_form()
        if self.project.cells and self.current is None:
            self._select_cell(self.project.cells[0])
        else:
            self._show_cell(self.current)
        self._refresh_warnings()
        self._update_title()
        self._update_origin_state()

    def _show_cell(self, c: Optional[CellState], keep_tab: bool = False):
        has = c is not None
        self.btn_relink.setEnabled(has)
        self.btn_remove.setEnabled(has)
        self.meta_stack.show_content(has)
        if not has:
            self.data_stack.show_content(False)
            self.analysis_stack.show_content(False)
            return
        self._load_meta_form(c)
        if c.parsed is None:
            msg = (f"원본을 찾을 수 없습니다.\n{c.source_path}\n\n왼쪽의 '원본 재연결…' 로 폴더를 다시 지정하세요." if c.missing
                   else f"읽기 실패\n\n{c.error}" if c.error else "불러오는 중…")
            self.data_stack.show_content(False, msg)
            self.analysis_stack.show_content(False, msg)
            return
        p = c.parsed
        self.raw_model.set_frame(p.raw_preview if p.raw_preview is not None else pd.DataFrame())
        self.map_model.set_frame(pd.DataFrame(p.column_mapping))
        self.map_view.resizeColumnsToContents()
        lines = [f"Cell ID        : {c.cell_id}", f"원본 경로      : {c.source_path}",
                 f"파서           : {p.parser_name} v{p.parser_version}",
                 f"제조사         : {p.vendor}", f"  근거         : {p.vendor_evidence}", "", "[파일 / fingerprint]"]
        for name, fp in (c.fingerprint or {}).items():
            lines.append(f"  {name}: {fp['size']:,} bytes, sha256 {fp['sha256'][:16]}…")
        lines += ["", "[파일 헤더 메타데이터 — 원문 그대로]"] + [f"  {k} = {v!r}" for k, v in p.metadata.items()]
        lines += ["", "[표준 컬럼의 출처]"] + [f"  {k}: {v}" for k, v in p.provenance.items()]
        lines += ["", f"연속 기록 {len(p.records):,}행" + (f", 요약 {len(p.summary)}행" if p.summary is not None else ", 요약 파일 없음")]
        self.file_info.setPlainText("\n".join(lines))
        self.data_stack.show_content(True)
        self._load_settings_form(c)
        self.analysis_stack.show_content(True)
        self._show_analysis(c)

    def _show_analysis(self, c: CellState):
        a = c.analysis
        if a is None:
            return
        seg = a.segments[[k for k, _ in SEG_COLUMNS if k in a.segments]].rename(columns=dict(SEG_COLUMNS))
        self.seg_model.set_frame(seg)
        cu, eu = a.norm.cap_unit, a.norm.energy_unit
        cyc = a.cycles[[k for k, _ in CYCLE_COLUMNS if k in a.cycles]].copy()
        ren = {}
        for k, label in CYCLE_COLUMNS:
            if k.startswith("Q_"):
                label += f" ({cu})"
            elif k.startswith("E_"):
                label += f" ({eu})"
            ren[k] = label
        cyc = cyc.rename(columns=ren)
        self.cyc_model.set_frame(cyc, {"*": lambda r: "#fdecea" if r.get("이상 표시") else ("#eeeeee" if r.get("제외") else None)})
        self.cyc_view.resizeColumnsToContents()
        rate = a.rate[[k for k, _ in RATE_COLUMNS if k in a.rate]].rename(columns=dict(RATE_COLUMNS)) if len(a.rate) else pd.DataFrame()
        self.rate_model.set_frame(rate)
        self.rate_view.resizeColumnsToContents()
        self.summary_view.setPlainText(self._summary_text(c))
        self.norm_note.setText(f"적용: {NORMALIZATIONS.get(a.norm.mode, a.norm.mode)}" + (f" — {a.norm.note}" if a.norm.note else ""))
        self.analysis_state.setText(f"<span style='color:#1e8449'>분석 완료 — 선택 cycle {len(a.settings.selected_cycles)}개, "
                                    f"곡선 {len(a.voltage)}개</span>")
        self._refresh_graphs()

    def _summary_text(self, c: CellState) -> str:
        a, i = c.analysis, c.analysis.info
        cu = a.norm.cap_unit
        L = [f"[{c.cell_id}]", f"정규화: {NORMALIZATIONS.get(a.norm.mode)}  {a.norm.note}",
             f"사용 가능한 cycle: {_ranges(a.available_cycles)} (총 {len(a.available_cycles)}개)",
             f"전류: {'측정값' if i.get('current_source') == 'measured' else 'ΔQ/Δt 계산값 (측정 전류 컬럼 없음)'}",
             f"1C 기준: {i.get('one_c_source')}" + (f" = {i['one_c_mA']:.4g} mA" if i.get("one_c_mA") else " → C-rate 는 표시하지 않음"), ""]
        ref = i.get("reference_cycle")
        L.append(f"기준 cycle: {ref}" + (" (자동 선택: 충·방전이 모두 있는 첫 cycle — UI 기본값)" if i.get("reference_auto") else " (사용자 지정)"))
        if i.get("reference_capacity") is not None and np.isfinite(i.get("reference_capacity", np.nan)):
            L.append(f"  기준 방전 용량: {i['reference_capacity']:.5g} {cu}")
        if "fce_pct" in i:
            L.append(f"First-cycle efficiency: {i['fce_pct']:.3f} % (cycle {i['fce_cycle']}), 비가역 용량 {i['fce_irreversible']:.4g} {cu}"
                     + (f"\n  ※ {i['fce_note']}" if i.get("fce_note") else ""))
        else:
            L.append("First-cycle efficiency: 계산 불가 (충·방전이 모두 있는 cycle 없음)")
        if "cycle_80" in i:
            L.append("80 % retention 최초 도달: " + (f"cycle {i['cycle_80']}" + (f"  ※ {i['cycle_80_note']}" if i.get("cycle_80_note") else "")
                                                 if i["cycle_80"] is not None else "미도달"))
        if "fade_slope" in i:
            L.append(f"Capacity fade: {-i['fade_slope']:.4g} {cu}/cycle"
                     + (f" ({i['fade_pct_per_cycle']:.4g} %/cycle, 기준 cycle 대비)" if "fade_pct_per_cycle" in i else "")
                     + f", R² = {i['fade_r2']:.3f}, n = {i['fade_n']}")
            L.append(f"  방법: {i['fade_method']}, 범위 cycle {i['fade_range'][0]}–{i['fade_range'][1]}")
        if i.get("fade_note"):
            L.append(f"  ※ {i['fade_note']}")
        cv = a.cycles["cv_detected"].dropna() if len(a.cycles) else []
        L.append("CV 구간: " + ("판정 불가 (충전 구간 없음)" if not len(cv) else
                              f"충전 {int(sum(bool(v) for v in cv))}/{len(cv)} cycle 에서 감지 (전압 상한 유지 + 전류 감소 기준, 전류는 {'측정' if i.get('current_source') == 'measured' else '계산'}값)"))
        L += ["", "[계산 정의]",
              "· 용량: 각 충전/방전 segment 의 (마지막 − 기준점) 용량. 기준점은 첫 기록점이며, 구간 직전의 0 리셋이 기록으로 확인된 경우에만 0. 요약 파일 값은 표에 병기하며 임의로 보정하지 않음.",
              "· CE: 설정의 'CE 정의'에 따름 (같은 cycle 안의 충전·방전).",
              "· 에너지: ∫V dQ (사다리꼴 적분, 계산값; 용량 기준점이 첫 기록점보다 앞이면 그 구간은 첫 기록 전압 사용). 평균 전압 = 에너지 / 용량 (용량 가중).",
              "· Median 전압: 해당 branch 용량의 50 % 지점의 전압 (Q–V 선형 보간).",
              "· Hysteresis: 평균 충전 전압 − 평균 방전 전압.",
              "· dQ/dV: branch 별로 기록 순서를 유지, ΔV ≥ bin 인 점만 채택해 ΔQ/ΔV 계산 후 Savitzky-Golay 평활(등간격 가정 — 채택점 간격이 일정하지 않으면 근사). 전압 정렬 없음.",
              "· 추정 DCIR: 직전 휴지(≥60 s) 종료 전압과 시작 후 ≥10 s 첫 기록점의 전압차 / 전류. 전류가 계산값이면 '추정'으로만 볼 것.",
              "· 이상 표시 기준: branch 누락, CE < 90 % 또는 > 101 %, 같은 전류 묶음 중앙값 대비 방전 용량 편차 > 5 %.",
              "· Rate 요약: 충·방전 전류(유효숫자 2자리)가 같은 연속 cycle 묶음. C-rate 는 사용자 1C 입력이 있을 때만."]
        if i.get("current_note"):
            L += ["", "※ " + i["current_note"]]
        return "\n".join(L)

    def _checked_analyses(self) -> list:
        return [c.analysis for c in self.project.cells if c.checked and c.analysis is not None]

    def _refresh_graphs(self, *_):
        c = self.current
        if c is None or c.analysis is None:
            for p in self.panels.values():
                p.clear()
            return
        overlay = self.compare_chk.isChecked()
        analyses = self._checked_analyses() if overlay else [c.analysis]
        if overlay and c.analysis not in analyses:
            analyses.append(c.analysis)
        specs = build_graphs(analyses, self.project.preset, PLOT_KINDS, overlay=overlay and len(analyses) > 1)
        by_kind = {s.kind: s for s in specs}
        for k, panel in self.panels.items():
            s = by_kind.get(k)
            if s is None:
                why = ("여러 셀을 체크하고 'overlay' 를 켜면 평균 ± SD 가 표시됩니다." if k == "mean_capacity"
                       else "선택한 cycle 이 없거나 이 그래프를 만들 데이터가 없습니다.")
                panel.clear(why)
            else:
                panel.draw_spec(s, self.project.preset)

    # ================================================================ 폼 ↔ 모델
    def _load_meta_form(self, c: CellState):
        self._loading_form = True
        m = c.meta
        for key, wd in self.meta_widgets.items():
            v = getattr(m, key)
            if isinstance(wd, OptFloat):
                wd.set_value(v)
            elif isinstance(wd, QComboBox):
                wd.setCurrentIndex(max(0, wd.findData(v)))
            else:
                wd.setText("" if v is None else str(v))
        self._loading_form = False

    def _pull_meta(self, c: CellState) -> bool:
        changed = False
        for key, wd in self.meta_widgets.items():
            if isinstance(wd, OptFloat):
                v = wd.value()
                if key == "formation_cycles" and v is not None:
                    v = int(v)
            elif isinstance(wd, QComboBox):
                v = wd.currentData()
            else:
                v = wd.text().strip()
            if key == "cell_id":
                continue
            if getattr(c.meta, key) != v:
                setattr(c.meta, key, v)
                changed = True
        return changed

    def _on_meta_changed(self, *_):
        c = self.current
        if self._loading_form or c is None:
            return
        new_id = self.meta_widgets["cell_id"].text().strip()
        if new_id and new_id != c.cell_id:
            if self.project.cell(new_id):
                QMessageBox.warning(self, "Cell ID", f"'{new_id}' 은(는) 이미 사용 중입니다.")
                self.meta_widgets["cell_id"].setText(c.cell_id)
            else:
                c.cell_id = c.meta.cell_id = new_id
                self._update_cell_item(c)
                self.cell_list.item(self.project.cells.index(c)).setData(Qt.UserRole, new_id)
                self._mark_dirty()
                self._analyze_timer.start()
        role_before = c.meta.electrode_role
        if self._pull_meta(c):
            if c.meta.electrode_role != role_before:
                d = role_defaults(c.meta.electrode_role)
                if d.get("ce_definition") and d["ce_definition"] != c.settings.ce_definition:
                    c.settings.ce_definition = d["ce_definition"]
                    self.log(f"{c.cell_id}: 전극 종류 '{c.meta.electrode_role}' → CE 정의 권장값 '{d['ce_definition']}' 적용 (분석 탭에서 변경 가능)")
                    self._load_settings_form(c)
            self._mark_dirty()
            self._analyze_timer.start()

    def _load_settings_form(self, c: CellState):
        self._loading_form = True
        s = c.settings
        avail = c.analysis.available_cycles if c.analysis else []
        self.cycle_list.clear()
        if c.analysis is not None and len(c.analysis.cycles):
            t = c.analysis.cycles
            for _, r in t.iterrows():
                parts = [n for n, k in (("충전", "n_chg_segments"), ("방전", "n_dchg_segments")) if r[k] > 0]
                it = QListWidgetItem(f"{int(r['cycle'])}   ({'+'.join(parts) if parts else '충·방전 없음'}"
                                     + (", 제외" if r["excluded"] else "") + ")")
                it.setData(Qt.UserRole, int(r["cycle"]))
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Checked if int(r["cycle"]) in s.selected_cycles else Qt.Unchecked)
                if len(parts) < 2:
                    it.setForeground(QColor("#b9770e"))
                self.cycle_list.addItem(it)
        self.cycle_text.setText(_ranges(s.selected_cycles))
        self.exclude_text.setText(_ranges(s.excluded_cycles))
        self.ref_combo.clear()
        self.ref_combo.addItem("자동 (충·방전이 모두 있는 첫 cycle)", None)
        for cyc in avail:
            self.ref_combo.addItem(str(cyc), cyc)
        self.ref_combo.setCurrentIndex(max(0, self.ref_combo.findData(s.reference_cycle)))
        self.norm_combo.setCurrentIndex(max(0, self.norm_combo.findData(s.normalization)))
        self.capsrc_combo.setCurrentIndex(max(0, self.capsrc_combo.findData(s.capacity_source)))
        self.ce_combo.setCurrentIndex(max(0, self.ce_combo.findData(s.ce_definition)))
        self.bin_spin.setValue(s.dqdv_bin_V)
        self.sg_win.setValue(s.dqdv_window)
        self.sg_order.setValue(s.dqdv_order)
        self.fit_a.set_value(s.fade_fit_start)
        self.fit_b.set_value(s.fade_fit_end)
        self._loading_form = False

    def _pull_settings(self, c: CellState) -> bool:
        s = c.settings
        before = s.to_dict()
        avail = c.analysis.available_cycles if c.analysis else None
        s.selected_cycles = [self.cycle_list.item(i).data(Qt.UserRole) for i in range(self.cycle_list.count())
                             if self.cycle_list.item(i).checkState() == Qt.Checked]
        ex, msgs = parse_cycle_text(self.exclude_text.text(), avail)
        s.excluded_cycles = ex
        if msgs:
            self.cycle_msg.setText("제외 cycle: " + "; ".join(msgs))
        s.reference_cycle = self.ref_combo.currentData()
        s.normalization = self.norm_combo.currentData()
        s.capacity_source = self.capsrc_combo.currentData()
        s.ce_definition = self.ce_combo.currentData()
        s.dqdv_bin_V = float(self.bin_spin.value())
        s.dqdv_window = int(self.sg_win.value()) | 1
        s.dqdv_order = int(self.sg_order.value())
        a, b = self.fit_a.value(), self.fit_b.value()
        s.fade_fit_start = int(a) if a is not None else None
        s.fade_fit_end = int(b) if b is not None else None
        return s.to_dict() != before

    def _pull_forms(self):
        c = self.current
        if c is None or self._loading_form:
            return
        self._pull_meta(c)
        if c.analysis is not None:
            self._pull_settings(c)
        self._pull_preset()

    def _on_settings_changed(self, *_):
        c = self.current
        if self._loading_form or c is None or c.analysis is None:
            return
        if self._pull_settings(c):
            self.analysis_state.setText("<span style='color:#b9770e'>설정이 바뀌었습니다 — 다시 분석하는 중…</span>")
            self._mark_dirty()
            self._analyze_timer.start()

    def _on_cycle_list_changed(self, *_):
        if self._loading_form:
            return
        sel = [self.cycle_list.item(i).data(Qt.UserRole) for i in range(self.cycle_list.count())
               if self.cycle_list.item(i).checkState() == Qt.Checked]
        self.cycle_text.setText(_ranges(sel))
        self._on_settings_changed()

    def _on_cycle_text_applied(self):
        c = self.current
        if c is None or c.analysis is None:
            return
        sel, msgs = parse_cycle_text(self.cycle_text.text(), c.analysis.available_cycles)
        self._apply_selection(sel)
        self.cycle_msg.setText("; ".join(msgs))

    def _set_selection(self, mode: str):
        c = self.current
        if c is None or c.analysis is None:
            return
        av = c.analysis.available_cycles
        self._apply_selection(av if mode == "all" else [] if mode == "none" else default_cycle_selection(av))

    def _apply_selection(self, sel: list[int]):
        self._loading_form = True
        s = set(sel)
        for i in range(self.cycle_list.count()):
            it = self.cycle_list.item(i)
            it.setCheckState(Qt.Checked if it.data(Qt.UserRole) in s else Qt.Unchecked)
        self._loading_form = False
        self._on_cycle_list_changed()

    def _apply_settings_to_all(self):
        c = self.current
        if c is None or c.analysis is None:
            return
        self._pull_settings(c)
        targets = [o for o in self.project.cells if o.checked and o is not c and o.analysis is not None]
        for o in targets:
            d = c.settings.to_dict()
            av = set(o.analysis.available_cycles)
            lost = [n for n in d["selected_cycles"] if n not in av]
            d["selected_cycles"] = [n for n in d["selected_cycles"] if n in av]
            d["excluded_cycles"] = [n for n in d["excluded_cycles"] if n in av]
            if d["reference_cycle"] not in av:
                d["reference_cycle"] = None
            o.settings = type(c.settings).from_dict(d)
            if lost:
                self.log(f"{o.cell_id}: 선택 cycle 중 이 셀에 없는 번호 {_ranges(lost)} 는 빠졌습니다.", "warning")
        if targets:
            self.log(f"설정을 {len(targets)}개 셀에 적용")
            self._mark_dirty()
            self._start_load(targets, reparse=False)

    def _reanalyze_current(self):
        c = self.current
        if c is None or c.parsed is None:
            return
        if self._load_worker and self._load_worker.isRunning():
            self._analyze_timer.start()
            return
        self._pull_forms()
        self._start_load([c], reparse=False)

    # ---------------------------------------------------------------- preset
    def _load_preset_form(self):
        self._loading_form = True
        p = self.project.preset
        self.preset_name.setText(f"<b>Preset:</b> {p.get('name', '')}")
        for key, (kind, wd) in self.preset_widgets.items():
            v = p.get(key)
            if kind == "float":
                wd.setValue(float(v))
            elif kind == "int":
                wd.setValue(int(v))
            elif kind == "bool":
                wd.setChecked(bool(v))
            elif kind == "choice":
                i = wd.findText(str(v))
                wd.setCurrentIndex(max(0, i))
            elif kind == "opt":
                wd.set_value(v)
            else:
                wd.setText(v or "")
        for fmt, chk in self.export_checks.items():
            chk.setChecked(fmt in p.get("export_formats", []))
        self.dpi_spin.setValue(int(p.get("dpi", 300)))
        for k, chk in self.kind_checks.items():
            chk.setChecked(k in self.project.graph_kinds)
        self.overlay_chk.setChecked(self.project.overlay)
        self._loading_form = False

    def _pull_preset(self) -> bool:
        p = self.project.preset
        before = dict(p)
        for key, (kind, wd) in self.preset_widgets.items():
            if kind in ("float",):
                p[key] = float(wd.value())
            elif kind == "int":
                p[key] = int(wd.value())
            elif kind == "bool":
                p[key] = wd.isChecked()
            elif kind == "choice":
                p[key] = wd.currentText()
            elif kind == "opt":
                p[key] = wd.value()
            else:
                p[key] = wd.text().strip()
        p["export_formats"] = [f for f, chk in self.export_checks.items() if chk.isChecked()]
        p["dpi"] = int(self.dpi_spin.value())
        return p != before

    def _on_preset_changed(self, *_):
        if self._loading_form:
            return
        if self._pull_preset():
            if not self.project.preset.get("name", "").endswith("(수정됨)"):
                self.project.preset["name"] = self.project.preset.get("name", "preset") + " (수정됨)"
                self.preset_name.setText(f"<b>Preset:</b> {self.project.preset['name']}")
            self._mark_dirty()
            self._refresh_graphs()

    def _on_origin_opts_changed(self, *_):
        if self._loading_form:
            return
        self.project.graph_kinds = [k for k, c in self.kind_checks.items() if c.isChecked()]
        self.project.overlay = self.overlay_chk.isChecked()
        self._mark_dirty()

    def _browse_template(self):
        f, _ = QFileDialog.getOpenFileName(self, "Origin 그래프 템플릿", "", "Origin template (*.otp *.otpu)")
        if f:
            self.preset_widgets["template"][1].setText(f)
            self._on_preset_changed()

    def import_preset(self):
        f, _ = QFileDialog.getOpenFileName(self, "preset 불러오기", "", "JSON (*.json)")
        if not f:
            return
        try:
            self.project.preset = load_preset(f)
        except (ValueError, OSError) as e:
            QMessageBox.critical(self, "preset", f"불러오기 실패: {e}")
            return
        self._load_preset_form()
        self._mark_dirty()
        self._refresh_graphs()
        self.log(f"preset 불러오기: {f}")

    def export_preset(self):
        self._pull_preset()
        f, _ = QFileDialog.getSaveFileName(self, "preset 내보내기", "preset.json", "JSON (*.json)")
        if f:
            save_preset(self.project.preset, f)
            self.log(f"preset 내보내기: {f}")

    def reset_preset(self):
        self.project.preset = default_preset()
        self._load_preset_form()
        self._mark_dirty()
        self._refresh_graphs()

    # ================================================================ Origin
    def _planned_graphs(self):
        analyses = self._checked_analyses()
        kinds = list(self.project.graph_kinds) + (["mean_capacity"] if self.project.overlay else [])
        return build_graphs(analyses, self.project.preset, kinds, overlay=self.project.overlay)

    def _update_origin_state(self):
        running = bool(self._origin_worker and self._origin_worker.isRunning())
        analyses = self._checked_analyses()
        try:
            graphs = self._planned_graphs() if analyses else []
        except Exception as e:  # 계획 계산 실패는 버튼만 막는다
            graphs = []
            self.origin_plan.setText(f"그래프 구성 오류: {e}")
        if not analyses:
            self.origin_plan.setText("체크된 셀 중 분석이 끝난 셀이 없습니다. 먼저 셀을 가져와 분석하세요.")
        elif not graphs:
            self.origin_plan.setText("생성할 그래프가 없습니다. 그래프 종류와 cycle 선택을 확인하세요.")
        else:
            self.origin_plan.setText(f"셀 {len(analyses)}개 → 그래프 {len(graphs)}개 / 워크북 {len(graphs)}개: "
                                     + ", ".join(f"{g.id}({len(g.curves)} curves)" for g in graphs[:8]) + (" …" if len(graphs) > 8 else ""))
        self.btn_origin.setEnabled(bool(graphs) and not running)
        self.btn_smoke.setEnabled(not running)
        self.btn_origin_cancel.setEnabled(running)
        st = self.project.origin_status()
        r = self.project.origin_result
        self.btn_open_opju.setEnabled(st in ("fresh", "stale"))
        self.btn_open_dir.setEnabled(self.project.origin_dir().exists())
        if running:
            return
        if st == "none":
            self.origin_status.setText("아직 생성된 Origin 프로젝트가 없습니다.")
        elif st == "missing":
            self.origin_status.setText(f"<span style='color:#c0392b'>이전에 생성한 파일을 찾을 수 없습니다: {r.get('project')}</span>")
        else:
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r.get("generated_at", 0)))
            badge = ("<span style='color:#1e8449'><b>최신</b></span>" if st == "fresh"
                     else "<span style='color:#b9770e'><b>오래됨</b> — 생성 이후 설정이 바뀌었습니다. 다시 생성하세요.</span>")
            v = r.get("verify", {})
            self.origin_status.setText(f"{badge}<br>{r.get('project')}<br>생성: {when} · 그래프 {len(v.get('pages', {}))}개 · "
                                       f"재열기 검증 {'통과' if v.get('match') else '미확인'} · Origin {r.get('origin_version', '')}")
        self._fill_image_combo()

    def _fill_image_combo(self):
        imgs = self.project.origin_result.get("images", {}) if self.project.origin_status() in ("fresh", "stale") else {}
        self.img_combo.blockSignals(True)
        self.img_combo.clear()
        for gid, path in imgs.items():
            if Path(path).exists():
                self.img_combo.addItem(gid, path)
        self.img_combo.blockSignals(False)
        self._show_origin_image()

    def _show_origin_image(self, *_):
        path = self.img_combo.currentData()
        if not path:
            self.img_label.setPixmap(QPixmap())
            self.img_label.setText("표시할 Origin 내보내기 이미지가 없습니다.\n(PNG 내보내기를 켜고 생성하면 여기에 표시됩니다. "
                                   "'③ 분석' 탭의 그래프는 Python 미리보기입니다.)")
            return
        pm = QPixmap(path)
        if pm.isNull():
            self.img_label.setText("이미지를 읽을 수 없습니다.")
            return
        stale = self.project.origin_status() == "stale"
        self.img_label.setPixmap(pm.scaled(self.img_label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.img_label.setToolTip(path + ("  (오래된 결과)" if stale else ""))

    def generate_origin(self):
        self._pull_forms()
        graphs = self._planned_graphs()
        if not graphs:
            return
        out_dir = self.project.origin_dir()
        name = safe_filename(self.project.name if self.project.path else "cellstudio") + ".opju"
        job = {"out_dir": str(out_dir), "project_name": name, "preset": self.project.preset,
               "graphs": [g.to_dict() for g in graphs], "per_graph_projects": False}
        self._origin_job_hash = self.project.state_hash()
        self._origin_is_smoke = False
        self.log(f"Origin 생성 시작: 그래프 {len(graphs)}개 → {out_dir / name}")
        for g in graphs:
            for n in dict.fromkeys(g.notes):
                self.log(f"  {g.id}: {n}")
        self._run_origin(job)

    def run_smoke(self):
        self._origin_is_smoke = True
        self.log("Origin smoke test 시작 (독립 instance → 워크북 → X/Y → line graph → .opju 저장 → PNG → 재열기)")
        self._run_origin(smoke_job(self.project.output_root() / "_smoke"), 120)

    def _run_origin(self, job: dict, timeout: Optional[float] = None):
        self._origin_worker = OriginWorker(job, timeout or float(self.timeout_spin.value()), self)
        self._origin_worker.event.connect(self._on_origin_event)
        self._origin_worker.finished_job.connect(self._on_origin_finished)
        self.origin_progress.setRange(0, 0)
        self.origin_progress.setVisible(True)
        self.origin_status.setText("Origin 작업 중… (별도 프로세스, 취소 가능)")
        self._origin_worker.start()
        self._update_origin_state()

    def _on_origin_event(self, ev: dict):
        e = ev.get("event")
        t = f"[Origin {ev.get('t', 0):6.1f}s] "
        if e == "origin_started":
            self.log(t + f"새 Origin instance 시작 (PID {ev.get('pid')})")
        elif e == "version":
            self.log(t + f"Origin 버전 {ev.get('version')}")
        elif e == "progress":
            self.origin_progress.setRange(0, max(1, ev.get("total", 1)))
            self.origin_progress.setValue(ev.get("done", 0))
        elif e == "graph_start":
            self.log(t + f"그래프 {ev.get('graph')} 생성 (curve {ev.get('curves')}개)")
        elif e == "graph_done":
            self.log(t + f"  완료: page {ev.get('page')}, workbook {ev.get('book')}, plot {ev.get('plots')}개")
        elif e == "exported":
            self.log(t + f"  이미지 내보내기: {ev.get('file')}")
        elif e == "saved":
            self.log(t + f"저장: {ev.get('file')} ({ev.get('size', 0):,} bytes)")
        elif e == "verify":
            self.log(t + f"재열기 검증: {'일치' if ev.get('match') else '불일치'} {ev.get('pages')}")
        elif e == "labtalk_failed":
            self.log(t + f"LabTalk 실패(계속 진행): {ev.get('script')}", "warning")
        elif e == "warning":
            self.log(t + str(ev.get("msg")), "warning")
        elif e == "error":
            self.log(t + str(ev.get("msg")), "error")
        elif e == "raw":
            self.log(t + str(ev.get("msg")))

    def _on_origin_finished(self, r: dict):
        self.origin_progress.setVisible(False)
        tag = "smoke test" if self._origin_is_smoke else "Origin 생성"
        if r.get("ok"):
            self.log(f"{tag} 성공 — exit code {r.get('exit_code')}, {r.get('elapsed_s')} s, 로그 {r.get('log_file')}")
            if self._origin_is_smoke:
                QMessageBox.information(self, "smoke test", f"통과했습니다.\n{r.get('project')}\n재열기 검증: {r.get('verify', {}).get('pages')}")
            else:
                images = {}
                for g in r.get("graphs", []):
                    if g.get("images", {}).get("png"):
                        images[g["id"]] = g["images"]["png"]
                self.project.origin_result = {"project": r.get("project"), "hash": self._origin_job_hash, "generated_at": time.time(),
                                              "verify": r.get("verify", {}), "images": images, "origin_version": r.get("origin_version"),
                                              "all_images": {g["id"]: g.get("images", {}) for g in r.get("graphs", [])},
                                              "failed_labtalk": r.get("failed_labtalk", [])}
                self._dirty = True
                self._update_title()
        else:
            why = r.get("error") or "알 수 없는 오류"
            self.log(f"{tag} 실패 — {why} (exit code {r.get('exit_code')}, timeout={r.get('timed_out')}, 취소={r.get('cancelled')}, "
                     f"로그 {r.get('log_file')})", "error")
            if not r.get("cancelled"):
                QMessageBox.critical(self, tag, f"실패했습니다.\n\n{why}\n\n이전에 생성한 결과물은 그대로 남아 있습니다.\n자세한 내용은 작업 로그를 확인하세요.")
        self._origin_worker = None
        self._update_origin_state()

    def cancel_origin(self):
        if self._origin_worker and self._origin_worker.isRunning():
            self.log("Origin 작업 취소 요청", "warning")
            self._origin_worker.cancel()

    def open_opju(self):
        p = self.project.origin_result.get("project")
        if p and Path(p).exists():
            os.startfile(p)

    def open_output_dir(self):
        d = self.project.origin_dir()
        if d.exists():
            os.startfile(str(d))

    # ================================================================ 종료
    def closeEvent(self, e):
        if self._origin_worker and self._origin_worker.isRunning():
            if QMessageBox.question(self, "종료", "Origin 작업이 진행 중입니다. 취소하고 종료할까요?") != QMessageBox.Yes:
                e.ignore()
                return
            self._origin_worker.cancel()
            self._origin_worker.wait(15000)
        if not self._confirm_discard():
            e.ignore()
            return
        if self._load_worker and self._load_worker.isRunning():
            self._load_worker.cancel()
            self._load_worker.wait(5000)
        e.accept()


def run_app(argv: list[str]) -> int:
    app = QApplication.instance() or QApplication(argv)
    app.setApplicationName("Cell Studio")
    app.setStyle("Fusion")
    f = app.font()
    f.setFamily("Malgun Gothic")
    f.setPointSize(9)
    app.setFont(f)
    w = MainWindow()
    w.show()
    args = [a for a in argv[1:] if not a.startswith("-")]
    if args:
        p = args[0]
        QTimer.singleShot(200, lambda: w.open_project(p) if p.lower().endswith(".json") else w.import_paths(args))
    return app.exec()
