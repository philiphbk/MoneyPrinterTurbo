"""Every paid source needs the user's consent on the API and on the CLI."""

import pytest
from fastapi.testclient import TestClient

import cli
from app import asgi
from app.config import config
from app.controllers.v1 import video as controller
from app.models.schema import AudioRequest, SubtitleRequest, TaskVideoRequest
from app.providers.material.registry import MATERIAL_PROVIDER_REGISTRY

PAID = [spec for spec in MATERIAL_PROVIDER_REGISTRY if spec.charge_confirmation]
SOURCES = [spec.provider_id for spec in PAID]
KLING_IMAGE = next(
    model for model in controller.useapi.IMAGE_MODELS
    if controller.useapi.image_spends_credits(model)
)


@pytest.fixture
def submitted(monkeypatch):
    tasks = []
    monkeypatch.setattr(
        controller.task_manager, "add_task", lambda func, **kwargs: tasks.append(kwargs)
    )
    monkeypatch.setitem(config.app, "api_key", "")
    monkeypatch.setitem(config.app, "useapi_image_model", KLING_IMAGE)
    yield tasks
    for task in tasks:
        controller.sm.state.delete_task(task["task_id"])


def _post(path="videos", **body):
    return TestClient(asgi.app).post(f"/api/v1/{path}", json=body)


def _video(**body):
    return _post(
        video_subject="sea", video_script="The sea.", subtitle_enabled=False, bgm_type="", **body
    )


@pytest.mark.parametrize("spec", PAID, ids=SOURCES)
def test_api_requires_confirmation(submitted, spec):
    refused = _video(video_source=spec.provider_id)
    assert refused.status_code == 400
    assert spec.charge_confirmation in refused.json()["message"]
    assert submitted == []

    assert _video(video_source=spec.provider_id, **{spec.charge_confirmation: True}).status_code == 200
    assert len(submitted) == 1
    assert spec.charge_confirmation not in submitted[0]["params"].model_dump()


@pytest.mark.parametrize("spec", PAID, ids=SOURCES)
def test_cli_requires_the_same_confirmation(submitted, spec, capsys):
    arguments = ["--video-subject", "sea", "--video-source", spec.provider_id]
    flag = "--" + spec.charge_confirmation.replace("_", "-")
    with pytest.raises(SystemExit):
        cli.parse_args(arguments)
    assert flag in capsys.readouterr().err
    assert getattr(cli.parse_args([*arguments, flag]), spec.charge_confirmation) is True


def test_every_ai_video_source_declares_its_charge():
    # LoomLoom is only reachable with a confirmed quote from the WebUI.
    undeclared = {
        spec.provider_id for spec in MATERIAL_PROVIDER_REGISTRY
        if spec.group == "ai_video" and not spec.charge_confirmation
    }
    assert undeclared == {"loomloom"}


@pytest.mark.parametrize("path", ["videos", "audio", "subtitle"])
def test_paid_useapi_voice_requires_confirmation(submitted, monkeypatch, path):
    monkeypatch.setattr(
        controller.useapi_audio_billing, "voice_provider", lambda name: "useapi-minimax"
    )
    body = {"video_script": "The sea.", "voice_name": "paid"}
    if path == "videos":
        body.update(video_subject="sea", video_source="local", subtitle_enabled=False)
    refused = _post(path, **body)
    assert refused.status_code == 400
    assert "confirm_useapi_charge" in refused.json()["message"]
    assert submitted == []
    assert _post(path, **body, confirm_useapi_charge=True).status_code == 200


def test_paid_useapi_music_requires_confirmation(submitted, monkeypatch):
    monkeypatch.setattr(
        controller.useapi_audio_billing, "music_requires_confirmation", lambda settings=None: True
    )
    body = dict(
        video_subject="sea", video_script="The sea.", video_source="local",
        subtitle_enabled=False, bgm_type="useapi",
    )
    assert _post(**body).status_code == 400
    assert _post(**body, confirm_useapi_charge=True).status_code == 200


@pytest.mark.parametrize("model", [TaskVideoRequest, SubtitleRequest])
@pytest.mark.parametrize(
    "field,value",
    [("font_size", 501), ("stroke_width", 101), ("voice_rate", 11), ("video_script", "a" * 100_001)],
)
def test_oversized_request_is_rejected(model, field, value):
    body = {"video_subject": "sea", "video_script": "The sea.", field: value}
    with pytest.raises(ValueError):
        model(**body)


def test_oversized_audio_script_is_rejected():
    with pytest.raises(ValueError):
        AudioRequest(video_script="a" * 100_001)
