"""Test the local OCR HTTP boundary without installing Paddle into the app."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from fastapi.testclient import TestClient
import pytest


@pytest.fixture
def service():
    filename = Path(__file__).parents[2] / "scripts" / "paddle_layout_service.py"
    spec = spec_from_file_location("paddle_layout_service", filename)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    with TestClient(module.app, base_url="http://127.0.0.1:17861") as client:
        yield module, client


@pytest.mark.parametrize("body", [
    {"fileType": 1, "file": "JVBERi0="},
    {"fileType": False, "file": "JVBERi0="},
    {"fileType": 0, "file": "https://example.org/not-a-local-file"},
    {"fileType": 0, "file": "dGV4dA=="},
    {"fileType": 0, "file": None},
    {},
])
def test_reject_invalid_pdf_before_starting_worker(service, body):
    module, client = service
    assert client.post("/layout-parsing", json=body).status_code == 400
    assert client.get("/health").json() == {
        "ready": True, "busy": False, "worker": False, "version": module.VERSION,
    }


def test_origin_host_request_size_and_single_worker(service, monkeypatch):
    module, client = service
    body = {"fileType": 0, "file": "JVBERi0="}
    assert client.post("/layout-parsing", json=body, headers={"Origin": "null"}).status_code == 403
    assert client.post("/layout-parsing", json=body, headers={"host": "example.org"}).status_code == 400
    assert client.post("/layout-parsing", content=b"{}").status_code == 403
    monkeypatch.setattr(module, "MAX_BODY", 5)
    assert client.post("/layout-parsing", json=body).status_code == 413
    module.app.state.busy = True
    assert client.post("/layout-parsing", json=body).status_code == 503
    assert client.get("/health").json()["busy"]
