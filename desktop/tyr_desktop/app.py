"""Linux Qt desktop. All indexing runs off the GUI thread."""
from __future__ import annotations

import sys
import uuid
import html
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QColor, QShortcut, QKeySequence
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QLineEdit, QFileDialog, QListWidget, QTableWidget, QTableWidgetItem,
    QComboBox, QTextEdit, QTabWidget, QMessageBox, QHeaderView, QCheckBox, QSplitter,
    QFrame, QStackedWidget, QProgressBar, QDialog, QDialogButtonBox, QListWidgetItem, QStyle)

from .core import Store, Recommender, scan, move, undo, training_examples


class Worker(QObject):
    finished = Signal(object)
    failed = Signal(str)
    progress = Signal(str)

    def __init__(self, function):
        super().__init__()
        self.function = function

    def run(self):
        try:
            self.finished.emit(self.function(self.progress.emit))
        except Exception as exc:
            self.failed.emit(str(exc))


class Window(QMainWindow):
    def __init__(self, store=None):
        super().__init__()
        self.store = store or Store()
        self.store.recover()
        self.documents, self.results = [], []
        self.index = None
        self.busy = False
        self.completed_analysis = False
        self.setWindowTitle("Tyr — Личный порядок")
        self.resize(1240, 840)
        self.setMinimumSize(980, 680)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(26, 22, 26, 16)
        layout.setSpacing(16)
        header = QHBoxLayout()
        branding = QVBoxLayout()
        title = QLabel("Личный порядок")
        title.setObjectName("title")
        branding.addWidget(title)
        subtitle = QLabel("Меньше поиска. Больше порядка в ваших документах.")
        subtitle.setObjectName("muted")
        branding.addWidget(subtitle)
        header.addLayout(branding)
        header.addStretch()
        badge = QLabel("Обработка на вашем компьютере")
        badge.setObjectName("badge")
        header.addWidget(badge)
        layout.addLayout(header)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        organize = QWidget()
        body = QVBoxLayout(organize)
        body.setContentsMargins(18, 18, 18, 14)
        body.setSpacing(12)
        self.tabs.addTab(organize, "Разобрать файлы")

        context = QHBoxLayout()
        self.context_label = QLabel()
        self.context_label.setObjectName("sectionTitle")
        context.addWidget(self.context_label, 1)
        self.settings_button = QPushButton("Настроить папки")
        self.settings_button.setCheckable(True)
        self.settings_button.setChecked(True)
        self.settings_button.toggled.connect(self.toggle_settings)
        context.addWidget(self.settings_button)
        body.addLayout(context)

        self.settings_panel = QFrame()
        self.settings_panel.setObjectName("settingsPanel")
        settings = QVBoxLayout(self.settings_panel)
        settings.setContentsMargins(16, 14, 16, 14)
        settings.setSpacing(14)
        columns = QHBoxLayout()
        source_column = QVBoxLayout()
        source_column.setSpacing(10)
        source_column.addWidget(self.label("1. Откуда взять новые документы", "sectionTitle"))
        source_column.addWidget(self.label("Например, папка «Загрузки». Вложенные папки не затрагиваются.", "muted", wrap=True))
        self.source = QLineEdit(self.store.get("source", ""))
        self.source.setPlaceholderText("Выберите папку с файлами")
        self.source.setAccessibleName("Папка с новыми документами")
        source_column.addWidget(self.source)
        choose = QPushButton("Выбрать папку…")
        choose.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon))
        choose.clicked.connect(self.choose_source)
        source_column.addWidget(choose, 0, Qt.AlignmentFlag.AlignLeft)
        source_column.addStretch()
        columns.addLayout(source_column, 1)
        folder_column = QVBoxLayout()
        folder_column.setSpacing(10)
        folder_column.addWidget(self.label("2. Куда раскладывать", "sectionTitle"))
        folder_column.addWidget(self.label("Добавьте тематические папки. Файлы в них помогут с выбором.", "muted", wrap=True))
        destination_row = QHBoxLayout()
        self.folders = QListWidget()
        self.folders.setAccessibleName("Папки назначения")
        self.folders.setFixedHeight(90)
        for path in self.store.get("folders", []):
            self.add_folder_item(path)
        destination_row.addWidget(self.folders, 1)
        folder_actions = QVBoxLayout()
        add = QPushButton("Добавить…")
        add.clicked.connect(self.add_folder)
        self.remove = QPushButton("Убрать")
        self.remove.clicked.connect(self.remove_folder)
        self.remove.setEnabled(False)
        self.folders.currentRowChanged.connect(lambda row: self.remove.setEnabled(row >= 0))
        folder_actions.addWidget(add)
        folder_actions.addWidget(self.remove)
        folder_actions.addStretch()
        destination_row.addLayout(folder_actions)
        folder_column.addLayout(destination_row)
        columns.addLayout(folder_column, 1)
        columns.setSpacing(24)
        settings.addLayout(columns)
        self.semantic = QCheckBox("Искать по смыслу, даже если слова отличаются")
        self.semantic.setToolTip("Локальная модель E5. При первом включении скачиваются веса; тексты остаются на компьютере. Анализ может идти дольше.")
        settings.addWidget(self.semantic)
        body.addWidget(self.settings_panel)

        action_row = QHBoxLayout()
        self.summary = self.label("PDF, DOCX, TXT и Markdown · до 30 МБ на файл", "muted")
        self.summary.setWordWrap(True)
        action_row.addWidget(self.summary, 1)
        self.analyze = QPushButton("Анализировать файлы")
        self.analyze.setObjectName("primary")
        self.analyze.clicked.connect(self.start_analysis)
        self.analyze.setToolTip("Прочитать документы и предложить папки. Файлы пока остаются на месте.")
        action_row.addWidget(self.analyze)
        body.addLayout(action_row)

        self.results_stack = QStackedWidget()
        self.empty = QWidget()
        empty_layout = QVBoxLayout(self.empty)
        empty_layout.setContentsMargins(30, 20, 30, 20)
        empty_layout.addStretch()
        self.empty_title = self.label("Начните с двух папок", "emptyTitle")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_text = self.label("Выберите источник и хотя бы одну папку назначения.\nМы предложим, куда положить файлы, а решение останется за вами.", "muted", wrap=True)
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.empty_title)
        empty_layout.addWidget(self.empty_text)
        empty_layout.addSpacing(14)
        empty_layout.addWidget(self.label("1. Выберите папки     2. Проверьте предложения     3. Подтвердите перенос", "muted"), 0, Qt.AlignmentFlag.AlignHCenter)
        empty_layout.addStretch()
        self.results_stack.addWidget(self.empty)
        results_page = QWidget()
        results_layout = QVBoxLayout(results_page)
        results_layout.setContentsMargins(0, 0, 0, 0)
        toolbar = QHBoxLayout()
        self.filter_text = QLineEdit()
        self.filter_text.setPlaceholderText("Найти файл в списке…")
        self.filter_text.setClearButtonEnabled(True)
        self.filter_text.setAccessibleName("Поиск по названиям файлов")
        self.filter_text.textChanged.connect(self.filter_rows)
        self.review_filter = QComboBox()
        self.review_filter.addItems(["Все файлы", "Нужен мой выбор", "Есть предложение"])
        self.review_filter.setAccessibleName("Фильтр по состоянию предложения")
        self.review_filter.currentIndexChanged.connect(self.filter_rows)
        self.select_visible = QPushButton("Выбрать видимые")
        self.select_visible.clicked.connect(self.select_visible_rows)
        clear = QPushButton("Снять выбор")
        clear.clicked.connect(self.clear_selection)
        toolbar.addWidget(self.filter_text, 1)
        toolbar.addWidget(self.review_filter)
        toolbar.addWidget(self.select_visible)
        toolbar.addWidget(clear)
        results_layout.addLayout(toolbar)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["", "Документ", "Куда переместить", "Сходство", "Состояние"])
        self.table.setColumnHidden(3, True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 38)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(50)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self.show_evidence)
        self.table.itemChanged.connect(self.update_selection)
        self.table.setAccessibleName("Предложения папок для новых документов")
        split.addWidget(self.table)
        detail = QFrame()
        detail.setObjectName("detailPanel")
        detail.setMinimumWidth(270)
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(16, 14, 16, 14)
        self.detail_title = self.label("О документе", "sectionTitle")
        self.detail_title.setWordWrap(True)
        detail_layout.addWidget(self.detail_title)
        self.evidence = QTextEdit()
        self.evidence.setReadOnly(True)
        self.evidence.setAccessibleName("Основания рекомендации и текст документа")
        self.evidence.setPlaceholderText("Выберите файл слева, чтобы увидеть похожие документы и начало текста.")
        detail_layout.addWidget(self.evidence, 1)
        self.open_file = QPushButton("Открыть документ")
        self.open_file.setEnabled(False)
        self.open_file.clicked.connect(self.open_selected)
        detail_layout.addWidget(self.open_file)
        split.addWidget(detail)
        split.setSizes([740, 310])
        split.setCollapsible(0, False)
        split.setCollapsible(1, False)
        results_layout.addWidget(split, 1)
        self.results_stack.addWidget(results_page)
        body.addWidget(self.results_stack, 1)

        self.errors = QLabel("")
        self.errors.setObjectName("warning")
        self.errors.setWordWrap(True)
        self.errors.hide()
        body.addWidget(self.errors)
        footer = QHBoxLayout()
        selection_column = QVBoxLayout()
        self.selection_label = self.label("Файлы остаются на месте до подтверждения", "sectionTitle")
        selection_column.addWidget(self.selection_label)
        selection_column.addWidget(self.label("Любое выполненное перемещение можно найти в истории и отменить.", "muted", wrap=True))
        footer.addLayout(selection_column, 1)
        self.apply = QPushButton("Переместить выбранные")
        self.apply.setObjectName("primary")
        self.apply.setEnabled(False)
        self.apply.clicked.connect(self.apply_moves)
        footer.addWidget(self.apply)
        body.addLayout(footer)

        search_page = QWidget()
        search_layout = QVBoxLayout(search_page)
        search_layout.setContentsMargins(22, 22, 22, 22)
        search_layout.addWidget(self.label("Найдите документ, а не его имя", "emptyTitle"))
        self.search_hint = self.label("Сначала проанализируйте выбранные папки на вкладке «Разобрать файлы».", "muted", wrap=True)
        search_layout.addWidget(self.search_hint)
        search_row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Например: билет на поезд или соединение таблиц SQL")
        self.query.setAccessibleName("Запрос для поиска документов")
        self.query.setClearButtonEnabled(True)
        self.query.returnPressed.connect(self.search)
        self.search_button = QPushButton("Найти")
        self.search_button.setObjectName("primary")
        self.search_button.clicked.connect(self.search)
        self.search_button.setEnabled(False)
        search_row.addWidget(self.query)
        search_row.addWidget(self.search_button)
        search_layout.addLayout(search_row)
        self.search_results = QListWidget()
        self.search_results.setSpacing(5)
        self.search_results.setWordWrap(True)
        self.search_results.itemActivated.connect(lambda item: self.open_path(item.data(Qt.ItemDataRole.UserRole)))
        search_layout.addWidget(self.search_results)
        self.tabs.addTab(search_page, "Найти документ")

        history_page = QWidget()
        history_layout = QVBoxLayout(history_page)
        history_layout.setContentsMargins(22, 22, 22, 22)
        history_layout.addWidget(self.label("Всё можно проверить", "emptyTitle"))
        self.history_hint = self.label("Здесь появятся выполненные перемещения. Можно вернуть файл в исходную папку.", "muted", wrap=True)
        history_layout.addWidget(self.history_hint)
        self.history = QTableWidget(0, 4)
        self.history.setHorizontalHeaderLabels(["Когда", "Документ", "Папка назначения", "Состояние"])
        self.history.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.history.verticalHeader().hide()
        self.history.verticalHeader().setDefaultSectionSize(48)
        self.history.setShowGrid(False)
        self.history.setAlternatingRowColors(True)
        self.history.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.history.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.history.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        history_layout.addWidget(self.history)
        self.undo_button = QPushButton("Вернуть выбранный файл")
        self.undo_button.setEnabled(False)
        self.undo_button.clicked.connect(self.undo_selected)
        self.history.itemSelectionChanged.connect(self.history_selection)
        history_layout.addWidget(self.undo_button, 0, Qt.AlignmentFlag.AlignRight)
        self.tabs.addTab(history_page, "История")

        status_row = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedWidth(100)
        self.progress.setFixedHeight(6)
        self.progress.setTextVisible(False)
        self.progress.hide()
        status_row.addWidget(self.progress)
        self.status = self.label("Ничего не перемещается без вашего подтверждения.", "muted", wrap=True)
        status_row.addWidget(self.status, 1)
        layout.addLayout(status_row)
        self.source.textChanged.connect(self.invalidate)
        self.semantic.toggled.connect(self.invalidate)
        self.shortcut_search = QShortcut(QKeySequence("Ctrl+F"), self)
        self.shortcut_search.activated.connect(self.focus_search)
        self.shortcut_refresh = QShortcut(QKeySequence("F5"), self)
        self.shortcut_refresh.activated.connect(lambda: self.start_analysis() if self.analyze.isEnabled() and not self.busy else None)
        self.toggle_settings(True)
        self.update_setup()
        self.refresh_history()

    @staticmethod
    def label(text, name, wrap=False):
        label = QLabel(text)
        label.setObjectName(name)
        label.setWordWrap(wrap)
        return label

    def add_folder_item(self, path):
        item = QListWidgetItem(Path(path).name)
        item.setData(Qt.ItemDataRole.UserRole, path)
        item.setToolTip(path)
        self.folders.addItem(item)

    def toggle_settings(self, visible):
        if hasattr(self, "settings_panel"):
            self.settings_panel.setVisible(visible)
        self.settings_button.setText("Свернуть настройки" if visible else "Настроить папки")

    def update_setup(self):
        source = self.source.text().strip()
        ready = bool(source and Path(source).expanduser().is_dir() and self.folder_paths())
        self.analyze.setEnabled(ready)
        self.context_label.setText(f"{Path(source).name}  ·  папок назначения: {self.folders.count()}" if source else "Выберите, с чего начать")
        self.context_label.setToolTip(source)
        if ready:
            self.empty_title.setText("Всё готово к разбору")
            self.empty_text.setText("Нажмите «Анализировать файлы». Сначала мы покажем предложения.\nНичего не переместится автоматически.")
        else:
            self.empty_title.setText("Начните с двух папок")
            self.empty_text.setText("Выберите папку новых файлов и хотя бы одну папку назначения.\nУже разложенные документы послужат примерами.")

    def focus_search(self):
        if self.busy:
            return
        self.tabs.setCurrentIndex(1)
        self.query.setFocus()

    def open_selected(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.documents):
            self.open_path(self.documents[row].path)

    def filter_rows(self, *_):
        query = self.filter_text.text().casefold()
        mode = self.review_filter.currentIndex()
        for row, (doc, result) in enumerate(zip(self.documents, self.results)):
            visible = query in Path(doc.path).name.casefold()
            visible &= mode == 0 or (mode == 1 and result["review"]) or (mode == 2 and not result["review"])
            self.table.setRowHidden(row, not visible)
        self.update_selection()

    def select_visible_rows(self):
        for row in range(self.table.rowCount()):
            if not self.table.isRowHidden(row) and self.table.cellWidget(row, 2).currentData():
                self.table.item(row, 0).setCheckState(Qt.CheckState.Checked)
        self.update_selection()

    def clear_selection(self):
        for row in range(self.table.rowCount()):
            self.table.item(row, 0).setCheckState(Qt.CheckState.Unchecked)
        self.update_selection()

    def update_selection(self, *_):
        selected = 0
        hidden = 0
        missing = 0
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            combo = self.table.cellWidget(row, 2)
            if item and item.checkState() == Qt.CheckState.Checked:
                selected += 1
                hidden += self.table.isRowHidden(row)
                missing += not combo or not combo.currentData()
        suffix = f" · скрыто фильтром: {hidden}" if hidden else ""
        self.selection_label.setText((f"Выбрано файлов: {selected}" + suffix) if selected else "Выберите файлы, которые хотите разложить")
        if missing:
            self.selection_label.setText(f"Для {missing} выбранных файлов нужно указать папку")
        self.apply.setText(f"Переместить ({selected})" if selected else "Переместить выбранные")
        self.apply.setEnabled(selected > 0 and not missing and not self.busy)

    def folder_changed(self, row):
        combo = self.table.cellWidget(row, 2)
        self.table.item(row, 0).setCheckState(Qt.CheckState.Checked if combo.currentData() else Qt.CheckState.Unchecked)
        self.update_selection()

    def history_selection(self):
        row = self.history.currentRow()
        self.undo_button.setEnabled(0 <= row < len(self.history_rows) and self.history_rows[row][5] == "done" and not self.busy)

    def invalidate(self, *_):
        self.completed_analysis = False
        self.documents, self.results, self.index = [], [], None
        self.table.setRowCount(0)
        self.search_results.clear()
        self.evidence.clear()
        self.errors.clear()
        self.errors.hide()
        self.results_stack.setCurrentIndex(0)
        self.update_setup()
        self.update_selection()
        self.open_file.setEnabled(False)
        self.search_button.setEnabled(False)
        self.summary.setText("PDF, DOCX, TXT и Markdown · до 30 МБ на файл")
        self.analyze.setText("Анализировать файлы")
        self.search_hint.setText("Сначала выполните анализ на вкладке «Разобрать файлы».")
        self.status.setText("Настройки изменились. Нажмите «Анализировать файлы».")

    def folder_paths(self):
        return [self.folders.item(i).data(Qt.ItemDataRole.UserRole) or self.folders.item(i).text() for i in range(self.folders.count())]

    def choose_source(self):
        path = QFileDialog.getExistingDirectory(self, "Папка с новыми документами", self.source.text())
        if path:
            self.source.setText(path)

    def add_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Выберите одну тематическую папку")
        if path and path not in self.folder_paths():
            self.add_folder_item(path)
            self.invalidate()

    def remove_folder(self):
        row = self.folders.currentRow()
        if row >= 0:
            self.folders.takeItem(row)
            self.invalidate()

    def task(self, function, callback):
        if self.busy:
            return
        self.busy = True
        self.tabs.setEnabled(False)
        self.progress.show()
        self.thread = QThread(self)
        self.worker = Worker(function)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.status.setText)
        self.worker.finished.connect(callback)
        self.worker.failed.connect(self.failure)
        self.worker.finished.connect(self.thread.quit)
        self.worker.failed.connect(self.thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.worker.failed.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.finished)
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.start()

    def finished(self):
        self.busy = False
        self.tabs.setEnabled(True)
        self.progress.hide()
        self.update_selection()
        self.history_selection()

    def failure(self, message):
        self.status.setText("Не удалось завершить: " + message)
        QMessageBox.warning(self, "Проверка", message)

    def start_analysis(self):
        source = Path(self.source.text()).expanduser()
        folders = self.folder_paths()
        if not self.source.text().strip() or not source.is_dir() or not folders:
            return self.failure("Выберите существующий источник и хотя бы одну папку назначения")
        source = source.resolve()
        resolved = [Path(p).resolve() for p in folders]
        if any(not p.is_dir() for p in resolved):
            return self.failure("Одна из папок назначения недоступна")
        all_paths = [source] + resolved
        if any(a == b or a in b.parents or b in a.parents for i, a in enumerate(all_paths) for b in all_paths[i+1:]):
            return self.failure("Источник и папки назначения должны быть отдельными, не вложенными друг в друга")
        folders = [str(p) for p in resolved]
        self.store.set("source", str(source))
        self.store.set("folders", folders)
        semantic = self.semantic.isChecked()
        self.status.setText("Читаю документы…")

        def analyze(progress):
            examples, errors = [], []
            for folder in folders:
                progress("Индексирую: " + folder)
                docs, issues = scan(self.store, Path(folder), recursive=True, label=folder)
                examples.extend(docs)
                errors.extend(issues)
            # One content hash = one training example; explicit feedback takes precedence.
            unique = training_examples(examples, self.store.examples(folders))
            progress("Читаю новые файлы…")
            docs, issues = scan(self.store, source)
            errors.extend(issues)
            progress("Вычисляю рекомендации…")
            model = Recommender(unique, semantic)
            results = [model.recommend(doc) for doc in docs]
            search_docs = [d for d in examples if Path(d.path).is_file()] + docs
            search_model = Recommender(search_docs, semantic)
            return docs, results, errors, search_model, folders

        self.task(analyze, self.analysis_ready)

    def analysis_ready(self, result):
        self.documents, self.results, errors, self.index, folders = result
        self.completed_analysis = True
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.documents))
        for row, (doc, recommendation) in enumerate(zip(self.documents, self.results)):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            check.setCheckState(Qt.CheckState.Unchecked)
            check.setToolTip("Выбрать для перемещения")
            check.setData(Qt.ItemDataRole.AccessibleTextRole, "Выбрать " + Path(doc.path).name)
            self.table.setItem(row, 0, check)
            self.table.setItem(row, 1, QTableWidgetItem(Path(doc.path).name))
            self.table.item(row, 1).setToolTip(doc.path)
            combo = QComboBox()
            combo.addItem("Выберите папку…", "")
            combo.setAccessibleName("Папка для " + Path(doc.path).name)
            for folder in folders:
                name = Path(folder).name
                if sum(Path(f).name == name for f in folders) > 1:
                    name = f"{Path(folder).parent.name} / {name}"
                combo.addItem(name, folder)
                combo.setItemData(combo.count()-1, folder, Qt.ItemDataRole.ToolTipRole)
            if recommendation["folder"] and not recommendation["review"]:
                combo.setCurrentIndex(combo.findData(recommendation["folder"]))
            self.table.setCellWidget(row, 2, combo)
            combo.activated.connect(lambda _, r=row: self.folder_changed(r))
            self.table.setItem(row, 3, QTableWidgetItem(f'{recommendation["score"]:.3f}'))
            state = QTableWidgetItem("Нужен выбор" if recommendation["review"] else "Предложение")
            state.setForeground(QColor("#945400" if recommendation["review"] else "#24765a"))
            self.table.setItem(row, 4, state)
        self.table.blockSignals(False)
        self.errors.setText(f"Не удалось прочитать {len(errors)} файлов:\n" + "\n".join(errors[:5]))
        self.errors.setToolTip("\n".join(errors))
        self.errors.setVisible(bool(errors))
        needs_review = sum(r["review"] for r in self.results)
        self.summary.setText(f"Файлов: {len(self.documents)}   ·   С предложением: {len(self.documents)-needs_review}   ·   Нужен выбор: {needs_review}")
        self.results_stack.setCurrentIndex(1 if self.documents else 0)
        self.settings_button.setChecked(False)
        self.analyze.setText("Обновить список")
        if not self.documents:
            self.empty_title.setText("Пока нечего разбирать")
            self.empty_text.setText("В этой папке не найдено доступных документов.\nПоддерживаются PDF с текстом, DOCX, TXT и Markdown. Сканы пока пропускаются.")
        self.filter_text.clear()
        self.review_filter.setCurrentIndex(0)
        self.filter_rows()
        self.search_button.setEnabled(True)
        self.search_hint.setText("Ищем по содержимому выбранных папок. Enter или двойной щелчок открывает найденный документ.")
        self.evidence.setPlainText("Все предложения требуют вашего подтверждения. Измените папку при необходимости и отметьте файлы.")
        self.status.setText(f"Готово: {len(self.documents)} документов. Новое подтверждённое решение учитывается при следующем анализе.")
        self.refresh_history()
        if self.documents:
            self.table.selectRow(0)

    def show_evidence(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.documents):
            return
        doc, result = self.documents[row], self.results[row]
        self.detail_title.setText(Path(doc.path).name)
        self.open_file.setEnabled(Path(doc.path).is_file())
        e = html.escape
        title = "Нужно ваше решение" if result["review"] else "Почему эта папка"
        explanation = "Убедительного совпадения нет. Выберите папку вручную или оставьте файл на месте." if result["review"] else "В этой папке найдены документы с похожим содержимым."
        content = f"<h3>{title}</h3><p>{explanation}</p>"
        if result["folder"]:
            content += f"<p><b>{e(Path(result['folder']).name)}</b><br><span style='color:#64748b'>{e(result['folder'])}</span></p>"
        content += "<h4>Похожие документы</h4>"
        content += "".join(f"<p>{e(Path(ex.path).name)}<br><span style='color:#64748b'>Сходство {score:.2f}</span></p>" for score, ex in result["examples"])
        if not result["examples"]:
            content += "<p>Примеров пока нет. Ваш выбор станет первым.</p>"
        content += "<p style='color:#64748b'>Сходство — не вероятность правильного ответа.</p><hr><h4>Начало документа</h4>"
        content += f"<p>{e(doc.text[:2500]).replace(chr(10), '<br>')}</p>"
        self.evidence.setHtml(content)

    def apply_moves(self):
        selected = [(doc, self.table.cellWidget(i, 2).currentData()) for i, doc in enumerate(self.documents)
                    if self.table.item(i, 0).checkState() == Qt.CheckState.Checked]
        selected = [(doc, folder) for doc, folder in selected if folder]
        if not selected:
            return self.failure("Отметьте файлы и выберите для них папки")
        dialog = QDialog(self)
        dialog.setWindowTitle("Проверить перемещение")
        dialog.resize(720, 440)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(22, 22, 22, 22)
        layout.addWidget(self.label(f"Переместить файлов: {len(selected)}?", "emptyTitle"))
        layout.addWidget(self.label("Проверьте папки назначения. При совпадении имён файл получит новый номер.", "muted", wrap=True))
        preview = QTableWidget(len(selected), 2)
        preview.setHorizontalHeaderLabels(["Документ", "Куда"])
        preview.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        preview.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        preview.setColumnWidth(0, 230)
        preview.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        preview.verticalHeader().hide()
        preview.verticalHeader().setDefaultSectionSize(62)
        preview.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for row, (doc, folder) in enumerate(selected):
            for col, value in enumerate([Path(doc.path).name, f"{Path(folder).name}\n{folder}"]):
                item = QTableWidgetItem(value)
                item.setToolTip(doc.path if col == 0 else folder)
                preview.setItem(row, col, item)
        layout.addWidget(preview, 1)
        layout.addWidget(self.label("После переноса ваш выбор запомнится. Файлы можно вернуть через «Историю».", "muted", wrap=True))
        buttons = QDialogButtonBox()
        cancel = buttons.addButton("Вернуться", QDialogButtonBox.ButtonRole.RejectRole)
        confirm = buttons.addButton("Переместить", QDialogButtonBox.ButtonRole.AcceptRole)
        confirm.setObjectName("primary")
        cancel.setDefault(True)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        def apply(progress):
            batch, errors, moved = str(uuid.uuid4()), [], []
            for doc, folder in selected:
                progress("Перемещаю: " + Path(doc.path).name)
                try:
                    move(self.store, doc, folder, batch)
                    moved.append(doc.path)
                except Exception as exc:
                    errors.append(f"{Path(doc.path).name}: {exc}")
            return moved, errors

        self.task(apply, self.moves_ready)

    def moves_ready(self, result):
        moved, errors = result
        self.table.blockSignals(True)
        for row in reversed(range(len(self.documents))):
            if self.documents[row].path in moved:
                self.table.removeRow(row)
                del self.documents[row]
                del self.results[row]
        # Rebind handlers because row indices changed after removing moved files.
        for row in range(self.table.rowCount()):
            combo = self.table.cellWidget(row, 2)
            combo.activated.disconnect()
            combo.activated.connect(lambda _, r=row: self.folder_changed(r))
        self.table.blockSignals(False)
        self.index = None
        self.search_results.clear()
        self.search_button.setEnabled(False)
        self.search_hint.setText("Файлы переместились. Обновите список на первой вкладке, чтобы снова искать.")
        self.evidence.clear()
        self.open_file.setEnabled(False)
        self.status.setText(f"Перемещено: {len(moved)}. Осталось в списке: {len(self.documents)}. Отмена доступна в «Истории».")
        self.errors.setText("\n".join(errors))
        self.errors.setVisible(bool(errors))
        self.summary.setText(f"Осталось разобрать: {len(self.documents)}")
        self.refresh_history()
        self.update_selection()
        self.filter_rows()
        if not self.documents:
            self.results_stack.setCurrentIndex(0)
            self.empty_title.setText("Готово. Документы на своих местах")
            self.empty_text.setText("Все файлы из списка разобраны.\nДобавьте новые документы и нажмите «Обновить список».")
        elif self.table.rowCount():
            self.table.selectRow(0)

    def refresh_history(self):
        self.history_rows = self.store.history()
        self.history.setRowCount(len(self.history_rows))
        labels = {"done": "Перемещён", "undone": "Отменён", "needs_review": "Нужна ручная проверка",
                  "cancelled": "Не выполнен", "planned": "В процессе", "undoing": "Отмена в процессе"}
        for row, (_, _, source, destination, _, status, created) in enumerate(self.history_rows):
            local = datetime.fromisoformat(created).replace(tzinfo=timezone.utc).astimezone().strftime("%d.%m %H:%M")
            for col, value in enumerate([local, Path(source).name, Path(destination).parent.name, labels.get(status, status)]):
                item = QTableWidgetItem(value)
                item.setToolTip(source if col == 1 else destination if col == 2 else value)
                self.history.setItem(row, col, item)
        self.history_hint.setText("Выберите выполненное перемещение, чтобы вернуть файл. Полные пути — в подсказках при наведении." if self.history_rows else "Здесь пока пусто. После первого перемещения появится запись, которую можно отменить.")
        self.history.setVisible(bool(self.history_rows))
        self.history_selection()

    def undo_selected(self):
        row = self.history.currentRow()
        if row < 0:
            return
        operation = self.history_rows[row][0]
        if QMessageBox.question(self, "Отмена", "Вернуть файл в исходную папку?",
                                defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        def restore(progress):
            progress("Возвращаю файл…")
            undo(self.store, operation)
            return None
        self.task(restore, self.undo_ready)

    def undo_ready(self, _):
        self.invalidate()
        self.refresh_history()
        self.status.setText("Файл возвращён. Подтверждённая категория сохранена; отмена перемещения не отменяет обучение.")

    def search(self):
        if self.index is None or not self.query.text().strip():
            return self.failure("Сначала выполните анализ, затем введите запрос")
        index, query = self.index, self.query.text()
        self.task(lambda progress: index.search(query), self.search_ready)

    def search_ready(self, results):
        self.search_results.clear()
        for score, doc in results:
            self.search_results.addItem(f"{Path(doc.path).name}\n{Path(doc.path).parent}")
            self.search_results.item(self.search_results.count()-1).setData(Qt.ItemDataRole.UserRole, doc.path)
        self.search_hint.setText(f"Найдено документов: {len(results)}. Enter или двойной щелчок — открыть." if results else "Ничего не найдено. Попробуйте другую формулировку или несколько слов из документа.")
        self.status.setText(f"Поиск завершён: {len(results)} результатов.")

    def open_path(self, path):
        if Path(path).is_file():
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
                self.failure("Не удалось открыть документ. Проверьте приложение для этого типа файлов.")
        else:
            self.failure("Файл больше не находится по этому пути. Обновите список документов.")

    def closeEvent(self, event):
        if self.busy:
            self.status.setText("Дождитесь завершения операции перед закрытием.")
            event.ignore()
        else:
            event.accept()


def configure_style(app):
    app.setStyle("Fusion")
    app.setStyleSheet("""
      QWidget { font-family: "DejaVu Sans"; font-size: 13px; color: #233448; }
      QMainWindow { background: #f3f6fa; }
      QLabel#title { font-size: 28px; font-weight: 700; color: #152b42; }
      QLabel#muted { color: #5d6e82; font-size: 12px; }
      QLabel#sectionTitle { font-size: 13px; font-weight: 600; }
      QLabel#emptyTitle { font-size: 21px; font-weight: 600; color: #203d59; }
      QLabel#badge { color: #24644e; background: #e5f1eb; padding: 8px 13px; border-radius: 14px; font-size: 12px; }
      QLabel#warning { color: #805000; background: #fff3da; padding: 10px; border-radius: 6px; }
      QFrame#settingsPanel { background: #f5f8fc; border: 1px solid #dfe7ef; border-radius: 9px; }
      QFrame#detailPanel { background: #f5f8fc; border: 1px solid #e0e7ef; border-radius: 8px; }
      QFrame#detailPanel QTextEdit { background: transparent; border: 0; }
      QPushButton { min-height: 20px; padding: 8px 13px; border: 1px solid #ced8e3; border-radius: 6px; background: #fff; font-weight: 500; }
      QPushButton:hover { background: #eaf1fa; border-color: #9eb4cd; }
      QPushButton:pressed { background: #dce8f7; }
      QPushButton:disabled { background: #eef1f5; color: #8995a5; border-color: #e1e6ec; }
      QPushButton:focus { border: 2px solid #367cc4; padding: 7px 12px; }
      QPushButton#primary { background: #2468ad; color: white; border: 1px solid #2468ad; }
      QPushButton#primary:hover { background: #1b5794; }
      QPushButton#primary:disabled { background: #dde6ef; color: #687b91; border-color: #dde6ef; }
      QPushButton#primary:focus { border: 2px solid #112f50; }
      QLineEdit { background: #fff; border: 1px solid #ced8e3; border-radius: 6px; padding: 9px; min-height: 18px; selection-background-color: #2468ad; }
      QLineEdit:focus { border: 2px solid #367cc4; padding: 8px; }
      QComboBox { background: #fff; border: 1px solid #ced8e3; border-radius: 5px; padding: 7px 10px; min-height: 18px; }
      QComboBox:focus { border: 2px solid #367cc4; padding: 6px 9px; }
      QComboBox QAbstractItemView { background: white; selection-background-color: #e4effb; selection-color: #163f67; }
      QTableWidget { background: white; alternate-background-color: #fafbfd; border: 1px solid #e0e7ef; border-radius: 6px; gridline-color: #edf1f6; selection-background-color: #e4effb; selection-color: #183e64; }
      QTableWidget::item { padding: 8px; border-bottom: 1px solid #edf1f6; }
      QTableWidget::item:selected { background: #e4effb; color: #183e64; }
      QHeaderView::section { background: #f5f8fc; color: #627185; padding: 10px 6px; border: 0; border-bottom: 1px solid #e0e7ef; font-size: 12px; font-weight: 500; }
      QListWidget { background: white; border: 1px solid #dbe3ec; border-radius: 6px; padding: 5px; }
      QListWidget::item { padding: 5px; border-radius: 4px; }
      QListWidget::item:selected { background: #e4effb; color: #183e64; }
      QTextEdit { border: 1px solid #dbe3ec; border-radius: 6px; padding: 5px; }
      QTabWidget::pane { border: 1px solid #dce4ee; border-radius: 10px; background: white; top: -1px; }
      QTabBar::tab { background: transparent; color: #627185; padding: 12px 20px; border-bottom: 3px solid transparent; margin-right: 8px; }
      QTabBar::tab:selected { color: #205e9d; border-bottom: 3px solid #2468ad; font-weight: 600; }
      QTabBar::tab:hover { color: #205e9d; background: #eaf1fa; }
      QCheckBox { spacing: 9px; padding-top: 6px; }
      QCheckBox::indicator { width: 18px; height: 18px; }
      QSplitter::handle { background: #fff; width: 12px; }
      QProgressBar { background: #dce8f5; border: 0; border-radius: 3px; }
      QProgressBar::chunk { background: #2468ad; border-radius: 3px; }
      QScrollBar:vertical { width: 12px; background: #f5f8fc; }
      QScrollBar::handle:vertical { background: #bac8d9; min-height: 28px; border-radius: 5px; }
    """)



def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, help="Отдельная база данных, например для демонстрации")
    args = parser.parse_args()
    app = QApplication(sys.argv)
    app.setApplicationName("Tyr Desktop")
    configure_style(app)
    window = Window(Store(args.state))
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
