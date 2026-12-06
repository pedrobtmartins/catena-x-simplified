"""The Block Notification API endpoints partners call through our EDC, and the assets that
offer them."""

from __future__ import annotations

import json

import pytest
import scenario
from block_payloads import UNKNOWN_PART, block_entry, receive_body, update_body
from fakes import FakeReader, FakeRegistry
from fastapi.testclient import TestClient

from catenax_simplified.api import create_app
from catenax_simplified.config import Settings
from catenax_simplified.dataspace.notification_assets import (
    NotificationAssetPublisher,
    block_notification_assets,
    notification_assets,
)
from catenax_simplified.wiring import build_asset_publisher

API_KEY = "s3cret"
M1 = "5c0e1a2b-3d4f-4a5b-8c6d-7e8f9a0b1c01"
M2 = "5c0e1a2b-3d4f-4a5b-8c6d-7e8f9a0b1c02"
M3 = "5c0e1a2b-3d4f-4a5b-8c6d-7e8f9a0b1c03"


@pytest.fixture
def client():
    settings = Settings(
        own_bpnl=scenario.TIER1,
        database_url="sqlite:///:memory:",
        notification_api_key=API_KEY,
        block_notifications=True,
    )
    app = create_app(
        settings, registry=FakeRegistry(scenario.shells()), reader=FakeReader(scenario.payloads())
    )
    with TestClient(app) as test_client:
        yield test_client


def _post(client, operation: str, body, key: str = API_KEY):
    return client.post(
        f"/api/blocknotifications/{operation}", json=body, headers={"X-Api-Key": key}
    )


def test_receive_answers_as_the_api_defines(client):
    body = receive_body(M1, [block_entry(scenario.CELL_1), block_entry(UNKNOWN_PART)])
    assert _post(client, "receive", body, key="wrong").status_code == 401
    created = _post(client, "receive", body)
    assert (created.status_code, created.content) == (201, b"")  # unknown parts accepted
    assert _post(client, "receive", body).status_code == 405  # same messageId

    malformed = json.loads(json.dumps(body))
    del malformed["content"]["problemId"]
    response = _post(client, "receive", malformed)
    assert response.status_code == 400
    assert "content.problemId" in response.json()["detail"]

    not_json = client.post(
        "/api/blocknotifications/receive",
        content=b"{not json",
        headers={"X-Api-Key": API_KEY, "Content-Type": "application/json"},
    )
    assert not_json.status_code == 400

    not_for_us = receive_body(M2, [block_entry(scenario.CELL_2)], receiver=scenario.OEM)
    assert _post(client, "receive", not_for_us).status_code == 422

    overlap = receive_body(M3, [block_entry(scenario.CELL_1)])
    response = _post(client, "receive", overlap)
    assert response.status_code == 422
    assert scenario.CELL_1 in response.json()["detail"]


def test_update_answers_201_and_422_naming_the_parts(client):
    _post(client, "receive", receive_body(M1, [block_entry(scenario.CELL_1)]))
    refused = _post(
        client,
        "update",
        update_body(M2, [(scenario.CELL_1, "PART_BLOCKED"), (UNKNOWN_PART, "CANCELED")]),
    )
    assert refused.status_code == 422
    detail = refused.json()["detail"]
    assert scenario.CELL_1 in detail and UNKNOWN_PART in detail

    accepted = _post(client, "update", update_body(M3, [(scenario.CELL_1, "CANCELED")]))
    assert (accepted.status_code, accepted.content) == (201, b"")
    repeated = _post(client, "update", update_body(M3, [(scenario.CELL_1, "CANCELED")]))
    assert repeated.status_code == 405


def test_block_notifications_do_not_show_in_the_quality_inbox(client):
    received = _post(client, "receive", receive_body(M1, [block_entry(scenario.CELL_1)]))
    assert received.status_code == 201
    assert client.get("/api/notifications").json()["total"] == 0
    assert client.get("/api/notifications/summary").json()["inbound_open"] == 0


# -- assets ----------------------------------------------------------------------------------


class _Response:
    status_code = 200
    text = ""


