import json
import pytest
from tyr_desktop.evaluate import evaluate


def test_evaluation_uses_heldout_data_and_rejects_leakage(tmp_path):
    rows = []
    texts = {
        "sql": ["SQL таблицы базы данных запросы", "SQL соединение таблиц базы данных"],
        "travel": ["Поезд билет поездка вокзал вагон", "Билет поезд вокзал поездка место"],
    }
    for label, documents in texts.items():
        for i, text in enumerate(documents):
            path = tmp_path / f"{label}{i}.txt"
            path.write_text(text)
            rows.append(dict(path=path.name, label=label, split="train" if i == 0 else "test"))
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(rows))
    results = evaluate(manifest)
    assert results["train_n"] == 2 and results["test_n"] == 2
    assert {m["model"] for m in results["models"]} == {"extension_majority", "tfidf_logistic", "tfidf_examples"}
    (tmp_path / "sql1.txt").write_text(texts["sql"][0])
    with pytest.raises(ValueError, match="duplicate"):
        evaluate(manifest)
