"""The cloud pair can resume only matching public histories and meters actual final usage."""

import json
import sqlite3
from types import SimpleNamespace

import pytest
import yaml

from benchmark.longmemeval.cloud_meter import configured_cloud, reported_usage
from benchmark.longmemeval.paired_cloud import pending_records


def test_usage_accepts_both_openai_protocols_and_preserves_cache_detail():
    usage = {"input_tokens": 2048, "input_tokens_details": {"cached_tokens": 1024}, "output_tokens": 146}
    assert reported_usage(json.dumps({"usage": usage}).encode()) == usage
    final_event = json.dumps({"type": "response.completed", "response": {"usage": usage}}).encode()
    assert reported_usage(b"data: " + final_event + b"\n\ndata: [DONE]\n") == usage
    assert reported_usage(b"data: [DONE]\n") is None


def test_custom_endpoint_cannot_fall_back_to_another_provider(tmp_path):
    config = {
        "selections": {"auxiliary": {"provider_id": "test", "model": "example"}},
        "providers": {"test": {"provider_type": "custom", "enabled": True, "api_key": "test-value"}},
    }
    settings = tmp_path / "llm.yaml"
    settings.write_text(yaml.safe_dump(config))
    with pytest.raises(ValueError, match="own HTTPS endpoint"):
        configured_cloud(settings, "auxiliary")


def test_resume_checks_content_and_namespace_before_any_remote_work(tmp_path):
    records = [
        SimpleNamespace(turn_id=t, session_id="s", role="user", timestamp=1.0, content="hello")
        for t in ("t1", "t2")
    ]
    folder = tmp_path / "data/data/memory"
    folder.mkdir(parents=True)
    with sqlite3.connect(folder / "l1_events.db") as db:
        db.execute("CREATE TABLE fact_events(turn_id,user_id,session_id,content,timestamp,event_type,source)")
        db.execute("INSERT INTO fact_events VALUES('t2','public','s','hello',1,'UserMessage','chat')")
    assert list(pending_records(tmp_path, records, "public")) == [records[0]]
    with sqlite3.connect(folder / "l1_events.db") as db:
        db.execute("UPDATE fact_events SET content='unknown history'")
    with pytest.raises(RuntimeError, match="frozen case"):
        pending_records(tmp_path, records, "public")


def test_summary_audit_checks_each_historical_window_and_its_own_links(tmp_path):
    from benchmark.longmemeval.paired_cloud_audit import audit_historical_summaries

    memory = tmp_path / "data/data/memory"
    memory.mkdir(parents=True)
    with sqlite3.connect(memory / "l1_events.db") as db:
        db.execute("CREATE TABLE fact_events(event_id,timestamp,user_id,source,deleted_at)")
        db.executemany(
            "INSERT INTO fact_events VALUES (?, ?, ?, 'chat', NULL)",
            [
                ("own", 999.0, "public"),
                ("other", 999.0, "another-case"),
                ("prior", -4000.0, "public"),
                ("future", 1002.0, "public"),
            ],
        )
    with sqlite3.connect(memory / "memory.db") as db:
        db.execute(
            "CREATE TABLE summaries(summary_id,summary_type,summary_category,period_start,period_end,"
            "source_event_ids,source_event_count,derivation_state)"
        )
        db.execute("CREATE TABLE summary_event_links(summary_id,event_id)")
        db.executemany(
            "INSERT INTO summaries VALUES(?, 'temporal', ?, ?, 1000.0, ?, ?, 'current')",
            [
                ("unrelated", "state_change", 500.0, '["own"]', 1),
                ("good-hour", "hour", 1000.0 - 3600, '["own","prior"]', 2),
                ("bad-day", "day", 1000.0 - 86400, '["other","future"]', 2),
            ],
        )
        db.executemany(
            "INSERT INTO summary_event_links VALUES(?,?)",
            [
                ("unrelated", "own"),
                ("good-hour", "own"),
                ("bad-day", "other"),
                ("good-hour", "prior"),
                ("bad-day", "future"),
            ],
        )
    windows = audit_historical_summaries(tmp_path, 1000.0, "public")
    assert windows["hour"]["state"] == "linked"
    assert windows["hour"]["summaries"][0]["same_namespace_event_ids"] == ["own", "prior"]
    assert windows["hour"]["summaries"][0]["in_window_links"] == 1
    assert windows["hour"]["summaries"][0]["prior_window_event_ids"] == ["prior"]
    assert windows["day"]["summaries"][0]["future_event_ids"] == ["future"]
    assert windows["day"]["state"] == "source_mismatch"
    assert windows["day"]["summaries"][0]["unmatched_links"] == ["other"]
    assert windows["week"]["state"] == windows["month"]["state"] == "missing_with_sources"


