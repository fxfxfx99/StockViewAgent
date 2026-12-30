from types import SimpleNamespace
from uuid import uuid4
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.deps.auth import require_admin
from app.routers.knowledge_cache import router
from app.services import research_quality as quality, prompt_registry


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=1)
    monkeypatch.setattr(quality.dispatch, "_credentials", lambda uid: {"model": "test", "key": "fake-private"})
    with TestClient(app) as test:
        yield test


def test_quality_cases_grade_miss_false_positive_invalid():
    fixtures = list(quality.fixtures())
    row = {"stock_code":"600001.SS", "stock_name":"澄岭设备","relevance_score":95,
           "relevance_type":"direct","information_value":True,"reason":"主体明确并且包含新增事实。"}
    output = json.dumps([row])
    assert quality.grade(fixtures[0], output) == "passed"
    assert quality.grade(fixtures[-1], output) == "false_positive"
    assert quality.grade(fixtures[0], json.dumps([dict(row, information_value=False)])) == "miss"
    assert quality.grade(fixtures[0], "{") == "invalid"
    assert quality.grade(fixtures[1], output) == "invalid"


def test_evaluation_preserves_prompt_meters_cost_and_limits(client, monkeypatch):
    url = "/api/data-center/knowledge/quality"
    before = prompt_registry.snapshot_prompts()
    data = client.get(url).json()
    assert data["configured"] and len(data["cases"]) == 6
    exported = client.get(url + "/promptfoo")
    assert len(exported.json()["tests"]) == 6 and "fake-private" not in exported.text
    async def mock(uid, credentials, system, context, reserve, validate, usage, **options):
        assert "合成样本" in context["news"]["source"]
        reserve()
        usage.update(prompt_tokens=100,completion_tokens=10,total_tokens=110)
        return "passed"
    monkeypatch.setattr(quality.dispatch,"request_model",mock)
    body = dict(id=str(uuid4()),draft="候选提示词",expected_version=data["version"],input_rate=2,output_rate=5)
    first = client.post(url,json=body).json()
    assert first["counts"] == {"passed":6} and first["cost"] == .0015 and first["tokens"] == 660
    assert client.post(url,json=body).status_code == 409
    for i in range(3):
        assert client.post(url,json=dict(body,id=str(uuid4()))).status_code == 200
    assert client.post(url,json=dict(body,id=str(uuid4()))).status_code == 409
    assert prompt_registry.snapshot_prompts() == before
    assert client.get(url).json()["used"] == 24
    client.app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=2)
    assert client.get(url).json()["runs"] == []


def test_failed_request_not_retried_or_exposed(client,monkeypatch):
    async def mock(uid, credentials, system, context, reserve, validate, usage, **kw):
        reserve()
        raise quality.dispatch.EarningsError("failed","secret-do-not-display")
    monkeypatch.setattr(quality.dispatch,"request_model",mock)
    url = "/api/data-center/knowledge/quality"
    version = client.get(url).json()["version"]
    result = client.post(url,json={"id":str(uuid4()),"expected_version":version})
    assert result.json()["status"] == "failed" and "secret-do-not-display" not in result.text
    assert client.get(url).json()["used"] == 1


def test_current_news_citation_is_validated_against_exact_source():
    case = list(quality.fixtures())[1]
    evidence = {"source_id": "N0", "quote": "签署 2 亿元轨道交通设备供货合同"}
    text = case["payload"]["news"]["content"]
    row = dict(stock_code="600001.SS", sentiment="neutral", impact_direction="neutral",
               impact_strength=45, time_horizon="long_term", confidence=70, reasoning=text,
               event_summary=text, event_type="order", expectation_gap=text, confidence_reason=text,
               impact_channels=[text, "需在满足交付条件后才能确认收入"], evidence=[evidence])
    for field in ("realization_conditions", "counter_arguments", "watch_points", "invalidation_conditions",
                  "key_factors", "risk_points", "facts", "inferences", "uncertainties"):
        row[field] = [text]
    assert quality.grade(case, json.dumps([row])) == "passed"
    evidence["quote"] = "签署 20 亿元轨道交通设备供货合同"
    assert quality.grade(case, json.dumps([row])) == "invalid"


def test_stale_config_and_missing_credentials_dont_charge(client, monkeypatch):
    url = "/api/data-center/knowledge/quality"
    version = client.get(url).json()["version"]
    assert client.post(url, json={"id": str(uuid4()), "expected_version": "stale"}).status_code == 409
    def missing(uid):
        raise quality.dispatch.EarningsError("configuration_required", "请先配置当前账户的大模型接口")
    monkeypatch.setattr(quality.dispatch, "_credentials", missing)
    assert client.post(url, json={"id": str(uuid4()), "expected_version": version}).status_code == 409
    assert client.get(url).json()["used"] == 0
