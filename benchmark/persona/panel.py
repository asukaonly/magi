"""Prepare blinded choice, cross-topic matching and paired conversation reviews."""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

from .suite import PANEL, SLUGS, anonymize, normalize

# Each half contains a preference, a little incident, ordinary chat and imagination.
FOLDS = (("H01", "H02", "H03", "H04"), ("H05", "H07", "H06", "H08"))
LETTERS = "ABCD"


def _index(rows: list[dict], label: str) -> dict[tuple, str]:
    scripts = {s["id"]: s["turns"] for s in PANEL}
    indexed = {}
    for row in rows:
        scene = row["scene"]
        if row["label"] != label or scene not in scripts:
            continue
        turn = row["turn"]
        if (
            not 1 <= turn <= len(scripts[scene])
            or row["question"] != scripts[scene][turn - 1]
        ):
            raise ValueError("Scene differs from the frozen script")
        key = (row["model"], row["repeat"], scene, row["slug"], turn)
        if key in indexed or not row["answer"].strip():
            raise ValueError("Duplicate or empty response")
        indexed[key] = row["answer"]
    return indexed


def packets(
    rows: list[dict],
    before: str,
    after: str,
    target: str,
    seed: int,
    *,
    reverse: bool = False,
) -> tuple[list[dict], dict]:
    """Replace only the target, retaining the same three distractors for both arms."""
    if before == after or target not in SLUGS:
        raise ValueError("Expected two versions and one known persona")
    base, change = _index(rows, before), _index(rows, after)
    cohorts = {(m, n) for m, n, _, slug, _ in change if slug == target}
    if not cohorts or cohorts != {(m, n) for m, n, *_ in base}:
        raise ValueError("Unmatched models or rounds")
    rng = random.Random(seed)
    questions = {s["id"]: s["turns"] for s in PANEL}
    batches: dict[str, list] = {"choice": [], "match": [], "pair": []}
    for model, repeat in sorted(cohorts):

        def answer(
            label: str,
            scene: str,
            slug: str,
            turn: int = 1,
            *,
            cohort: tuple[str, int] = (model, repeat),
        ) -> str:
            source = change if label == after and slug == target else base
            key = (*cohort, scene, slug, turn)
            if key not in source:
                raise ValueError(f"Missing {label} response for {key}")
            return source[key]

        meta = {"model": model, "repeat": repeat}
        # Hold positions constant across arms, with separate anonymous sessions.
        layout_seed = rng.getrandbits(64)
        for label in (before, after):
            layout = random.Random(layout_seed)
            for refs, tests in (FOLDS, FOLDS[::-1]):
                order = layout.sample(SLUGS, len(SLUGS))
                reference = [
                    [
                        questions[s][0],
                        [normalize(answer(label, s, slug)) for slug in order],
                    ]
                    for s in refs
                ]
                pool = [(s, slug) for s in tests for slug in SLUGS]
                layout.shuffle(pool)
                queries = [
                    [questions[s][0], normalize(answer(label, s, slug))]
                    for s, slug in pool
                ]
                batches["match"].append(
                    (
                        {"reference": reference, "queries": queries},
                        {**meta, "label": label, "order": order, "truth": pool},
                    )
                )
                for scene in tests:
                    options = layout.sample(SLUGS, len(SLUGS))
                    batches["choice"].append(
                        (
                            {
                                "question": questions[scene][0],
                                "options": [
                                    anonymize(answer(label, scene, who))
                                    for who in options
                                ],
                            },
                            {**meta, "label": label, "scene": scene, "order": options},
                        )
                    )

        for group in (
            list(FOLDS[0] + FOLDS[1]),
            [s for s in questions if len(questions[s]) > 1],
        ):
            rng.shuffle(group)
            for i, scene in enumerate(group):
                labels = [before, after]
                if (i % 2 == 1) != reverse:
                    labels.reverse()
                replies = [
                    [
                        anonymize(answer(label, scene, target, t))
                        for t in range(1, len(questions[scene]) + 1)
                    ]
                    for label in labels
                ]
                batches["pair"].append(
                    (
                        {"questions": questions[scene], "replies": replies},
                        {**meta, "scene": scene, "order": labels},
                    )
                )

    public, private = [], {}
    for kind, batch in batches.items():
        rng.shuffle(batch)
        for item, key in batch:
            code = f"R{len(public) + 1:05}"
            public.append({"code": code, "kind": kind, **item})
            private[code] = key
    return public, private


def decode_match(key: dict, guesses: str) -> list[tuple[str, str, str]]:
    """Return scene, actual and guessed persona. Keep abstentions in the denominator."""
    if len(guesses) != len(key["truth"]) or set(guesses) - set(LETTERS + "X"):
        raise ValueError("Expected one A/B/C/D/X per query")
    return [
        (scene, actual, key["order"][LETTERS.index(g)] if g != "X" else "?")
        for (scene, actual), g in zip(key["truth"], guesses, strict=True)
    ]


def export(
    folder: Path, before: str, after: str, target: str, seed: int, reverse: bool
) -> None:
    """Separate reviewer forms from the private answer key."""
    rows = [
        json.loads(line)
        for line in (folder / "answers.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    forms, key = packets(rows, before, after, target, seed, reverse=reverse)
    fields = {
        "choice": ["continue_with", "why"],
        "match": ["guesses", "why"],
        "pair": ["natural", "continue_with", "respects_A", "respects_B", "why"],
    }
    output = folder / f"panel-{seed}-{'reverse' if reverse else 'direct'}"
    output.mkdir()
    (output / "private.json").write_text(json.dumps(key, indent=2), encoding="utf-8")
    for kind, names in fields.items():
        with (output / f"{kind}.jsonl").open("w", encoding="utf-8") as f:
            for form in forms:
                if form["kind"] == kind:
                    print(
                        json.dumps(
                            {**form, **dict.fromkeys(names, "")}, ensure_ascii=False
                        ),
                        file=f,
                    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("before")
    parser.add_argument("after")
    parser.add_argument("--target", choices=SLUGS, required=True)
    parser.add_argument("--seed", type=int, default=4101)
    parser.add_argument("--reverse", action="store_true")
    args = parser.parse_args()
    export(args.folder, args.before, args.after, args.target, args.seed, args.reverse)