def test_relay_keeps_official_window_and_only_ephemeral_worker_credentials(tmp_path):
    from benchmark.longmemeval.cloud_meter import CLOUD_API, isolated_llm_settings
    from benchmark.longmemeval.paired_cloud import ROOT

    config = tmp_path / "llm.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "selections": {"auxiliary": {"provider_id": "openai", "model": "gpt-6-luna"}},
                "providers": {"openai": {"provider_type": "openai", "api_key": "not-for-worker"}},
            }
        )
    )
    settings = isolated_llm_settings(
        config,
        "auxiliary",
        ROOT / "backend/configs/llm_providers.yaml",
        CLOUD_API,
        "run-token",
    )
    selected = settings["selections"]["core"]
    assert selected["provider_id"] == "openai"
    assert selected["limits"] == {"context_window": 1050000, "max_output_tokens": 128000}
    assert settings["providers"]["openai"]["api_key"] == "run-token"
    assert "not-for-worker" not in json.dumps(settings)


def test_resume_rejects_a_prediction_from_another_product_revision(tmp_path):
    from benchmark.longmemeval.paired_cloud import ROOT, run_case

    args = SimpleNamespace(embedding=tmp_path, product_root=ROOT, stage="query", arm="full", case="case")
    (tmp_path / "query.json").write_text(json.dumps({"product_revision": "other-build"}))
    with pytest.raises(RuntimeError, match="different product revision"):
        run_case(args, {"question_id": "case"}, tmp_path)


@pytest.mark.parametrize("stage", ["probe", "query"])
def test_resume_rejects_a_local_recipient_prediction(tmp_path, stage):
    import subprocess

    from benchmark.longmemeval.paired_cloud import ROOT, run_case

    args = SimpleNamespace(embedding=tmp_path, product_root=ROOT, stage=stage, arm="l1", case="case")
    revision = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    result = {"product_revision": revision, "trace": {"egress_privacy": {"is_local_provider": True}}}
    (tmp_path / (stage + ".json")).write_text(json.dumps(result))
    with pytest.raises(RuntimeError, match="did not apply the cloud egress policy"):
        run_case(args, {"question_id": "case"}, tmp_path)


def test_physical_vector_comparison_reports_roundoff_and_rejects_different_chunks():
    import numpy as np
    from benchmark.longmemeval.paired_cloud_corpus import compare_vectors

    key = ("original-turn", 0)
    left = {key: ("same", np.array([1.0, 0.125], dtype="<f4").tobytes())}
    right = {key: ("same", np.array([1.0, 0.12504], dtype="<f4").tobytes())}
    result = compare_vectors(left, right)
    assert result["matched_chunks"] == 1 and result["byte_identical_vectors"] == 0
    assert 0.00003 < result["max_absolute_difference"] < 0.00005
    assert 0.99999 < result["min_cosine_similarity"] < 1
    with pytest.raises(ValueError, match="chunk identities or texts"):
        compare_vectors(left, {key: ("other", right[key][1])})


def test_meter_preserves_remote_classification_and_only_forwards_the_expected_requests(tmp_path):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    import httpx

    from benchmark.longmemeval.cloud_meter import CLOUD_API, meter
    from magi.memory.privacy_filter import is_local_llm_endpoint

    received = []
    usage = {"input_tokens": 43, "output_tokens": 7}

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, self.headers["Authorization"], payload))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"usage": usage}).encode())

        def log_message(self, *_args):
            pass

    assert not is_local_llm_endpoint(CLOUD_API)
    payload = {"model": "test-model"}
    with ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with meter(
                f"http://127.0.0.1:{server.server_port}/v1",
                "upstream-token",
                "test-model",
                tmp_path,
                "query",
            ) as (proxy, token):
                with httpx.Client(proxy=proxy, trust_env=False) as client:
                    route = CLOUD_API + "/responses"
                    headers = {"Authorization": "Bearer " + token}
                    assert client.post(route, json=payload).status_code == 403
                    assert (
                        client.post(
                            "http://other.invalid/v1/responses", headers=headers, json=payload
                        ).status_code
                        == 404
                    )
                    assert client.post(route, headers=headers, json={"model": "wrong"}).status_code == 400
                    assert client.post(route, headers=headers, json=payload).json() == {"usage": usage}
        finally:
            server.shutdown()
            thread.join()
    assert received == [("/v1/responses", "Bearer upstream-token", payload)]
    ledger = json.loads((tmp_path / "usage.jsonl").read_text())
    assert (ledger["path"], ledger["status"], ledger["usage"]) == ("/v1/responses", 200, usage)
