"""Evaluate recommendations on an explicit JSON manifest, not user folders.

Manifest: [{"path": "relative/file.pdf", "label": "SQL", "split": "train|test"}].
Exact duplicate hashes across splits are rejected. Related versions must be
grouped manually before splitting. No content is sent to external APIs.
"""
import argparse
import json
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score

from .core import Store, Recommender, training_examples


def evaluate(manifest: Path, semantic=False):
    rows = json.loads(manifest.read_text())
    if not rows or any(r.get("split") not in {"train", "test"} for r in rows):
        raise ValueError("Every record needs a train/test split")
    with tempfile.TemporaryDirectory() as temp:
        store = Store(Path(temp) / "cache.db")
        partitions = {"train": [], "test": []}
        for row in rows:
            doc = store.document(manifest.parent / row["path"], row["label"])
            partitions[row["split"]].append(doc)
        train, test = partitions["train"], partitions["test"]
        if not train or not test:
            raise ValueError("Both train and test must be nonempty")
        if {d.digest for d in train} & {d.digest for d in test}:
            raise ValueError("Exact duplicate content crosses train/test")
        train = training_examples(train, [])
        labels = sorted({d.folder for d in train})
        if len(labels) < 2 or not {d.folder for d in test} <= set(labels):
            raise ValueError("Need >=2 training labels and all test labels represented in train")
        truth = [d.folder for d in test]
        extensions = defaultdict(Counter)
        majority = Counter(d.folder for d in train).most_common(1)[0][0]
        for doc in train:
            extensions[Path(doc.path).suffix.lower()][doc.folder] += 1
        baseline = [extensions[Path(d.path).suffix.lower()].most_common(1)[0][0]
                    if extensions[Path(d.path).suffix.lower()] else majority for d in test]
        output = []
        def metric(name, predicted, **extra):
            output.append(dict(model=name, accuracy=float(accuracy_score(truth, predicted)),
                               macro_f1=float(f1_score(truth, predicted, average="macro")), **extra))
        metric("extension_majority", baseline)
        vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(3,5), max_features=30000, sublinear_tf=True)
        x = vec.fit_transform([d.text for d in train])
        classifier = LogisticRegression(max_iter=1000, random_state=42).fit(x, [d.folder for d in train])
        metric("tfidf_logistic", classifier.predict(vec.transform([d.text for d in test])).tolist())
        for mode in ([False, True] if semantic else [False]):
            model = Recommender(train, mode)
            results = [model.recommend(doc) for doc in test]
            metric("e5_examples" if mode else "tfidf_examples", [r["folder"] for r in results],
                   top3_accuracy=float(np.mean([d.folder in [f for _, f in r["alternatives"]] for d, r in zip(test, results)])),
                   review_rate=float(np.mean([r["review"] for r in results])))
        return {"train_n": len(train), "test_n": len(test), "models": output,
                "limitations": ["No automatic protection against near-duplicate document versions",
                                "Review thresholds are heuristic; not calibrated confidence",
                                "This is a fixed split; no tuning on test allowed",
                                "Original Rust Tyr is not executed by this benchmark"]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--semantic", action="store_true")
    args = parser.parse_args()
    print(json.dumps(evaluate(args.manifest, args.semantic), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
