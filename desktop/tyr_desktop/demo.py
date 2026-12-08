"""Synthetic documents for a safe first run; no user files are read."""
import argparse
from pathlib import Path
from docx import Document as Word
from .core import Store

TOPICS = {
    "Базы данных": [
        "SQL запросы SELECT FROM WHERE. Соединения таблиц JOIN по первичному и внешнему ключу.",
        "Реляционная база данных. Нормализация таблиц, индексы, транзакции и ограничения целостности.",
        "Практическая работа: написать SQL запрос с группировкой GROUP BY и соединением таблиц.",
    ],
    "Поездки": [
        "Бронирование гостиницы. Заезд, выезд, номер отеля, проживание и стоимость поездки.",
        "Железнодорожный билет. Поезд Москва Казань, дата отправления, пассажир, вагон и место.",
        "Маршрут поездки: купить билет на поезд, забронировать гостиницу и уточнить время заезда.",
    ],
    "Покупки": [
        "Кассовый чек: товар, цена, количество, оплата покупки банковской картой и сумма.",
        "Гарантийный талон. Покупка ноутбука, серийный номер товара, магазин и срок гарантии.",
        "Чек на покупку монитора. Товар, стоимость, магазин, гарантийное обслуживание.",
    ],
}


def create_demo(root: Path):
    root.mkdir(parents=True, exist_ok=False)
    inbox = root / "Новые файлы"
    inbox.mkdir()
    folders = []
    for i, (topic, texts) in enumerate(TOPICS.items()):
        folder = root / topic
        folder.mkdir()
        folders.append(str(folder.resolve()))
        for j, text in enumerate(texts[:2]):
            (folder / f"Пример {j+1}.txt").write_text(text, encoding="utf-8")
        doc = Word()
        doc.add_paragraph(texts[2])
        doc.save(inbox / f"document_{i+1}.docx")
    (inbox / "непонятное.txt").write_text("Оранжевый воздушный шар над полем и радуга", encoding="utf-8")
    store = Store(root / "demo-state.sqlite3")
    store.set("source", str(inbox.resolve()))
    store.set("folders", folders)
    return store


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    store = create_demo(args.directory)
    print(store.path)


if __name__ == "__main__":
    main()
