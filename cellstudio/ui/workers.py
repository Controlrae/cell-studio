"""백그라운드 작업 (GUI 응답성 유지). 모든 UI 갱신은 signal 로 메인 스레드에서 처리한다."""
from __future__ import annotations

import threading
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal

from .. import parsers
from ..calculations import analyze
from ..origin.runner import run_job


class LoadAnalyzeWorker(QThread):
    """여러 셀을 순서대로 파싱/분석. 한 셀이 실패해도 나머지는 계속한다."""
    cell_done = Signal(str, object, object, str)      # cell_id, ParseResult|None, Analysis|None, error
    progress = Signal(int, int, str)
    finished_all = Signal(int, int)                   # ok, failed

    def __init__(self, cells: list, reparse: bool = True, parent: QObject | None = None):
        super().__init__(parent)
        # 스레드 안에서 쓸 값만 복사해 둔다
        self._jobs = [(c.cell_id, c.source_path, c.parsed if not reparse else None, c.meta, c.settings, c.parser_name) for c in cells]
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        ok = fail = 0
        for i, (cid, path, parsed, meta, settings, parser_name) in enumerate(self._jobs):
            if self._cancel:
                break
            self.progress.emit(i, len(self._jobs), cid)
            try:
                if parsed is None:
                    parsed = parsers.load(Path(path), cell_id=cid)
                analysis = analyze(parsed, meta, settings)
                self.cell_done.emit(cid, parsed, analysis, "")
                ok += 1
            except Exception as e:
                detail = traceback.format_exc(limit=3)
                self.cell_done.emit(cid, None, None, f"{e}\n{detail}" if not isinstance(e, parsers.ParseError) else str(e))
                fail += 1
        self.progress.emit(len(self._jobs), len(self._jobs), "")
        self.finished_all.emit(ok, fail)


class OriginWorker(QThread):
    event = Signal(dict)
    finished_job = Signal(dict)

    def __init__(self, job: dict, timeout_s: float = 300.0, parent: QObject | None = None):
        super().__init__(parent)
        self.job = job
        self.timeout_s = timeout_s
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def run(self):
        try:
            result = run_job(self.job, self.timeout_s, on_event=self.event.emit, cancel=self._cancel)
        except Exception as e:
            result = {"ok": False, "error": f"실행 실패: {e}", "exit_code": None}
        self.finished_job.emit(result)
