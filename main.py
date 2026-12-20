"""Entry point for both the portable app and its cancellable calculation process."""
import multiprocessing
import os
import sys
from pathlib import Path


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--compute":
        from nesting.worker import run_job
        return run_job(sys.argv[2])
    testing = len(sys.argv) == 3 and sys.argv[1] == "--smoke-test"
    if testing:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QLibraryInfo, QTranslator, QLocale
    from PySide6.QtWidgets import QApplication
    from nesting.style import setup
    app = QApplication([sys.argv[0]])
    app.setOrganizationName("合形")
    app.setApplicationName("合形排样")
    QLocale.setDefault(QLocale(QLocale.Language.Chinese, QLocale.Country.China))
    tr = QTranslator(app)
    if tr.load("qtbase_zh_CN", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(tr)
    setup(app)
    from nesting.window import Window
    window = Window()
    if testing:
        from nesting.smoke import smoke
        return smoke(app, window, Path(sys.argv[2]))
    if len(sys.argv) == 2 and sys.argv[1].lower().endswith(".nest"):
        window.open_file(Path(sys.argv[1]))
    else:
        from nesting.style import BASE
        if (BASE/"examples"/"实图衍生-300件.nest").is_file():
            window.example("实图衍生-300件")
    window.show()
    if app.primaryScreen().availableGeometry().height() < 840:
        window.showMaximized()
    return app.exec()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
