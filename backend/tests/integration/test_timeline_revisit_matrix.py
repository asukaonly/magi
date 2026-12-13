"""Fixed timeline product cases with isolated plugin outputs and no personal records.

Run with MAGI_PLUGINS_ROOT pointing to a checkout of magi-plugins. No source
reader, external client, account or model is started by the test.
"""

from dataclasses import replace
from datetime import datetime, timezone
from importlib import import_module
import os
from pathlib import Path
from unittest.mock import Mock

import pytest

from api.test_timeline_experiences import timeline as timeline
from magi.awareness.ingestion_gateway import SourceIngestionGateway
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.source_event_projection import build_source_memory_event
from memory.test_durable_forgetting import _event

DAY = 86400
START = 1735732800
DETAILS = (
    "夜车上听的北极光",
    "红叶散步地图",
    "单车维修发票",
    "日落的堤岸",
    "演示日程安排",
    "相册索引合并",
    "旧书市集预约",
    "青铜器展厅",
    "机械键盘拆解",
    "雨夜公交站",
    "夏日祭海报",
    "音乐节返图",
    "晨跑补给点",
    "合唱团排练",
    "鞋带打结图解",
    "离线检索提交",
    "图书馆投影",
    "纹样采样",
    "日食观测",
    "白鲸的鸣叫",
)
SINGLE_SOURCES = (
    "now_playing",
    "chrome_history",
    "photos",
    "photos",
    "calendar",
    "git",
    "calendar",
    "photos",
    "chrome_history",
    "photos",
    "photos",
    "photos",
    "chrome_history",
    "calendar",
    "chrome_history",
    "git",
    "photos",
    "photos",
    "calendar",
    "now_playing",
)
STRONG = (
    "苔寺预约",
    "手冲研磨",
    "琵琶湖步道",
    "火山岩配方",
    "松林序曲",
    "秋分小调",
    "钟楼回声",
    "列车广播",
    "照片索引",
    "同步水位",
    "滚动焦点",
    "日志隔离",
)
WEAK = (
    ("git", "同仓不同提交"),
    ("photos", "同城两次出游"),
    ("calendar", "同场不同预约"),
    ("now_playing", "同名录音"),
    ("agent_history", "相同目录"),
    ("photos", "两张雪景"),
    ("git", "同作者不同事项"),
    ("calendar", "计划与签到"),
)


def _window(key):
    # Cross-day cases span at least seven days. Each case has one independent viewport.
    start = START + key * 110 * DAY
    return {"start": start - 1, "end": start + 92 * DAY}


async def _project(gateway, source, case, index, clue, ts, *, negative=False):
    if source.source_type == "chrome_history":
        url = f"https://example.org/articles/{case}" + (f"/{index}" if negative else "")
        raw = dict(
            url=url, visit_id=case * 100 + index + 1, visit_time=ts, title=clue, profile="Default"
        )
    elif source.source_type == "netease_music":
        raw = dict(
            track_name=clue,
            artist_name="Test",
            track_id=str(case * 10 + (index if negative else 0)),
            update_time=ts * 1000,
            play_duration_sec=180,
        )
    else:
        raw = dict(
            repository="local/project",
            event_kind="pull_request" if index == 0 else "pull_request_review",
            source_item_id=f"review-{case}-{index}",
            title=clue,
            summary=clue,
            number=case * 10 + (index if negative else 0),
            occurred_at=datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
        )
    output = await source.build_output(raw)
    # The host supplies the connection identity after plugin output.
    output.domain_payload.update(source_connection_id="matrix")
    output.provenance.update(source_connection_id="matrix")
    payload = await gateway._build_source_event_payload(
        source=source, output=output, metadata=None, allowed_edge_whitelist=[]
    )
    return build_source_memory_event(payload, event_id=f"c{case}-e{index}")


async def _find(client, case, clue, expected):
    response = await client.post("find", json={"query": clue, **_window(case), "limit": 5})
    assert response.status_code == 200, response.text
    assert {row["event_id"] for row in response.json()["events"]} == expected, (
        case,
        clue,
        response.text[:200],
    )


