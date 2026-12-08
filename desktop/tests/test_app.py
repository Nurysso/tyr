import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QEventLoop, QTimer, Qt

from tyr_desktop.app import Window
from tyr_desktop.core import Store


def test_desktop_analysis_and_search(tmp_path):
    app = QApplication.instance() or QApplication([])
    source, target = tmp_path / "inbox", tmp_path / "sql"
    source.mkdir()
    target.mkdir()
    (source / "new.txt").write_text("SQL соединения таблиц и запросы", encoding="utf-8")
    (target / "example.txt").write_text("SQL запросы соединения таблиц", encoding="utf-8")
    window = Window(Store(tmp_path / "state.db"))
    window.source.setText(str(source))
    window.folders.addItem(str(target))
    window.start_analysis()
    loop = QEventLoop()
    window.thread.finished.connect(loop.quit)
    QTimer.singleShot(20000, loop.quit)
    loop.exec()
    assert not window.busy
    assert window.table.rowCount() == 1
    assert window.table.cellWidget(0, 2).currentData() == str(target)
    assert window.table.item(0, 0).checkState() == Qt.CheckState.Unchecked
    assert (source / "new.txt").exists()
    window.query.setText("SQL")
    window.search()
    loop = QEventLoop()
    window.thread.finished.connect(loop.quit)
    QTimer.singleShot(20000, loop.quit)
    loop.exec()
    assert window.search_results.count() == 2
    window.source.setText(str(tmp_path))
    assert window.table.rowCount() == 0 and window.index is None
    window.close()
