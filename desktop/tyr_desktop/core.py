"""Local document index, recommendations and recoverable file operations.

No model decision moves a file. The caller must pass a confirmed destination.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import uuid
from functools import lru_cache
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

SUPPORTED = {".txt", ".md", ".pdf", ".docx"}
MAX_BYTES = 30 * 1024 * 1024
MAX_CHARS = 100_000


def fingerprint(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def extract(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Ожидается обычный файл, не символическая ссылка")
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("Файл больше 30 МБ")
    suffix = path.suffix.lower()
    if suffix in {".txt", ".md"}:
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1251")
    elif suffix == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(path)
        if reader.is_encrypted:
            raise ValueError("PDF защищён паролем")
        text = "\n".join((page.extract_text() or "") for page in reader.pages[:100])
    elif suffix == ".docx":
        from docx import Document
        doc = Document(path)
        text = "\n".join([p.text for p in doc.paragraphs] +
                         [" | ".join(c.text for c in row.cells) for table in doc.tables for row in table.rows])
    else:
        raise ValueError("Формат не поддерживается")
    if not text.strip():
        raise ValueError("Нет извлекаемого текста. Для сканов требуется OCR")
    return text[:MAX_CHARS]


@dataclass
class Document:
    path: str
    digest: str
    text: str
    folder: str = ""
    confirmed: bool = False


class Store:
    def __init__(self, path: Path | None = None):
        base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share"))) / "tyr-desktop"
        self.path = path or base / "state.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS cache(path TEXT PRIMARY KEY, digest TEXT, text TEXT);
                CREATE TABLE IF NOT EXISTS feedback(digest TEXT PRIMARY KEY, text TEXT, folder TEXT);
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS moves(
                  id TEXT PRIMARY KEY, batch TEXT, source TEXT, destination TEXT, digest TEXT,
                  status TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
            """)
        self.path.chmod(0o600)

    def connect(self):
        return sqlite3.connect(self.path, timeout=30)

    def get(self, key, default=None):
        with self.connect() as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key, value):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, json.dumps(value)))

    def document(self, path: Path, folder="") -> Document:
        # Hash content rather than trusting mtime. Reject symlinks before resolving.
        if path.is_symlink():
            raise ValueError("Символическая ссылка пропущена")
        path = path.resolve()
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("Файл больше 30 МБ")
        digest = fingerprint(path)
        with self.connect() as db:
            row = db.execute("SELECT text FROM cache WHERE path=? AND digest=?", (str(path), digest)).fetchone()
        text = row[0] if row else extract(path)
        if fingerprint(path) != digest:
            raise ValueError("Файл изменился во время чтения")
        if not row:
            with self.connect() as db:
                db.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?)", (str(path), digest, text))
        return Document(str(path), digest, text, folder)

    def learn(self, doc: Document, folder: str):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO feedback VALUES (?,?,?)", (doc.digest, doc.text, folder))

    def examples(self, folders: list[str]) -> list[Document]:
        with self.connect() as db:
            rows = db.execute("SELECT digest,text,folder FROM feedback").fetchall()
        return [Document("Подтверждённое решение", digest, text, folder, True)
                for digest, text, folder in rows if folder in folders and Path(folder).is_dir()]

    def history(self):
        with self.connect() as db:
            return db.execute("SELECT id,batch,source,destination,digest,status,created FROM moves ORDER BY created DESC,rowid DESC").fetchall()

    def status(self, operation, status):
        with self.connect() as db:
            db.execute("UPDATE moves SET status=? WHERE id=?", (status, operation))

    def recover(self):
        """Reconcile interrupted moves without deleting or overwriting anything."""
        for operation, _, source, destination, digest, status, _ in self.history():
            if status not in {"planned", "undoing"}:
                continue
            src, dst = Path(source), Path(destination)
            src_ok = src.is_file() and not src.is_symlink() and fingerprint(src) == digest
            dst_ok = dst.is_file() and not dst.is_symlink() and fingerprint(dst) == digest
            if status == "planned":
                new = "done" if dst_ok and not src.exists() else "cancelled" if src_ok and not dst.exists() else "needs_review"
            else:
                new = "undone" if src_ok and not dst.exists() else "done" if dst_ok and not src.exists() else "needs_review"
            self.status(operation, new)


def scan(store: Store, folder: Path, recursive=False, label=""):
    documents, errors = [], []
    folder = folder.resolve()
    paths = folder.rglob("*") if recursive else folder.iterdir()
    for path in sorted(paths):
        relative = path.relative_to(folder)
        if any(part.startswith(".") for part in relative.parts):
            continue
        if any(parent.is_symlink() for parent in path.parents if parent != folder and folder in parent.parents):
            continue
        if not path.is_file() or path.suffix.lower() not in SUPPORTED:
            continue
        try:
            documents.append(store.document(path, label))
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
    return documents, errors


@lru_cache(maxsize=1)
def semantic_encoder():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer("intfloat/multilingual-e5-small", device="cpu")


def training_examples(documents, feedback):
    """Duplicate copies are not extra evidence; conflicting labels are excluded."""
    groups = {}
    for doc in documents:
        groups.setdefault(doc.digest, []).append(doc)
    unique = {digest: docs[0] for digest, docs in groups.items() if len({d.folder for d in docs}) == 1}
    for doc in feedback:
        unique[doc.digest] = doc
    return list(unique.values())


