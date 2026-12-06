"""End to end: a block notification between two apps, each with its own database file.

Tier-1 (the supplier) blocks two of its modules at the OEM (the customer), with the demo data of
``devtools/mock_participant.py``. The apps run in development mode: Tier-1's and the OEM's real
``DirectNotificationSender`` post to the other app's Block Notification API, through an HTTP
session that checks every payload against the KIT's OpenAPI first. Everything is done through the
apps' own APIs, as the web app does; at the end each database is read on its own.

The flow: Tier-1 sends → the OEM agrees to block feedback and reports module 2 as PART_BLOCKED →
Tier-1 cancels module 4 → Tier-1 closes.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from block_payloads import assert_valid
from fakes import FakeReader, FakeRegistry
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from catenax_simplified.api import create_app
from catenax_simplified.config import Settings
from catenax_simplified.dataspace.direct import DirectNotificationSender
from catenax_simplified.storage import BlockMessageRow, BlockNotificationRow, BlockPartRow

HERE = Path(__file__).parent
_spec = importlib.util.spec_from_file_location(
    "mock_participant", HERE.parent / "devtools" / "mock_participant.py"
)
mock = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock)

TIER1, OEM = mock.TIER1, mock.OEM
M2, M4 = mock._module(2), mock._module(4)
API_KEY = "e2e-key"
ADDRESS = {TIER1: "http://tier1.local", OEM: "http://oem.local"}
SCHEMA = {"receive": "BlockNotificationReceive", "update": "BlockNotificationUpdate"}


class Network:
    """The HTTP both senders use: a POST to a partner app's address reaches that app, after
    its payload was checked against the OpenAPI. Records what went where."""

    def __init__(self):
        self.apps: dict[str, TestClient] = {}
        self.posted: list[tuple[str, str, dict]] = []  # (to, receive|update, body)

    def post(self, url, json, headers, timeout):  # noqa: A002 (requests' names)
        base, _, path = url.partition("/api/blocknotifications/")
        to = next(bpnl for bpnl, address in ADDRESS.items() if address == base)
        assert_valid(json, SCHEMA[path])
        self.posted.append((to, path, json))
        response = self.apps[to].post(f"/api/blocknotifications/{path}", json=json, headers=headers)
        return SimpleNamespace(
            ok=response.is_success, status_code=response.status_code, text=response.text
        )


def _app(own: str, participant: str, database: Path, network: Network) -> TestClient:
    shells, submodels = mock.build_dataset(participant)
    partner = OEM if own == TIER1 else TIER1
    app = create_app(
        Settings(
            own_bpnl=own,
            database_url=f"sqlite:///{database}",
            notification_api_key=API_KEY,
            block_notifications=True,
            dev_direct=True,
            partner_connectors={partner: ADDRESS[partner]},
        ),
        registry=FakeRegistry(shells),
        reader=FakeReader({f"{{base}}{path}": payload for path, payload in submodels.items()}),
        notification_sender=DirectNotificationSender(API_KEY, session=network),
    )
    return TestClient(app)


@pytest.fixture
def apps(tmp_path):
    network = Network()
    databases = {TIER1: tmp_path / "tier1.db", OEM: tmp_path / "oem.db"}
    with (
        _app(TIER1, "tier1", databases[TIER1], network) as tier1,
        _app(OEM, "oem", databases[OEM], network) as oem,
    ):
        network.apps = {TIER1: tier1, OEM: oem}
        for client in (tier1, oem):
            assert client.post("/api/sync", params={"wait": True}).status_code == 200
        yield tier1, oem, network, databases


def _ok(response, status: int = 200) -> dict:
    assert response.status_code == status, response.text
    return response.json()


def _state(client: TestClient, pk: int) -> tuple[str, dict[str, str]]:
    detail = _ok(client.get(f"/api/blocks/{pk}"))
    return detail["status"], {p["catenax_id"]: p["block_status"] for p in detail["parts"]}


def test_send_part_blocked_cancel_and_close_between_two_apps(apps):
    tier1, oem, network, databases = apps

    # 1. Tier-1 blocks modules 2 and 4 at the customer its data names.
    plan = _ok(tier1.post("/api/blocks/plan", json={"parts": [M2, M4]}))
    assert (plan["customer"], plan["problems"]) == (OEM, [])
    sent = _ok(
        tier1.post(
            "/api/blocks",
            json={
                "parts": [M2, M4],
                "problem_id": "OEM-QM-2026-0042",
                "problem_description": "Cell venting in modules of weeks 7 and 14.",
                "values": {
                    "manufacturingLocationId": "BPNA00000000T1A1",
                    "sizeOfProductionLot": {"quantityValue": 120, "itemUnit": "unit:piece"},
                    "deliveryNoteNumber": "LS-2026-004711",
                    "packageNumber": "PKG-2026-0001",
                    "deliveryPlace": "22610",
                    "deliveryDate": "2026-02-16",
                    "numberOfPartsPerDeliveryNote": {"quantityValue": 24, "itemUnit": "unit:piece"},
                    "numberOfPartsPerPackage": {"quantityValue": 4, "itemUnit": "unit:piece"},
                },
                "exceptions": {M4: {"packageNumber": "PKG-2026-0002"}},
                "send": True,
            },
        ),
        201,
    )
    assert (sent["status"], sent["api_version"]) == ("RECEIVED", "2.0.0")

    # The OEM has it in its inbox, new, both parts to block.
    assert _ok(oem.get("/api/blocks/summary")) == {
        "inbound_new": 1,
        "inbound_open": 1,
        "outbound_open": 0,
    }
    [item] = _ok(oem.get("/api/blocks", params={"direction": "inbound"}))["items"]
    received = item["id"]
    assert (item["partner_bpnl"], item["problem_id"], item["parts"]) == (
        TIER1,
        "OEM-QM-2026-0042",
        {"ACTIVE": 2},
    )
    detail = _ok(oem.get(f"/api/blocks/{received}"))
    assert detail["message_id"] == sent["message_id"]
    assert [p["allowed"] for p in detail["parts"]] == [["PART_BLOCKED", "CANCELED"]] * 2
    package = {
        p["catenax_id"]: p["data"]["periodAndVolumeLevelContainment"]["packageNumber"]
        for p in detail["parts"]
    }
    assert package == {M2: "PKG-2026-0001", M4: "PKG-2026-0002"}

    # 2. The OEM agreed with Tier-1 on block feedback and reports module 2 as blocked.
    assert _ok(oem.put(f"/api/partners/{TIER1}", json={"block_feedback_agreed": True}))[
        "block_feedback_agreed"
    ]
    _ok(
        oem.post(
            f"/api/blocks/{received}/update",
            json={"parts": {M2: "PART_BLOCKED"}, "reason": "Sorted out at line 3."},
        )
    )
    assert _state(oem, received) == ("ACKNOWLEDGED", {M2: "PART_BLOCKED", M4: "ACTIVE"})
    assert _state(tier1, sent["id"]) == ("ACKNOWLEDGED", {M2: "PART_BLOCKED", M4: "ACTIVE"})

    # 3. Tier-1 finds module 4 is fine and cancels its block.
    _ok(
        tier1.post(
            f"/api/blocks/{sent['id']}/update",
            json={"parts": {M4: "CANCELED"}, "reason": "Module 4 checked: cells fine."},
        )
    )
    assert _state(oem, received) == ("ACKNOWLEDGED", {M2: "PART_BLOCKED", M4: "CANCELED"})
    assert _state(tier1, sent["id"])[1] == {M2: "PART_BLOCKED", M4: "CANCELED"}

    # 4. Tier-1 closes it; nothing is left to do on either side.
    _ok(tier1.post(f"/api/blocks/{sent['id']}/update", json={"close": True}))
    assert _state(tier1, sent["id"]) == ("CLOSED", {M2: "PART_BLOCKED", M4: "CANCELED"})
    assert _state(oem, received) == ("CLOSED", {M2: "PART_BLOCKED", M4: "CANCELED"})
    for client, pk in ((tier1, sent["id"]), (oem, received)):
        detail = _ok(client.get(f"/api/blocks/{pk}"))
        assert detail["actions"] == []
        assert [p["allowed"] for p in detail["parts"]] == [[], []]
    assert _ok(oem.get("/api/blocks/summary"))["inbound_open"] == 0

    # What went over the wire: one receive, three updates, each valid (checked on the way).
    assert [(to, operation) for to, operation, _ in network.posted] == [
        (OEM, "receive"),
        (TIER1, "update"),
        (OEM, "update"),
        (OEM, "update"),
    ]
    reported = [body["content"]["notificationStatus"] for _, _, body in network.posted]
    assert reported == ["SENT", "ACKNOWLEDGED", "SENT", "CLOSED"]

    # Each database, read on its own, tells the same story from its side.
    sides = {}
    for bpnl, path in databases.items():
        engine = create_engine(f"sqlite:///{path}")
        with Session(engine) as session:
            [notification] = session.scalars(select(BlockNotificationRow)).all()
            parts = {
                p.catenax_id: (p.block_status, p.local_only)
                for p in session.scalars(select(BlockPartRow))
            }
            log = [
                (m.direction, m.operation, m.notification_status)
                for m in session.scalars(select(BlockMessageRow).order_by(BlockMessageRow.id))
            ]
        engine.dispose()
        sides[bpnl] = (notification, parts, log)

    tier1_row, tier1_parts, tier1_log = sides[TIER1]
    oem_row, oem_parts, oem_log = sides[OEM]
    assert (tier1_row.direction, tier1_row.partner_bpnl) == ("outbound", OEM)
    assert (oem_row.direction, oem_row.partner_bpnl) == ("inbound", TIER1)
    assert tier1_row.message_id == oem_row.message_id  # the first message names it on both sides
    assert tier1_row.problem_id == oem_row.problem_id == "OEM-QM-2026-0042"
    assert tier1_parts == oem_parts == {M2: ("PART_BLOCKED", False), M4: ("CANCELED", False)}
    assert tier1_log == [
        ("outbound", "receive", "SENT"),
        ("inbound", "update", "ACKNOWLEDGED"),
        ("outbound", "update", "SENT"),
        ("outbound", "update", "CLOSED"),
    ]
    # The OEM's log is the same messages, seen from the other side.
    flip = {"inbound": "outbound", "outbound": "inbound"}
    assert oem_log == [(flip[d], o, s) for d, o, s in tier1_log]
