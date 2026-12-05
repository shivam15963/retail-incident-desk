import time

import pytest

from backend.generation import GenerationProcess


def fake_model(channel):
    with channel:
        while True:
            try:
                query, options = channel.recv()
            except EOFError:
                return
            if query == "stall":
                time.sleep(30)
            channel.send((True, [option["id"] for option in reversed(options)]))


def test_timeout_kills_only_model_process_and_next_request_recovers():
    model = GenerationProcess(target=fake_model)
    options = [{"id": "1"}, {"id": "2"}]
    try:
        assert model.request("warm", options, timeout=8) == ["2", "1"]
        with pytest.raises(TimeoutError):
            model.request("stall", options, timeout=0.25)
        assert model.process is None
        assert model.request("after timeout", options, timeout=8) == ["2", "1"]
    finally:
        model.close()
