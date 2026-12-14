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
