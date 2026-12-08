"""User flows: review, filtered selection and partial transfers."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt, QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QDialog
from tyr_desktop.app import Window
from tyr_desktop.core import Store, scan, undo


@pytest.fixture
def window(tmp_path):
    app = QApplication.instance() or QApplication([])
    source, target = tmp_path / "inbox", tmp_path / "target"
    source.mkdir(); target.mkdir()
    for name in ("known.txt", "uncertain.txt", "later.txt"):
        (source / name).write_text("SQL tables joins " + name)
    store = Store(tmp_path / "state.db")
    docs, errors = scan(store, source, recursive=False)
    assert not errors
    docs.sort(key=lambda d: d.path)
    store.set("source", str(source)); store.set("folders", [str(target)])
    w = Window(store)
    results = [dict(folder=str(target), score=.9, review=d.path.endswith("uncertain.txt"), examples=[]) for d in docs]
    w.analysis_ready((docs, results, [], object(), [str(target)]))
    yield w
    w.close()


def test_uncertain_needs_explicit_destination(window):
    row = next(i for i, d in enumerate(window.documents) if d.path.endswith("uncertain.txt"))
    combo = window.table.cellWidget(row, 2)
    assert not combo.currentData()
    window.table.item(row, 0).setCheckState(Qt.CheckState.Checked)
    assert not window.apply.isEnabled()
    combo.setCurrentIndex(1)
    combo.activated.emit(1)
    assert window.apply.isEnabled()


def test_filter_selects_visible_destinations_and_reports_hidden_selection(window):
    window.review_filter.setCurrentIndex(1)
    window.select_visible_rows()
    assert not window.apply.isEnabled()
    window.review_filter.setCurrentIndex(2)
    window.select_visible_rows()
    assert window.apply.text() == "Переместить (2)"
    window.filter_text.setText("known")
    assert "скрыто фильтром: 1" in window.selection_label.text()
    window.clear_selection()
    assert not window.apply.isEnabled()


def test_cancel_confirmation_does_not_move(window, monkeypatch):
    window.select_visible_rows()
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.DialogCode.Rejected)
    window.apply_moves()
    assert all(__import__('pathlib').Path(d.path).exists() for d in window.documents)
    assert not window.store.history()


def test_partial_move_keeps_pending_and_rebinds_rows(window, monkeypatch):
    from pathlib import Path
    moved = window.documents[0].path
    window.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    window.apply_moves()
    loop = QEventLoop()
    window.thread.finished.connect(loop.quit)
    QTimer.singleShot(10000, loop.quit)
    loop.exec()
    assert not window.busy
    assert not Path(moved).exists()
    assert len(window.documents) == window.table.rowCount() == 2
    assert all(Path(d.path).exists() for d in window.documents)
    assert len(window.store.history()) == 1
    combo = window.table.cellWidget(1, 2)
    combo.setCurrentIndex(1); combo.activated.emit(1)
    assert window.table.item(1, 0).checkState() == Qt.CheckState.Checked
    undo(window.store, window.store.history()[0][0])
    assert Path(moved).exists()
    window.undo_ready(None)
    assert window.table.rowCount() == 0
    assert not window.search_button.isEnabled()
    assert window.analyze.text() == "Анализировать файлы"
