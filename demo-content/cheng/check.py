"""Check the fictional Cheng edition offline, without importing the application."""

import json
from collections import Counter
from datetime import date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
FIELDS = {
    "browser": {"site", "title"},
    "music": {"artist", "title", "kind"},
    "photo": {"shot"},
    "chat": {"role", "thread", "text"},
    "calendar": {"title", "start", "minutes"},
    "git": {"repo", "title"},
    "note": {"text"},
}


def read(path: str) -> dict | list:
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def by_id(rows: list) -> dict:
    result = {row["id"]: row for row in rows}
    require(len(rows) == len(result), f"Duplicate ID near {list(result)[:3]}")
    return result


def check_calendar(meta: dict, days: list) -> dict:
    first = date.fromisoformat(meta["begins"])
    clock = datetime.fromisoformat(meta["as_of"])
    expected = [(first + timedelta(days=i)).isoformat() for i in range(90)]
    require(meta["fictional"] and expected[-1] == str(clock.date()), "Invalid edition")
    require([day["date"] for day in days] == expected, "Missing or misplaced day")
    require(sum(not day["records"] for day in days) == 3, "Expected three blank days")
    zones = [(datetime.fromisoformat(z["since"]), ZoneInfo(z["zone"])) for z in meta["zones"]]
    rows = [row for day in days for row in day["records"]]
    records = by_id(rows)
    counts = Counter(r["source"] for r in rows)
    require(counts == meta["sources"] and len(rows) == 1200, f"Record totals {counts}")
    previous = None
    for day in days:
        for row in day["records"]:
            key, source = row["id"], row["source"]
            at = datetime.fromisoformat(row["at"])
            require(at.tzinfo is not None and at <= clock, f"Outside clock at {key}")
            zone = next(z for start, z in reversed(zones) if at >= start)
            require(at.utcoffset() == at.astimezone(zone).utcoffset(), f"Wrong offset at {key}")
            require(str(at.date()) == day["date"], f"Wrong day at {key}")
            require(previous is None or at > previous, f"Out of order at {key}")
            previous = at
            suffix = ".a" if row.get("role") == "assistant" else ""
            require(key == at.strftime("%m%d-%H%M") + suffix, f"Wrong ID at {key}")
            require(all(row.get(f) for f in FIELDS[source]), f"Incomplete {source} at {key}")
            if source == "calendar":
                start = datetime.fromisoformat(row["start"])
                require(start >= at and row["minutes"] > 0, f"Invalid plan at {key}")
            if source == "photo":
                shot = row["shot"]
                require(bool(shot["setting"] and shot["brief"]), f"Missing shot brief at {key}")
            if source == "chat":
                require(row["role"] in ("user", "assistant"), f"Invalid speaker at {key}")
                parent = row.get("reply_to", key)
                require(records[parent]["role"] == "user", f"Invalid prompt at {key}")
                reply = records[parent + ".a"]
                require(
                    reply["reply_to"] == parent and row["thread"] == reply["thread"],
                    f"Unpaired chat at {key}",
                )
    require({r["thread"] for r in rows if "thread" in r} == set(meta["threads"]), "Thread drift")
    return records


def check_refs(value: dict | list, records: dict, path: str) -> int:
    """Only originals can ground claims. Editorial rows and assistant text cannot."""
    if isinstance(value, list):
        return sum(check_refs(item, records, f"{path}/{i}") for i, item in enumerate(value))
    if not isinstance(value, dict):
        return 0
    if ("text" in value and "kind" not in value) or "name" in value:
        require("refs" in value, f"Missing evidence at {path}")
    count = 0
    for name, child in value.items():
        if name in ("refs", "exclude"):
            require(bool(child) and len(child) == len(set(child)), f"Invalid {name} in {path}")
            for key in child:
                require(
                    key in records and records[key].get("role") != "assistant",
                    f"Invalid original {key} in {path}",
                )
            if name == "refs":
                count += len(child)
        elif isinstance(child, (dict, list)):
            count += check_refs(child, records, f"{path}/{name}")
    return count


def check_timing(data: dict, records: dict) -> None:
    replies = {key for key, row in records.items() if row.get("role") == "assistant"}
    require(Counter(t["reply"] for t in data["turns"]) == Counter(replies), "Missing turn")
    for turn in data["turns"]:
        reply = records[turn["reply"]]
        require(
            reply["reply_to"] in turn["refs"] and max(turn["refs"]) < reply["id"],
            f"Missing prompt or future evidence at {reply['id']}",
        )
    for item in data["recaps"]:
        for key in item["refs"]:
            require(
                item["start"] <= records[key]["at"][:10] <= item["end"],
                f"Outside recap {item['id']}: {key}",
            )
    for m in data["memories"]:
        stages = [*m.get("history", []), m]
        for before, after in pairwise(stages):
            require(max(before["refs"]) < min(after["refs"]), f"Overlapping history at {m['id']}")


def check_song_evidence(questions: dict, offer: dict, records: dict) -> None:
    """Keep the initial guess separate from later playback and the home recording."""
    train = questions["train"]["parts"]
    route = ["1124-0912", "1124-1019", "1124-1035", "1124-1126"]
    require(
        [part["kind"] for part in train] == ["likely", "fact"]
        and all(part["refs"] == route for part in train)
        and [records[key]["source"] for key in route] == ["browser", "photo", "music", "photo"]
        and all(records[key].get("place") for key in (route[1], route[3])),
        "Ground the song guess in the route, station locations and track update alone",
    )
    updates = [
        key for key, row in records.items()
        if row["source"] == "music" and row["kind"] == "latest_track_update"
        and row["artist"] == "さユり" and row["title"] == "花の塔"
    ]
    follow_up = questions["count"]
    require(
        {key[:4] for key in updates} == {"1124", "1203", "1210"}
        and updates[0] == route[2]
        and offer["refs"] == updates
        and follow_up.get("after") == "train"
        and [part["kind"] for part in follow_up["parts"]] == ["fact", "limit"]
        and all(part["refs"] == updates for part in follow_up["parts"]),
        "Use the three days of original track updates, without inferring a play count",
    )


