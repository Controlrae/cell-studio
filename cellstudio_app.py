"""단독 실행형(PyInstaller) 진입점. 같은 exe 가 GUI 와 Origin worker 역할을 겸한다."""
import sys

if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--origin-worker":
        # 내부 Origin worker (GUI 가 자신을 worker 모드로 재실행하는 경로)
        from cellstudio.origin.worker import main
        sys.exit(main([sys.argv[0], sys.argv[2]]))
    from cellstudio.ui.main_window import run_app
    sys.exit(run_app(sys.argv))
