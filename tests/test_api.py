from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from support_agent.api import create_app
from support_agent.config import Settings
from tests.conftest import call


def client_for(service, api_key=None) -> TestClient:
    settings = Settings(_env_file=None, api_key=api_key)
    return TestClient(create_app(service=service, settings=settings))


def test_health(make_service):
    assert client_for(make_service([])).get("/health").json()["status"] == "ok"


def test_chat_round_trip(make_service):
    service = make_service(
        [call("get_order_status", order_id="ORD-1002"), AIMessage(content="ORD-1002 was delivered.")]
    )
    client = client_for(service)
    r = client.post("/v1/chat", json={"message": "status of ORD-1002?", "customer_id": "C-1001"})
    assert r.status_code == 200
    body = r.json()
    assert body["resolution"] == "automated" and body["tools_used"] == ["get_order_status"]

    history = client.get(f"/v1/sessions/{body['session_id']}").json()["messages"]
    assert history[-1] == {"role": "agent", "content": "ORD-1002 was delivered."}
    assert client.get("/v1/metrics").json()["total_interactions"] == 1


def test_ticket_lookup(make_service):
    client = client_for(make_service([]))
    body = client.post("/v1/chat", json={"message": "talk to a human please"}).json()
    ticket = client.get(f"/v1/tickets/{body['ticket_id']}").json()
    assert ticket["category"] == "human_request"
    assert client.get("/v1/tickets/TCK-NOPE").status_code == 404


def test_api_key_enforced(make_service):
    client = client_for(make_service([]), api_key="secret")
    assert client.get("/v1/metrics").status_code == 401
    assert client.get("/v1/metrics", headers={"X-API-Key": "secret"}).status_code == 200
    assert client.get("/health").status_code == 200


def test_input_validation(make_service):
    client = client_for(make_service([]))
    assert client.post("/v1/chat", json={"message": ""}).status_code == 422
    assert client.post("/v1/chat", json={"message": "hi", "session_id": "../etc"}).status_code == 422


def test_demo_page_served(make_service):
    r = client_for(make_service([])).get("/")
    assert r.status_code == 200 and "AI Customer Support Agent" in r.text


def test_rate_limit_per_ip(make_service):
    settings = Settings(_env_file=None, rate_limit_per_hour=2)
    client = TestClient(create_app(service=make_service([]), settings=settings))
    ip = {"x-forwarded-for": "203.0.113.7"}
    codes = [
        client.post("/v1/chat", json={"message": "talk to a human"}, headers=ip).status_code for _ in range(3)
    ]
    assert codes == [200, 200, 429]
    other = {"x-forwarded-for": "198.51.100.1"}
    assert client.post("/v1/chat", json={"message": "talk to a human"}, headers=other).status_code == 200


def test_demo_endpoints(make_service):
    service = make_service([call("cancel_order", order_id="ORD-1003"), AIMessage(content="Cancelled.")])
    client = TestClient(create_app(service=service, settings=Settings(_env_file=None, demo_mode=True)))
    customers = client.get("/v1/demo/customers").json()
    assert customers[0]["customer_id"] == "C-1001" and len(customers[0]["orders"]) == 3

    client.post("/v1/chat", json={"message": "cancel ORD-1003", "customer_id": "C-1001"})
    assert service.repo.get_order("ORD-1003").status == "cancelled"
    assert client.post("/v1/demo/reset").json()["status"] == "reset"
    assert service.repo.get_order("ORD-1003").status == "processing"


def test_demo_endpoints_hidden_by_default(make_service):
    assert client_for(make_service([])).get("/v1/demo/customers").status_code == 404


def test_missing_llm_key_returns_clear_503():
    settings = Settings(_env_file=None, llm_provider="gemini", gemini_api_key=None, demo_mode=True)
    client = TestClient(create_app(settings=settings))
    assert client.get("/health").status_code == 200
    r = client.post("/v1/chat", json={"message": "hi"})
    assert r.status_code == 503 and "GEMINI_API_KEY" in r.json()["detail"]


def test_public_config_has_no_secrets(make_service):
    settings = Settings(
        _env_file=None, llm_provider="gemini", gemini_api_key="secret-key", company_name="Shop"
    )
    body = TestClient(create_app(service=make_service([]), settings=settings)).get("/v1/config").json()
    assert body["company_name"] == "Shop" and body["model"] == settings.gemini_model
    assert "secret-key" not in str(body)
