import os
import sqlite3
from pathlib import Path

import pytest
from docx import Document as Word
from pypdf import PdfWriter

from tyr_desktop.core import Store, Recommender, extract, scan, move, undo, fingerprint, transfer


@pytest.fixture
def workspace(tmp_path):
    source, target = tmp_path / "inbox", tmp_path / "target"
    source.mkdir()
    target.mkdir()
    store = Store(tmp_path / "state.db")
    return store, source, target


def test_russian_recommendations_and_corrections(workspace):
    store, source, sql = workspace
    finance = source.parent / "finance"
    finance.mkdir()
    (sql / "database.txt").write_text("База данных SQL таблицы соединения запросы первичные ключи", encoding="utf-8")
    (finance / "bill.txt").write_text("Оплата аренды квартиры договор платеж стоимость рубли", encoding="utf-8")
    incoming = source / "random.txt"
    incoming.write_text("SQL запросы соединения таблиц базы данных", encoding="utf-8")
    examples = scan(store, sql, label=str(sql))[0] + scan(store, finance, label=str(finance))[0]
    doc = store.document(incoming)
    assert Recommender(examples).recommend(doc)["folder"] == str(sql)
    store.learn(doc, str(finance))
    learned = store.examples([str(sql), str(finance)])
    assert Recommender(learned).recommend(doc)["folder"] == str(finance)


def test_move_collision_undo_and_feedback(workspace):
    store, source, target = workspace
    file = source / "отчёт.txt"
    file.write_text("Новый отчёт", encoding="utf-8")
    (target / file.name).write_text("Не трогать", encoding="utf-8")
    doc = store.document(file)
    result = move(store, doc, str(target), "batch")
    assert result.name == "отчёт (1).txt"
    assert not file.exists()
    assert (target / file.name).read_text() == "Не трогать"
    undo(store, store.history()[0][0])
    assert file.read_text() == "Новый отчёт"
    assert not result.exists()
    assert store.history()[0][5] == "undone"
    assert len(store.examples([str(target)])) == 1


def test_stale_analysis_preserves_files(workspace):
    store, source, target = workspace
    file = source / "a.txt"
    file.write_text("old")
    doc = store.document(file)
    file.write_text("changed")
    with pytest.raises(ValueError, match="изменился"):
        move(store, doc, str(target), "batch")
    assert file.read_text() == "changed"
    assert not list(target.iterdir())


def test_undo_rejects_modified_and_occupied_paths(workspace):
    store, source, target = workspace
    file = source / "a.txt"
    file.write_text("original")
    destination = move(store, store.document(file), str(target), "batch")
    operation = store.history()[0][0]
    file.write_text("someone else")
    with pytest.raises(ValueError, match="занято"):
        undo(store, operation)
    assert destination.read_text() == "original"
    file.unlink()
    destination.write_text("edited")
    with pytest.raises(ValueError, match="изменился"):
        undo(store, operation)
    assert destination.read_text() == "edited"


def test_transfer_does_not_overwrite_existing_destination(workspace):
    _, source, target = workspace
    a, b = source / "a.txt", target / "a.txt"
    a.write_text("a")
    b.write_text("b")
    with pytest.raises(FileExistsError):
        transfer(a, b, fingerprint(a))
    assert a.read_text() == "a" and b.read_text() == "b"
    assert len(list(target.iterdir())) == 1


def test_recovery_after_interruption(workspace):
    store, source, target = workspace
    a, b = source / "a.txt", target / "a.txt"
    a.write_text("original")
    digest = fingerprint(a)
    with store.connect() as db:
        db.execute("INSERT INTO moves(id,batch,source,destination,digest,status) VALUES (?,?,?,?,?,?)",
                   ("op", "b", str(a), str(b), digest, "planned"))
    transfer(a, b, digest)
    store.recover()
    assert store.history()[0][5] == "done"
    undo(store, "op")
    assert a.read_text() == "original"


def test_partial_move_keeps_both_for_manual_review(workspace):
    store, source, target = workspace
    a, b = source / "a.txt", target / "a.txt"
    a.write_text("original")
    b.write_text("original")
    with store.connect() as db:
        db.execute("INSERT INTO moves(id,batch,source,destination,digest,status) VALUES (?,?,?,?,?,?)",
                   ("op", "b", str(a), str(b), fingerprint(a), "planned"))
    store.recover()
    assert store.history()[0][5] == "needs_review"
    assert a.exists() and b.exists()


def test_cache_not_tricked_by_mtime(workspace):
    store, source, _ = workspace
    a = source / "a.txt"
    a.write_text("first")
    doc = store.document(a)
    stat = a.stat()
    a.write_text("other")
    os.utime(a, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    changed = store.document(a)
    assert changed.text == "other" and changed.digest != doc.digest


def test_docx_tables_text_and_empty_pdf(workspace):
    _, source, _ = workspace
    word = Word()
    word.add_paragraph("Русский документ")
    table = word.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "Данные таблицы"
    path = source / "report.docx"
    word.save(path)
    assert "Данные таблицы" in extract(path)
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    pdf = source / "scan.pdf"
    writer.write(pdf)
    with pytest.raises(ValueError, match="OCR"):
        extract(pdf)


def test_scan_skips_symlinks_and_reports_unreadable(workspace):
    store, source, target = workspace
    (target / "private.txt").write_text("external")
    (source / "link.txt").symlink_to(target / "private.txt")
    (source / "broken.pdf").write_bytes(b"not a PDF")
    docs, errors = scan(store, source)
    assert not docs and len(errors) == 2


def test_text_pdf_is_read(workspace):
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
    _, source, _ = workspace
    writer = PdfWriter()
    page = writer.add_blank_page(width=400, height=400)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
    content = DecodedStreamObject()
    content.set_data(b'BT /F1 12 Tf 20 300 Td (SQL database tables) Tj ET')
    page[NameObject('/Contents')] = writer._add_object(content)
    pdf = source / 'document.pdf'
    writer.write(pdf)
    assert 'SQL database tables' in extract(pdf)


def test_empty_folders_require_manual_choice():
    from tyr_desktop.core import Document
    result = Recommender([]).recommend(Document("a.txt", "hash", "русский текст"))
    assert result["review"] and not result["folder"]


def test_conflicting_duplicates_require_explicit_feedback():
    from tyr_desktop.core import Document, training_examples
    a = Document("a", "same", "SQL", "A")
    b = Document("b", "same", "SQL", "B")
    assert training_examples([a, b], []) == []
    corrected = Document("confirmed", "same", "SQL", "B", True)
    examples = training_examples([a, b], [corrected])
    assert len(examples) == 1
    assert Recommender(examples).recommend(a)["folder"] == "B"
