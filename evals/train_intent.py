"""Trains the small model that sorts messages (twiggy/genie/intent.py) on the chats in evals/unseen and on messages about other things.

    uv run --with scikit-learn python -m evals.train_intent                       # train on everything, write the weights
    uv run --with scikit-learn python -m evals.train_intent --without 280 281     # leave those sets out and say how it does on them

Whole sets are left out, never single messages: a set was written in one go, by one writer.
"""

import argparse
import gzip
import json
import random
from collections import Counter
from pathlib import Path

from twiggy.genie import intent

HERE = Path(__file__).parent
ORDERS = {"one", "two", "under", "dislike", "cannot", "allergy", "mild"}
MORE_THAN = 0.15  # a weight smaller than this moves nothing


def label(step: dict) -> str:
    do, want = step["do"], step["want"]
    if do in ORDERS:
        return "order"
    if do == "question":
        return "spicy" if "spicy" in want else "total" if "total" in want else "time"
    if do == "ask":
        return "compare" if "which of the two" in want else "price"
    if do == "drop one":
        return "only" if want.startswith("keep only") else "drop one"
    return {"more and place": "more"}.get(do, do)


def mistyped(text: str, r: random.Random) -> str:
    """Every fourth longer word with a letter lost, doubled or swapped."""
    words = text.split(" ")
    for k, w in enumerate(words):
        if w.isalpha() and len(w) > 3 and r.random() < 0.25:
            i = r.randrange(1, len(w) - 1)
            words[k] = r.choice([w[:i] + w[i + 1:], w[:i] + w[i] + w[i:], w[:i] + w[i + 1] + w[i] + w[i + 2:]])
    return " ".join(words)


def messages(folder: Path) -> list[tuple[int, str, list[dict], bool, str, str]]:
    rows = []
    for f in sorted(folder.glob("*.json")):
        for chat in json.loads(f.read_text()):
            items, placed = [], False
            for step in chat["steps"]:
                there = [] if placed else items
                rows.append((int(f.stem), intent.masked(step["say"], there), there, placed, label(step), step["say"]))
                placed = placed or step["do"] == "yes"
                if step.get("lines"):
                    items = [{"dish_id": str(k), "name": name, "quantity": n} for k, (name, n) in enumerate(step["lines"])]
    for m in json.loads((HERE / "intent_more.json").read_text()):  # one wish each, written by NVIDIA's models: never by those that write the chats
        there = [{"dish_id": str(k), "name": name, "quantity": n} for k, (n, name) in enumerate(m["cart"])]
        rows.append((0, intent.masked(m["text"], there), there, m["kind"] == "track", m["kind"], m["text"]))
    cart = [{"dish_id": "0", "name": "Masala Dosa", "quantity": 2}]
    for m in json.loads((HERE / "intent_other.json").read_text()):
        items = cart if m["cart"] else []
        rows.append((0 if len(m["text"]) % 5 else -1, intent.masked(m["text"], items), items, False, "other", m["text"]))
    return rows


def main() -> None:
    from sklearn.feature_extraction import DictVectorizer
    from sklearn.linear_model import LogisticRegression

    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--without", type=int, nargs="*", default=[])
    p.add_argument("--out", default=str(intent.WEIGHTS))
    a = p.parse_args()
    rows = messages(HERE / "unseen")
    left_out = {*a.without} | ({-1} if a.without else set())
    known, new = [r for r in rows if r[0] not in left_out], [r for r in rows if r[0] in left_out]
    r = random.Random(1)
    known = [(intent.features(t, items, placed), kind) for _, t, items, placed, kind, _ in known] + [
        (intent.features(mistyped(t, r), items, placed), kind) for _, t, items, placed, kind, _ in known if r.random() < 0.6]
    new = [(0, intent.features(t, items, placed), kind, said) for _, t, items, placed, kind, said in new]
    seen = Counter(f for x in known for f in x[0])
    vec = DictVectorizer()
    x = vec.fit_transform([{f: v for f, v in x[0].items() if seen[f] > 1} for x in known])
    model = LogisticRegression(C=20, max_iter=400).fit(x, [k[1] for k in known])
    weights = {}
    for name, column in zip(vec.get_feature_names_out(), model.coef_.T, strict=True):
        if kept := [[k, round(float(w), 2)] for k, w in enumerate(column) if abs(w) > MORE_THAN]:
            weights[name] = kept
    out = {"kinds": [str(k) for k in model.classes_], "bias": [round(float(b), 3) for b in model.intercept_], "weights": weights}
    Path(a.out).write_bytes(gzip.compress(json.dumps(out, separators=(",", ":")).encode(), mtime=0))
    print(f"{len(known)} messages, {len(weights)} features, {Path(a.out).stat().st_size // 1024} kB")
    if new:
        intent.WEIGHTS = Path(a.out)
        kinds, bias, table = out["kinds"], out["bias"], weights
        wrong = Counter()
        for _, feats, want, text in new:
            score = list(bias)
            for f, v in feats.items():
                for k, w in table.get(f, ()):
                    score[k] += w * v
            got, sure = intent.shares(kinds, score)
            for least in (0, 0.8, 0.9, 0.95):
                wrong[least, "read"] += sure >= least
                wrong[least, "wrong"] += sure >= least and got != want and not any({got, want} <= g for g in intent._TOGETHER)
            if sure >= 0.9 and got != want and not any({got, want} <= g for g in intent._TOGETHER):
                print(f"  {want} read as {got} ({sure:.2f}): {text[:120]}")
        for least in (0, 0.8, 0.9, 0.95):
            print(f"sure of {least}: {wrong[least, 'read']} of {len(new)} read, {wrong[least, 'wrong']} wrong")


if __name__ == "__main__":
    main()
