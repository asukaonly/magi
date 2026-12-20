"""Fixed, repository-relative resource names shared by packaging and demo launch."""

from pathlib import Path

BOOKS = (
    "manifest",
    "stories",
    "dialogues",
    "turns",
    "branches",
    "memories",
    "entities",
    "experiences",
    "recaps",
)
DAYS = ("days/01.json", "days/02.json", "days/03.json")
EDITION_FILES = (*(f"{name}.json" for name in BOOKS), *DAYS)
EDITION_DIR = Path("demo-content") / "cheng"
