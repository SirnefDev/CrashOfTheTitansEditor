"""Crash of the Titans Level Editor - desktop application entry point.

Run:  pythonw editor/CotTEditor.pyw      (or python editor/CotTEditor.pyw to see console output)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# The .exe runs without a console: keep a crash log (native crashes via faulthandler, Python errors via excepthook).
_LOG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Data", "editor_crash.log")
try:
    import datetime
    import faulthandler
    import traceback
    os.makedirs(os.path.dirname(_LOG), exist_ok=True)
    _log_file = open(_LOG, "a", encoding="utf-8")
    _log_file.write(f"\n=== editor started {datetime.datetime.now():%Y-%m-%d %H:%M:%S}\n")
    _log_file.flush()
    faulthandler.enable(_log_file)

    def _hook(t, v, tb):
        _log_file.write("".join(traceback.format_exception(t, v, tb)))
        _log_file.flush()
        sys.__excepthook__(t, v, tb)
    sys.excepthook = _hook
    if sys.stderr is None:          # pythonw: send stray output to the log instead of nowhere
        sys.stderr = sys.stdout = _log_file
except OSError:
    pass

from cotteditor.app import main  # noqa: E402

if __name__ == "__main__":
    main()
