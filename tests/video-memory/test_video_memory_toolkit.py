"""Time queries select the requested window and reject invalid input without fallback."""

import json
from unittest.mock import Mock

import pytest

from qwen_mm_plugins_video_memory import loader
from qwen_mm_plugins_video_memory.embeddings import ZvecEmbeddingIndex, save_retrieval_index
from qwen_mm_plugins_video_memory.loader import load_toolkit
from qwen_mm_plugins_video_memory.schema import HierarchicalGraphMemory, MacroEvent
from qwen_mm_plugins_video_memory.time_system import DefaultTimeSystem
from qwen_mm_plugins_video_memory.toolkit import MemoryToolkit
from qwen_mm_plugins_video_memory.tools.search_by_time import SearchByTimeArgs


@pytest.fixture
def toolkit():
    return MemoryToolkit(
        HierarchicalGraphMemory(
            macro_events=[
                MacroEvent("opening", "Opening", [0, 60]),
                MacroEvent("middle", "Middle", [1800, 1860]),
                MacroEvent("ending", "Ending", [5400, 5460]),
            ]
        )
    )


@pytest.mark.parametrize(
    "arguments,expected",
    [
        ({}, ["opening"]),
        ({"start_sec": 1800, "end_sec": 1920}, ["middle"]),
        ({"start_time": "00:30:00", "end_time": "00:32:00"}, ["middle"]),
        ({"start_time": " 00:30:00 ", "end_sec": 1920}, ["middle"]),
        ({"start_sec": 1800, "end_time": "00:32:00"}, ["middle"]),
        ({"start_sec": 0, "end_sec": 60, "start_time": "00:30:00", "end_time": "00:32:00"}, ["middle"]),
        ({"start_sec": 1860, "end_sec": 1860}, ["middle"]),
        ({"start_time": "01:30:00", "end_time": "01:31:00"}, ["ending"]),
    ],
)
def test_time_queries_select_the_requested_window(toolkit, arguments, expected):
    result = json.loads(toolkit.search_by_time(**arguments))
    assert [event["macro_id"] for event in result] == expected


@pytest.mark.parametrize(
    "field,value",
    [
        ("start_time", ""),
        ("end_time", "30:00"),
        ("start_time", "prefix00:30:00"),
        ("end_time", "00:30:00suffix"),
        ("start_time", "00:60:00"),
        ("end_time", "00:30:60"),
    ],
)
def test_invalid_time_strings_do_not_fall_back(toolkit, value, field):
    with pytest.raises(ValueError, match=field):
        toolkit.search_by_time(**{field: value})


@pytest.mark.parametrize("field,value", [("start_sec", -1), ("end_sec", float("nan"))])
def test_invalid_seconds_fail_schema_and_direct_queries(toolkit, value, field):
    with pytest.raises(ValueError, match=field):
        SearchByTimeArgs(**{field: value})
    with pytest.raises(ValueError, match=field):
        toolkit.search_by_time(**{field: value})


@pytest.mark.parametrize("arguments", [{"start_sec": 601}, {"start_time": "00:30:00", "end_time": "00:29:00"}])
def test_reversed_window_fails(toolkit, arguments):
    with pytest.raises(ValueError, match="at or after"):
        toolkit.search_by_time(**arguments)


@pytest.mark.parametrize("timestamp", ["DAY2 10:44:25", "day2_10:44:25", "  day2   10:44:25  "])
def test_egolife_query_uses_loaded_day_offsets(tmp_path, timestamp):
    memory = HierarchicalGraphMemory(
        macro_events=[MacroEvent(f"DAY{day}_A1_JAKE_clip", f"Day {day}", [0, 60]) for day in (1, 2)]
    )
    memory.save(str(tmp_path / "graph_memory.json"))
    toolkit = load_toolkit(str(tmp_path))
    result = json.loads(toolkit.search_by_time(start_time=timestamp, end_time="DAY2 10:45:25"))
    assert [event["macro_id"] for event in result] == ["DAY2_A1_JAKE_clip"]
    assert json.loads(toolkit.search_by_time(start_sec=138665, end_sec=138725)) == result