class _Controller:
    def __init__(self):
        self.created: list[dict] = []
        self.endpoint_url = "/v3/x"

    def create(self, obj):
        self.created.append(json.loads(obj.to_data()))
        return _Response()


class _Provider:
    def __init__(self):
        self.assets, self.policies, self.contract_definitions = (
            _Controller(),
            _Controller(),
            _Controller(),
        )


def test_block_notification_assets():
    assets = block_notification_assets("http://app:8000/", "cxs")
    assert [(a.asset_id, a.dct_type, a.version, a.url) for a in assets] == [
        (
            "cxs-receive-block-2.0.0",
            "https://w3id.org/catenax/taxonomy#ReceiveBlockNotification",
            "2.0.0",
            "http://app:8000/api/blocknotifications/receive",
        ),
        (
            "cxs-update-block-2.0.0",
            "https://w3id.org/catenax/taxonomy#UpdateBlockNotification",
            "2.0.0",
            "http://app:8000/api/blocknotifications/update",
        ),
    ]


def test_the_block_assets_are_published_with_the_quality_notifications_policy():
    provider = _Provider()
    ids = NotificationAssetPublisher(
        provider, "http://app:8000", prefix="cxs", block_notifications=True
    ).publish()
    quality = [a.asset_id for a in notification_assets("http://app:8000", "cxs")]
    assert ids == [*quality, "cxs-receive-block-2.0.0", "cxs-update-block-2.0.0"]

    assets = {a["@id"]: a for a in provider.assets.created}
    block = assets["cxs-update-block-2.0.0"]
    assert block["properties"] == {
        "dct:type": {"@id": "https://w3id.org/catenax/taxonomy#UpdateBlockNotification"},
        "cx-common:version": "2.0.0",
    }
    assert block["dataAddress"]["baseUrl"] == "http://app:8000/api/blocknotifications/update"

    contracts = {c["@id"]: c for c in provider.contract_definitions.created}
    for asset_id in ("cxs-receive-block-2.0.0", "cxs-update-block-2.0.0"):
        contract = contracts[f"{asset_id}-contract"]
        assert (contract["accessPolicyId"], contract["contractPolicyId"]) == (
            "cxs-access",
            "cxs-usage",
        )
    usage = next(p for p in provider.policies.created if p["@id"] == "cxs-usage")
    purpose = next(
        c
        for c in usage["policy"]["permission"][0]["constraint"]["and"]
        if c["leftOperand"] == "UsagePurpose"
    )
    assert purpose["rightOperand"] == ["cx.core.qualityNotifications:1"]


def _published(**settings) -> list[str]:
    publisher = build_asset_publisher(
        Settings(
            own_bpnl=scenario.TIER1,
            database_url="sqlite:///:memory:",
            edc_management_url="https://edc.tier1.example/management",
            edc_api_key="key",
            notification_base_url="http://app:8000",
            **settings,
        )
    )
    publisher._provider = _Provider()
    return publisher.publish()


def test_the_app_publishes_the_block_assets_only_when_block_notifications_are_on():
    ids = _published(block_notifications=True)
    assert len(ids) == 10
    assert {"cxs-qualitynotification-receive-block-2.0.0"} < set(ids)
    assert not [i for i in _published() if "block" in i]  # off by default


def test_block_notifications_are_off_by_default():
    settings = Settings(
        own_bpnl=scenario.TIER1, database_url="sqlite:///:memory:", notification_api_key=API_KEY
    )
    assert settings.block_notifications is False
    app = create_app(
        settings, registry=FakeRegistry(scenario.shells()), reader=FakeReader(scenario.payloads())
    )
    with TestClient(app) as off:
        # Partners get no 201 for a block nobody would see.
        body = receive_body(M1, [block_entry(scenario.CELL_1)])
        assert _post(off, "receive", body).status_code == 404
        update = update_body(M2, [(scenario.CELL_1, "CANCELED")])
        assert _post(off, "update", update).status_code == 404
        # The app's own API says why.
        response = off.post("/api/blocks/plan", json={"parts": [scenario.MODULE_A]})
        assert response.status_code == 503
        assert "CXS_BLOCK_NOTIFICATIONS" in response.json()["detail"]
        assert off.get("/api/blocks/1").status_code == 503
