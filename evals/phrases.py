"""How well a message Genie has never seen is read, slot by slot, with no model and no server.

    uv run python -m evals.phrases              # both halves
    uv run python -m evals.phrases --half seen  # only the half we are allowed to look at, with every miss
    LLM_MODEL=gemini-3.5-flash uv run python -m evals.phrases --restate gemini-3.5-flash  # hints once a model has put them in plain words; asks it 60 at a time

A hash of the text puts each phrase in one of two halves. Misses are printed for the "seen" half only, and the code
is improved on those. The "unseen" half just gives a score: that is the number that says how new wording will do.

"restated" is what Genie understands when the models have room only for one short line. The lines they wrote are kept in
results/restated.json, so the score can be repeated without a key.
"""

import argparse
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from twiggy.genie import understand as u
from twiggy.services.catalog import fix_typos, stem

HERE = Path(__file__).parent
SETS = {"ours": HERE / "phrases.txt", "gemini": HERE / "phrases_gemini.txt", "indirect": HERE / "phrases_indirect.txt",
        "practice": HERE / "phrases_practice.txt", "new": HERE / "phrases_new.txt", "daily": HERE / "phrases_daily.txt"}
RESTATED = HERE / "results/restated.json"  # model -> message -> its plain line
SAFETY = "audte"  # allergens, unlabelled allergies, diet, total, time


u._clock = lambda: datetime(2026, 12, 1, 12, 0)  # so that "before my 2 PM meeting" scores the same whenever this runs


def load(name: str) -> list[tuple[str, dict]]:
    rows = [line.rsplit("|", 1) for line in SETS[name].read_text().splitlines() if line.strip() and not line.startswith("#")]
    return [(text.strip(), dict(kv.split("=") for kv in want.split())) for text, want in rows]


def half(text: str, name: str = "") -> str:
    if name == "practice":
        return "seen"
    return "seen" if hashlib.md5(text.encode()).digest()[0] % 2 else "unseen"


def misread(text: str, want: dict, dishes: bool = True, line: str = "") -> dict:
    """The slots that came out wrong: {slot: (got, wanted)}. `line` is a model's plain restatement, used as the app uses it."""
    if "do" in want:
        if want["do"] in ("yes", "no", "neither"):
            got = "yes" if u.is_yes(text) else "no" if u.is_no(text) else "neither"
            if (got, want["do"]) == ("neither", "yes") and u.kind(text) == "checkout":
                got = "yes"  # shown the order once more: as good
        else:
            got = u.kind(text)
        return {} if got == want["do"] else {"do": (got, want["do"])}
    m = u.read(text)
    if line and not u.only_names_food(text, m):
        m = u.with_hints(m, line, new_order=True) or m
        text = m.text
    if "has" in want:  # which kinds of requirement were noticed; "cheap" and "in a hurry" decide the sorting
        t = u.normalize(text)
        got = {"avoid": m.allergens or m.unlabelled or m.maybe, "veg": m.diet or m.dish_diet, "time": m.max_eta or u.FASTEST.search(t),
               "money": m.max_total or u.CHEAPEST.search(t), "hot": m.min_spice, "mild": m.max_spice}
        got, wanted = {k for k, v in got.items() if v}, set(want["has"].split(",")) - {"none"}
        return {} if got == wanted else {"has": (sorted(got), sorted(wanted))}
    split = lambda key: sorted(want[key].split(",")) if key in want else []  # noqa: E731
    pairs = {
        "a": (sorted(m.allergens), split("a")), "u": (sorted(map(stem, m.unlabelled)), split("u")), "d": (m.diet or m.dish_diet, want.get("d")),
        "t": (m.max_total, int(want["t"]) if "t" in want else None), "e": (m.max_eta, int(want["e"]) if "e" in want else None),
        "q": (m.quantity or 1, int(want.get("q", 1))), "s": ("hot" if m.min_spice else "mild" if m.max_spice else None, want.get("s")),
        "w": (sorted(fix_typos(m.words)[0]), split("w")),
    }
    return {k: v for k, v in pairs.items() if v[0] != v[1] and (dishes or k not in "wu")}


def score(rows: list[tuple[str, dict]], dishes: bool) -> dict:
    wrong = [misread(t, w, dishes) for t, w in rows]
    return {"phrases": len(rows), "all_right": sum(not w for w in wrong),
            "limits_right": sum(not set(w) & {*SAFETY, "has"} for w in wrong)}


def ask(model: str, texts: list[str]) -> dict[str, str]:
    from openai import OpenAI

    from twiggy.config import settings
    from twiggy.genie.planner_llm import RESTATE

    url, key = settings.llm_provider(model)
    r = OpenAI(api_key=key, base_url=url or None, timeout=100).chat.completions.create(model=model, temperature=0, messages=[
        {"role": "system", "content": RESTATE + "\nYou get a numbered list. Answer with the same numbers, one line each, nothing else."},
        {"role": "user", "content": "\n".join(f"{i}. {t}" for i, t in enumerate(texts, 1))}])
    lines = {int(n): line.strip() for n, line in re.findall(r"^\s*(\d+)[.)]\s*(.+)$", r.choices[0].message.content or "", re.M)}
    return {t: lines[i] for i, t in enumerate(texts, 1) if i in lines}


def restated(only: str | None, model: str | None) -> dict:
    known = json.loads(RESTATED.read_text()) if RESTATED.exists() else {}
    if model:
        lines = known.setdefault(model, {})
        todo = [t for name in ("daily", "indirect") for t, _ in load(name) if t not in lines]
        for i in range(0, len(todo), 60):
            lines |= ask(model, todo[i:i + 60])
            RESTATED.write_text(json.dumps(known, indent=1, ensure_ascii=False) + "\n")
    out = {}
    for name, lines in known.items():
        for source in ("daily", "indirect"):  # apart, because the indirect ones were written by Gemini too
            for h in ("seen", "unseen"):
                have = [(t, w) for t, w in load(source) if half(t, source) == h and t in lines]
                if have and only in (None, h):
                    out.setdefault(name, {})[f"{source}, {h}"] = {
                        "phrases": len(have), "code_alone": sum(not misread(t, w, False) for t, w in have),
                        "restated": sum(not misread(t, w, False, lines[t]) for t, w in have)}
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--half", choices=["seen", "unseen"])
    p.add_argument("--restate", metavar="MODEL")
    p.add_argument("--save", action="store_true")
    a = p.parse_args()
    result = {}
    for name in SETS:
        halves = {h: [r for r in load(name) if half(r[0], name) == h] for h in ("seen", "unseen") if a.half in (None, h)}
        for text, want in halves.get("seen", []):
            if bad := misread(text, want, name == "ours"):
                print(f"{text!r}: " + "; ".join(f"{k} got {g}, wanted {w}" for k, (g, w) in bad.items()))
        result[name] = {h: score(rows, name == "ours") for h, rows in halves.items()}
    result["restated"] = restated(a.half, a.restate)
    print(json.dumps(result, indent=1))
    if a.save:
        (HERE / "results/phrases.json").write_text(json.dumps(result, indent=1) + "\n")


if __name__ == "__main__":
    main()