async def _cards(client, case):
    response = await client.get("suggestions", params=_window(case))
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def _confirm(client, card, token):
    request = {
        key: card[key]
        for key in ("event_ids", "suggestion_id", "input_fingerprint", "target_experience_id")
    }
    draft = (
        await client.post(
            "drafts",
            json={
                **request,
                "idempotency_key": token,
                "time_start": card["time_start"] - 1,
                "time_end": card["time_end"] + 1,
            },
        )
    ).json()
    response = await client.post(
        f"drafts/{draft['draft_id']}/commit",
        json={"expected_revision": draft["revision"], "idempotency_key": token + "-confirm"},
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_sixty_revisit_cases(timeline, monkeypatch):
    root = os.environ.get("MAGI_PLUGINS_ROOT")
    if not root:
        pytest.skip("Set MAGI_PLUGINS_ROOT to use the three source packages")
    # The cases span eighteen synthetic years. Observe them after the last visit.
    monkeypatch.setattr("magi.timeline.experiences.suggestions.time", lambda: START + 60 * 110 * DAY)
    monkeypatch.syspath_prepend(str(Path(root) / "plugins"))
    browser = import_module("chrome-history.source").ChromeHistoryTimelineSource()
    music = import_module("netease_music.source").NeteaseMusicTimelineSource()
    github = import_module("github_activity.source").GitHubActivitySource(
        access_token="", repositories=["local/project"]
    )
    strong_sources = [browser] * 4 + [music] * 4 + [github] * 4
    gateway = SourceIngestionGateway(event_bus=Mock(), memory_committer=Mock())
    client, memory = timeline

    async def store(case, index, source, clue, ts):
        await memory.l1.store(
            replace(
                _event(f"c{case}-e{index}", content=clue, timestamp=ts),
                user_id=CANONICAL_LOCAL_USER,
                source=source,
                metadata_json={"source_connection_id": "matrix"},
            )
        )

    for i, (source, clue) in enumerate(zip(SINGLE_SOURCES, DETAILS, strict=True)):
        ts = START + i * 110 * DAY
        await store(i, 0, source, clue, ts)
        await store(i, 1, source, clue, ts - (7, 30, 90)[i % 3] * DAY)
    for i, clue in enumerate(STRONG, 20):
        for j in (1, 0):
            await memory.l1.store(
                await _project(
                    gateway, strong_sources[i - 20], i, j, clue, START + (i * 110 + j * 7) * DAY
                )
            )
    for i, (source, clue) in enumerate(WEAK, 32):
        for j in range(2):
            await store(i, j, source, clue, START + (i * 110 + j * (7, 30, 90)[i % 3]) * DAY)
    for i in range(40, 60):
        for j in range(2):
            await memory.l1.store(
                await _project(
                    gateway,
                    (browser, music, github)[i % 3],
                    i,
                    j,
                    "同名对象",
                    START + (i * 110 + j * 7) * DAY,
                    negative=True,
                )
            )
    await client.post("organization", json={"refresh": True})
    for i, clue in enumerate(DETAILS):
        await _find(client, i, clue, {f"c{i}-e0"})
    for i, clue in enumerate((*STRONG, *(c for _, c in WEAK)), 20):
        await _find(client, i, clue, {f"c{i}-e0", f"c{i}-e1"})
    for i in range(32, 60):
        assert await _cards(client, i) == [], i
    assert (await client.get("experiences")).json()["items"] == []
    for i, clue in enumerate(STRONG, 20):
        cards = await _cards(client, i)
        assert len(cards) == 1 and set(cards[0]["event_ids"]) == {f"c{i}-e0", f"c{i}-e1"}, i
        item = await _confirm(client, cards[0], f"first-{i}")
        await memory.l1.store(
            await _project(
                gateway, strong_sources[i - 20], i, 2, clue, START + (i * 110 + 14) * DAY
            )
        )
        cards = await _cards(client, i)
        assert len(cards) == 1 and cards[0]["event_ids"] == [f"c{i}-e2"]
        assert cards[0]["target_experience_id"] == item["experience_id"]
        url = "experiences/" + item["experience_id"]
        assert (await client.get(url)).json()["source_event_count"] == 2
        updated = await _confirm(client, cards[0], f"again-{i}")
        assert (
            updated["experience_id"] == item["experience_id"] and updated["source_event_count"] == 3
        )
        rows = (await client.get(url + "/evidence")).json()["items"]
        assert {r["event_id"] for r in rows} == {f"c{i}-e{j}" for j in range(3)}