@pytest.mark.parametrize(
    "timestamp",
    ["DAY0 00:00:00", "DAY1 24:00:00", "DAY1 12:60:00", "DAY1 12:00:00x"],
)
def test_egolife_rejects_invalid_clock_times(timestamp):
    toolkit = MemoryToolkit(HierarchicalGraphMemory(), egolife_mode=True)
    with pytest.raises(ValueError, match="start_time"):
        toolkit.search_by_time(start_time=timestamp, end_time="DAY2 00:00:00")


def test_normal_videos_can_exceed_twenty_four_hours():
    assert DefaultTimeSystem().str_to_sec("100:00:01") == 360001


@pytest.mark.parametrize(
    "earlier,later",
    [
        ([12.5, 14], ["00:01:00", "00:01:02"]),
        (["2:00:00", "2:00:02"], ["10:00:00", "10:00:02"]),
        (["99:00:00", "99:00:02"], ["100:00:00", "100:00:02"]),
    ],
)
def test_enumerate_events_sorts_loaded_ranges_by_elapsed_time(tmp_path, earlier, later):
    macros = [
        {"node_id": "late", "subevent_ids": ["jump"], "time_range": later},
        {"node_id": "early", "subevent_ids": ["jump"], "time_range": earlier},
    ]
    (tmp_path / "graph_memory.json").write_text(
        json.dumps({"root_event": {}, "macro_events": macros}), encoding="utf-8"
    )
    toolkit = load_toolkit(str(tmp_path))
    toolkit.index = Mock()
    toolkit.index.search.return_value = [{"node_id": "jump", "macro_id": macro["node_id"]} for macro in macros]

    matches = json.loads(toolkit.enumerate_events("jump"))["matches"]

    assert [match["macro_id"] for match in matches] == ["early", "late"]
    assert matches[1]["time_range"] == f"{later[0]}-{later[1]}"


def test_zvec_cache_stamp_uses_atomic_directory_generation_without_tree_walk(tmp_path, monkeypatch):
    path = tmp_path / "embeddings.zvec"
    path.mkdir()
    (path / "segment").write_bytes(b"first")

    def unexpected_walk(*_args):
        raise AssertionError("must not walk")

    monkeypatch.setattr(loader.os, "walk", unexpected_walk)

    first = loader._path_stamp(str(path))
    replacement = tmp_path / "replacement"
    replacement.mkdir()
    (replacement / "segment").write_bytes(b"second")
    previous = tmp_path / "previous"
    path.replace(previous)
    replacement.replace(path)
    second = loader._path_stamp(str(path))

    assert first != second


def test_loader_auto_detects_persistent_zvec_index(tmp_path, monkeypatch):
    pytest.importorskip("zvec")
    np = pytest.importorskip("numpy")
    memory = HierarchicalGraphMemory(macro_events=[MacroEvent("opening", "Opening", [0, 60])])
    memory.save(str(tmp_path / "graph_memory.json"))
    save_retrieval_index(
        str(tmp_path),
        "zvec",
        [{"node_id": "evt:1", "node_type": "event", "macro_id": "opening", "text": "orange cat jumps"}],
        np.asarray([[1.0, 0.0]], dtype=np.float32),
    )
    monkeypatch.setattr(ZvecEmbeddingIndex, "check_dimension_compatibility", lambda _self: None)

    loaded = load_toolkit(str(tmp_path))
    try:
        assert isinstance(loaded.index, ZvecEmbeddingIndex)
        loaded.index._dense_disabled = True
        result = json.loads(loaded.search_nodes("orange"))
        assert result["results"][0]["parent_macro"]["macro_id"] == "opening"
    finally:
        loaded.index.close()
