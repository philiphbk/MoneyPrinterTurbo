"""Failures must name their cause early, and abandoned jobs must end."""

import time
from types import SimpleNamespace

import pytest

from app.config import config
from app.controllers.manager import redis_manager
from app.controllers.v1 import video as controller
from app.models import const
from app.models.schema import VideoParams
from app.services import llm, state as sm, task as tm


@pytest.fixture
def memory_state(monkeypatch):
    state = sm.MemoryState()
    monkeypatch.setattr(sm, "state", state)
    return state


@pytest.mark.parametrize("source", ["pexels", "pixabay", "coverr"])
def test_missing_stock_key_fails_before_the_script(memory_state, monkeypatch, source):
    monkeypatch.setitem(config.app, f"{source}_api_keys", [])
    monkeypatch.setattr(tm, "generate_script", lambda *_: pytest.fail("script was generated"))
    result = tm.start("task", VideoParams(video_subject="sea", video_source=source))
    assert result["failed_stage"] == "preflight"
    assert f"{source}_api_keys" in result["error"]


@pytest.mark.parametrize("failure", [str, llm._NonRetryableLLMFailure])
def test_script_failure_names_the_provider_error(memory_state, monkeypatch, failure):
    monkeypatch.setattr(llm, "_generate_response", lambda **_: failure("Error: 401 bad key"))
    result = tm.start("task", VideoParams(video_subject="sea"), stop_at="script")
    assert result["error"] == "failed to generate video script: 401 bad key"


def test_terms_failure_names_the_provider_error(memory_state, monkeypatch):
    monkeypatch.setattr(llm, "_generate_response", lambda *_, **__: "Error: 401 bad key")
    result = tm.start(
        "task", VideoParams(video_subject="sea", video_script="The sea."), stop_at="terms"
    )
    assert result["error"] == "failed to generate video search terms: 401 bad key"


def _publishing(**fields):
    return {
        "task_id": "task", "state": const.TASK_STATE_COMPLETE,
        "cross_post_state": const.CROSS_POST_STATE_PROCESSING,
        "cross_post_owner": "replaced-container:1:gone", **fields,
    }


@pytest.mark.parametrize(
    "fields,abandoned",
    [
        ({"cross_post_heartbeat": 0}, False),
        ({"cross_post_heartbeat": -tm._CROSS_POST_LEASE_SECONDS - 5}, True),
        ({"generation_finished_at": -3600}, False),
        ({"generation_finished_at": -tm._CROSS_POST_LEGACY_LEASE_SECONDS - 5}, True),
        ({}, False),
    ],
)
def test_abandoned_cross_post_is_recovered(memory_state, fields, abandoned):
    now = time.time()
    task = _publishing(**{key: now + offset for key, offset in fields.items()})
    memory_state._tasks["task"] = task
    assert tm.is_task_busy(task) is not abandoned
    assert tm.recover_interrupted_cross_posts() == int(abandoned)
    expected = const.CROSS_POST_STATE_FAILED if abandoned else const.CROSS_POST_STATE_PROCESSING
    assert memory_state.get_task("task")["cross_post_state"] == expected


def test_running_cross_post_is_kept_and_renewed(memory_state, monkeypatch):
    memory_state._tasks["task"] = _publishing(cross_post_heartbeat=1.0)
    monkeypatch.setattr(tm, "_CROSS_POST_HEARTBEAT_SECONDS", 0.01)
    monkeypatch.setattr(tm, "_cross_post_futures", {})
    monkeypatch.setattr(tm, "_cross_post_heartbeat_running", False)
    future = tm.Future()
    tm._register_cross_post_future("task", future)
    try:
        assert tm.is_task_busy(memory_state.get_task("task"))
        deadline = time.time() + 5
        while memory_state.get_task("task")["cross_post_heartbeat"] == 1.0:
            assert time.time() < deadline, "heartbeat was not renewed"
            time.sleep(0.01)
    finally:
        tm._unregister_cross_post_future("task", future)
    deadline = time.time() + 5
    while tm._cross_post_heartbeat_running:
        assert time.time() < deadline, "heartbeat thread did not stop"
        time.sleep(0.01)


def test_materials_do_not_expose_server_paths(tmp_path):
    root = tmp_path / "tasks"
    local = root / "task" / "clip.mp4"
    local.parent.mkdir(parents=True)
    local.write_bytes(b"x")
    task = {"materials": [str(local), str(tmp_path / "cache" / "vid.mp4"), "C:\\cache\\win.mp4"],
            "cross_post_heartbeat": 1.0}
    response = controller._task_response_data(task, "", str(root), "request")
    assert response == {"materials": ["/tasks/task/clip.mp4", "vid.mp4", "win.mp4"]}


def test_paused_queue_does_not_spin():
    manager = SimpleNamespace(max_concurrent_tasks=0, queue_size=lambda: 1)
    delay = redis_manager.RedisTaskManager._next_queue_dispatch_delay(manager)
    assert delay == redis_manager._QUEUE_DISPATCH_RETRY_SECONDS
