"""Export anonymous, independently shuffled rows for human or model review."""

from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path

from .suite import PANEL, SCENES, normalize


def blind_rows(rows: list[dict], *, seed: int) -> tuple[list[dict], dict[str, str]]:
    """Hide provider, variant, persona, punctuation and grouping from reviewers."""
    prompts = {s["id"]: s for s in SCENES + PANEL}
    order = list(rows)
    random.Random(seed).shuffle(order)
    samples, key = [], {}
    for i, row in enumerate(order, 1):
        scene = prompts[row["scene"]]
        history = [t for pair in scene.get("history", []) for t in pair]
        history.extend(scene["turns"][: row["turn"]])
        code = f"R{i:05}"
        key[code] = row["key"]
        samples.append(
            {
                "code": code,
                "context": " / ".join(history),
                "reply": normalize(row["answer"]),
            }
        )
    return samples, key


def export(folder: Path, seed: int) -> None:
    rows = [
        json.loads(line)
        for line in (folder / "answers.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    samples, key = blind_rows(rows, seed=seed)
    with (folder / "blind.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "code",
                "context",
                "reply",
                "guess",
                "natural",
                "preference",
                "note",
            ],
        )
        writer.writeheader()
        writer.writerows(samples)
    (folder / "key.json").write_text(json.dumps(key, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--seed", type=int, default=4101)
    args = parser.parse_args()
    export(args.folder, args.seed)
