"""Compare complete retained observations before deciding what fits in an answer."""

from magi.memory.hybrid_retrieval.recorded_value import check_measurements, recorded_value


def test_a_prefix_cannot_certify_a_recorded_reading():
    meter = recorded_value("上次记录的工作室电表读数是多少？")
    assert meter is not None
    label = "工作室电表读数是 "
    prefix = "风" * (4096 - len(label) - 3) + "。"
    assert meter.readings(prefix + label + "76543。") == {("工作室", "76543")}
    assert not meter.readings(label + "76543，" + " " * 4100 + "已作废。")
    assert meter.readings(label + "76543。" + prefix + label + "987。") == {("工作室", "76543"), ("工作室", "987")}


def test_measurement_conflict_after_a_long_intro_still_excludes_the_source():
    trace = {"recall_shape": {"operation": "latest_observation"}}
    wrong = {"content": "Maintenance entry. " * 230 + "东关站的水温是九度。"}
    correct = {"content": "东关站的气温是十度。"}
    events = [wrong, correct]
    assert check_measurements("东关站上次的气温？", events, events, trace) == [correct]
