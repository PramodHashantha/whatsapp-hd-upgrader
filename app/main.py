"""HD Upgrader - desktop window."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import webview  # noqa: E402

from app.api import Api  # noqa: E402


def ui_path():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    for p in (os.path.join(base, "app", "ui", "index.html"), os.path.join(base, "ui", "index.html")):
        if os.path.isfile(p):
            return p
    raise FileNotFoundError("ui/index.html not found")


def main():
    api = Api()
    window = webview.create_window("HD Upgrader", ui_path(), js_api=api, width=1120, height=780,
                                   min_size=(900, 620), background_color="#EDF1F3")
    api._window = window

    def on_closing():
        if api.is_busy():
            if not window.create_confirmation_dialog(
                    "Still working",
                    "HD Upgrader is still working. Stop after the current file and close?"):
                return False
            api.cancel()
        return True

    window.events.closing += on_closing
    webview.start(debug="--debug" in sys.argv)


if __name__ == "__main__":
    main()