def check_links(data: dict, records: dict) -> None:
    stories = data["stories"]
    memories = by_id(data["memories"])
    albums = by_id(data["experiences"]["saved"])
    offers = by_id(data["experiences"]["suggestions"])
    questions = by_id(data["dialogues"])
    branches = by_id(data["branches"])
    story_ids = set(by_id(stories))
    for family in ("recaps", "entities"):
        by_id(data[family])
    require(len(stories) == 6, "Expected six stories")
    require(
        Counter(q for s in stories for q in s["dialogues"]) == Counter(questions.keys()),
        "Each dialogue needs exactly one story",
    )
    for key in ("help", "camp-again", "borrow"):
        require(questions[key].get("requires") == "camp.clarified", f"Leaked correction at {key}")
    require(
        questions["camp-again"].get("after") == "help"
        and questions["camp-again"]["user"] == questions["reject"]["user"],
        "Compare the same camping question only after Cheng supplies the reason",
    )
    camp_refs = [key for beat in by_id(stories)["gear"]["beats"] for key in beat["refs"]]
    require(
        camp_refs == memories["camp"]["refs"] and len(set(camp_refs)) == 8
        and all(records[key]["source"] == "browser" for key in camp_refs),
        "After a camping decision, the story must retain exactly the eight reviewed originals",
    )
    require(questions["album-after"].get("requires") == "pin.accepted", "Unapproved chapter")
    check_song_evidence(questions, offers["tower"], records)
    tenant = questions["tenant"]
    require(
        tenant.get("after") == "blue"
        and tenant["parts"][0]["kind"] == "likely"
        and all(
            records[key].get("thread") == "books"
            for part in tenant["parts"]
            for key in part["refs"]
        ),
        "Ground the nickname guess in Cheng's own bookshop messages",
    )
    for s in stories:
        require(set(s["related"]) <= story_ids, s["id"])
        require(set(s["memories"]) <= set(memories), s["id"])
        require(set(s["experiences"]) <= set(albums) | set(offers), s["id"])
        branch = branches[s["branch"]] if "branch" in s else None
        states = set()
        if branch:
            target = branch["target"]
            require(target in offers or memories[target]["state"] == "pending", target)
            states = {branch["initial"], *(a["to"] for a in branch["actions"])}
            for action in branch["actions"]:
                if "input" in action:
                    prompt = questions[action["input"]]
                    require(prompt["requires"] == f"{branch['id']}.{action['to']}", target)
        seen = set()
        for key in s["dialogues"]:
            q = questions[key]
            require("after" not in q or q["after"] in seen, f"Missing context at {key}")
            if "requires" in q:
                require(q["requires"] in {f"{branch['id']}.{v}" for v in states}, key)
            for part in q["parts"]:
                kind = part["kind"]
                if kind in ("respond", "action", "input"):
                    require("refs" not in part and (kind == "respond" or "requires" in q), key)
                else:
                    require(
                        kind in ("fact", "likely", "suggest", "limit", "collection")
                        and bool(part.get("refs")),
                        f"Ungrounded answer at {key}",
                    )
            seen.add(key)
    for album in albums.values():
        for before, after in pairwise(album["chapters"]):
            require(
                max(before["refs"]) < max(after["refs"]), f"Unordered chapters in {album['id']}"
            )
    for suggestion in offers.values():
        refs = suggestion["refs"]
        require(set(refs).isdisjoint(suggestion["exclude"]), suggestion["id"])
        require(len({r[:4] for r in refs}) >= 2, suggestion["id"])
        if suggestion["kind"] == "append":
            album = albums[suggestion["target"]]
            saved = [key for ch in album["chapters"] for key in ch["refs"]]
            require(album["status"] == "ongoing" and max(saved) < min(refs), "Premature append")
            accepted = next(a for a in branches["pin"]["actions"] if a["to"] == "accepted")
            require(accepted["refs"] == refs, "Append drift")
            require({records[k].get("repo") for k in refs} == {"photo-map"}, "Wrong repository")
    require("place" not in records["1124-1652"], "Unlocated photo must stay unlocated")
    require(
        memories["camp"]["state"] == "pending"
        and all(records[k]["source"] == "browser" for k in memories["camp"]["refs"]),
        "Camping must remain an unconfirmed browsing signal",
    )


def main() -> None:
    meta = read("manifest.json")
    days = [day for path in meta["days"] for day in read(path)]
    records = check_calendar(meta, days)
    names = (
        "turns",
        "recaps",
        "entities",
        "memories",
        "experiences",
        "stories",
        "dialogues",
        "branches",
    )
    data = {name: read(f"{name}.json") for name in names}
    count = check_refs(data, records, "cheng")
    check_timing(data, records)
    check_links(data, records)
    print(
        f"OK: {len(days)} days, {len(records)} records, {len(data['turns'])} chat turns, "
        f"{len(data['dialogues'])} dialogue examples, {count} original references"
    )


if __name__ == "__main__":
    main()