class Recommender:
    def __init__(self, examples: list[Document], semantic=False):
        self.examples = examples
        self.semantic = semantic
        self.vectorizer = None
        if not examples:
            self.matrix = None
            return
        texts = [d.text for d in examples]
        if semantic:
            # Explicit opt-in; first activation downloads public model weights.
            self.encoder = semantic_encoder()
            self.matrix = self.encoder.encode(["passage: " + t[:6000] for t in texts], normalize_embeddings=True)
        else:
            self.vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), max_features=30_000, sublinear_tf=True)
            self.matrix = self.vectorizer.fit_transform(texts)

    def similarities(self, text: str, query=False):
        if self.matrix is None:
            return np.array([])
        if self.semantic:
            prefix = "query: " if query else "passage: "
            vector = self.encoder.encode([prefix + text[:6000]], normalize_embeddings=True)
        else:
            vector = self.vectorizer.transform([text])
        return cosine_similarity(vector, self.matrix)[0]

    def recommend(self, doc: Document):
        exact = next((e for e in self.examples if e.confirmed and e.digest == doc.digest), None)
        if exact:
            return {"folder": exact.folder, "score": 1., "margin": 1., "examples": [(1., exact)],
                    "alternatives": [(1., exact.folder)], "review": False}
        scores = self.similarities(doc.text)
        grouped = {}
        for i in np.argsort(-scores):
            example = self.examples[i]
            grouped.setdefault(example.folder, []).append((float(scores[i]), example))
        ranked = sorted(((float(np.mean([x[0] for x in items[:3]])), folder, items[:3])
                         for folder, items in grouped.items()), reverse=True, key=lambda x: x[0])
        if not ranked:
            return {"folder": "", "score": 0., "margin": 0., "examples": [], "alternatives": [], "review": True}
        score, folder, evidence = ranked[0]
        margin = score - ranked[1][0] if len(ranked) > 1 else score
        # Heuristic review gate, never represented as calibrated confidence.
        threshold = .75 if self.semantic else .20
        return {"folder": folder, "score": score, "margin": margin, "examples": evidence,
                "alternatives": [(s, f) for s, f, _ in ranked[:3]], "review": score < threshold or margin < .03}

    def search(self, query, limit=20):
        scores = self.similarities(query, query=True)
        return [(float(scores[i]), self.examples[i]) for i in np.argsort(-scores)[:limit] if scores[i] > 0]


def unique_destination(folder: Path, name: str):
    path = folder / name
    for index in range(10_000):
        candidate = path if index == 0 else path.with_name(f"{path.stem} ({index}){path.suffix}")
        if not os.path.lexists(candidate):
            return candidate
    raise ValueError("Не удалось подобрать свободное имя")


def transfer(source: Path, destination: Path, digest: str):
    """Copy to staging, verify, publish exclusively, then unlink original.

    Never overwrite an existing destination, including a dangling symlink.
    """
    if source.is_symlink() or not source.is_file() or fingerprint(source) != digest:
        raise ValueError("Исходный файл изменился или недоступен. Повторите анализ")
    fd, temp = tempfile.mkstemp(prefix=".tyr-stage-", dir=destination.parent)
    os.close(fd)
    stage = Path(temp)
    try:
        shutil.copy2(source, stage)
        with stage.open("rb") as stream:
            os.fsync(stream.fileno())
        if fingerprint(stage) != digest or fingerprint(source) != digest:
            raise ValueError("Содержимое файла изменилось во время копирования")
        os.link(stage, destination)  # Atomic no-clobber publication on Linux.
        try:
            if source.is_symlink() or fingerprint(source) != digest:
                raise ValueError("Источник изменился; удаление отменено")
            source.unlink()
        except Exception:
            # Keep both copies for recovery, never remove an uncertain destination.
            raise
    finally:
        stage.unlink(missing_ok=True)


def move(store: Store, doc: Document, folder: str, batch: str):
    source = Path(doc.path)
    target_folder = Path(folder)
    if target_folder.is_symlink() or not target_folder.is_dir():
        raise ValueError("Папка назначения недоступна или является ссылкой")
    target_folder = target_folder.resolve()
    if source.parent.resolve() == target_folder:
        raise ValueError("Файл уже находится в этой папке")
    destination = unique_destination(target_folder, source.name)
    operation = str(uuid.uuid4())
    with store.connect() as db:
        db.execute("INSERT INTO moves(id,batch,source,destination,digest,status) VALUES (?,?,?,?,?,?)",
                   (operation, batch, str(source), str(destination), doc.digest, "planned"))
    try:
        transfer(source, destination, doc.digest)
    except Exception:
        store.recover()
        raise
    store.status(operation, "done")
    store.learn(doc, str(target_folder))
    return destination


def undo(store: Store, operation: str):
    row = next((r for r in store.history() if r[0] == operation), None)
    if not row or row[5] != "done":
        raise ValueError("Операция недоступна для отмены")
    _, _, source, destination, digest, _, _ = row
    src, dst = Path(source), Path(destination)
    if os.path.lexists(src):
        raise ValueError("Исходное имя уже занято. Ничего не перезаписано")
    if not src.parent.is_dir():
        raise ValueError("Исходная папка больше не существует")
    store.status(operation, "undoing")
    try:
        transfer(dst, src, digest)
    except Exception:
        store.recover()
        raise
    store.status(operation, "undone")
