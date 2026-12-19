"""What Hub2VR needs from Book2VR. Not used when Book2VR runs on its own."""
from Book2VR.core import APP_NAME, paths
from Book2VR.ui.main_window import MainWindow

NAME = APP_NAME
ICON = paths.asset("app_icon.png")


def create_widget() -> MainWindow:
    """Build the page. Its startup work (tool checks, queue resume) starts by itself."""
    paths.ensure_dirs()
    return MainWindow(standalone=False)


def is_busy(widget: MainWindow) -> bool:
    return widget.is_busy()


def show_settings(widget: MainWindow) -> None:
    widget.show_settings()


def shutdown(widget: MainWindow, confirm: bool = True) -> bool:
    return widget.shutdown(confirm)
