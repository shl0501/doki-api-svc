"""Guard the catalog check used by the one-time web call activation."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest


ACTIVATION_SCRIPT = Path(__file__).resolve().parents[1] / "scripts/activate_web_calls.py"
spec = spec_from_file_location("web_call_activation", ACTIVATION_SCRIPT)
assert spec and spec.loader
activation = module_from_spec(spec)
spec.loader.exec_module(activation)

CHARACTER_UID = "11111111-1111-4111-8111-111111111111"
STAGE_UID = "22222222-2222-4222-8222-222222222222"


class Response:
    def __init__(self, chapter_uid=STAGE_UID, ready=True):
        self.chapter_uid = chapter_uid
        self.ready = ready

    def raise_for_status(self):
        pass

    def json(self):
        return {
            "characterUid": CHARACTER_UID,
            "availableLocales": ["ko"],
            "chapters": [
                {"number": 1, "chapterUid": self.chapter_uid, "kernelReady": self.ready}
            ],
        }


def test_published_stage_is_accepted(monkeypatch):
    requests = []

    def get(*args, **kwargs):
        requests.append((args, kwargs))
        return Response()

    monkeypatch.setattr(activation.httpx, "get", get)
    activation._check_catalog("http://chat", CHARACTER_UID, [(1, STAGE_UID)], "secret")
    assert requests[0][1]["headers"] == {
        "X-User-Id": "api-svc-web-call-activation",
        "X-RQC-Internal-Token": "secret",
    }


@pytest.mark.parametrize("response", [Response(ready=False), Response(chapter_uid=CHARACTER_UID)])
def test_unready_or_wrong_stage_blocks_activation(monkeypatch, response):
    monkeypatch.setattr(activation.httpx, "get", lambda *_args, **_kwargs: response)
    with pytest.raises(RuntimeError, match="not published/ready"):
        activation._check_catalog("http://chat", CHARACTER_UID, [(1, STAGE_UID)], "secret")
