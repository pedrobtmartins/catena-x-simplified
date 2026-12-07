"""Updates of block notifications in both directions, between two apps.

Tier-1 (the supplier, sender of the block notification) and the OEM (the customer, its receiver)
run side by side, with the demo data; a loopback plays both connectors. It checks every payload
against the KIT's OpenAPI and posts it to the other app's Block Notification API, as the
partner's EDC would. The same rules are checked when we send an update and when a partner sends
one to us.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path

import pytest
import responses
from block_payloads import assert_valid, update_body
from fakes import FakeReader, FakeRegistry
from fastapi.testclient import TestClient

from catenax_simplified.api import create_app
from catenax_simplified.config import Settings
from catenax_simplified.dataspace import DataspaceError
from catenax_simplified.dataspace.direct import DirectNotificationSender
from catenax_simplified.dataspace.edc import Partner
from catenax_simplified.dataspace.notifications import NotificationRejected
from catenax_simplified.storage import PartRow

HERE = Path(__file__).parent
_spec = importlib.util.spec_from_file_location(
    "mock_participant", HERE.parent / "devtools" / "mock_participant.py"
)
mock = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock)

TIER1, TIER2, OEM = mock.TIER1, mock.TIER2, mock.OEM
M2, M4 = mock._module(2), mock._module(4)
API_KEY = "s3cret"
PROBLEM = "OEM-QM-2026-0042"
_ids = count(1)


def mid() -> str:
    return f"7b9e1c2d-aaaa-4bbb-8ccc-{next(_ids):012d}"


class Loopback:
    """Both connectors: validates what one app sends and delivers it to the other's endpoint."""

    def __init__(self):
        self.apps: dict[str, TestClient] = {}
        self.sent: list[tuple[str, str, dict]] = []  # (to, receive|update, body)
        self.down = False

    def send(self, partner, asset_type, build, versions=("2.0.0",)):
        if self.down:
            raise DataspaceError(f"negotiation with {partner.bpnl} failed: timeout")
        body = build(versions[0])
        operation = "receive" if asset_type.endswith("#ReceiveBlockNotification") else "update"
        schema = "BlockNotificationReceive" if operation == "receive" else "BlockNotificationUpdate"
        assert_valid(body, schema)
        response = self.apps[partner.bpnl].post(
            f"/api/blocknotifications/{operation}", json=body, headers={"X-Api-Key": API_KEY}
        )
        if not response.is_success:
            raise NotificationRejected(partner.bpnl, response.status_code, response.text)
        self.sent.append((partner.bpnl, operation, body))
        return versions[0]

    def updates(self) -> list[dict]:
        return [body for _, operation, body in self.sent if operation == "update"]


def _app(loopback: Loopback, own: str, participant: str) -> TestClient:
    shells, submodels = mock.build_dataset(participant)
    payloads = {f"{{base}}{path}": payload for path, payload in submodels.items()}
    partner = OEM if own == TIER1 else TIER1
    app = create_app(
        Settings(
            own_bpnl=own,
            database_url="sqlite:///:memory:",
            notification_api_key=API_KEY,
            block_notifications=True,
            partner_connectors={partner: f"https://edc.{partner}.example/api/v1/dsp"},
        ),
        registry=FakeRegistry(shells),
        reader=FakeReader(payloads),
        notification_sender=loopback,
    )
    return TestClient(app)


@pytest.fixture
def net():
    """Tier-1 has sent the OEM a block notification about modules 2 and 4."""
    loopback = Loopback()
    with _app(loopback, TIER1, "tier1") as tier1, _app(loopback, OEM, "oem") as oem:
        loopback.apps = {TIER1: tier1, OEM: oem}
        for client in (tier1, oem):
            assert client.post("/api/sync", params={"wait": True}).status_code == 200
        values = {
            "manufacturingLocationId": "BPNA00000000T1A1",
            "sizeOfProductionLot": {"quantityValue": 120, "itemUnit": "unit:piece"},
            "deliveryNoteNumber": "LS-2026-004711",
            "packageNumber": "PKG-2026-0001",
            "deliveryPlace": "22610",
            "deliveryDate": "2026-02-16",
            "numberOfPartsPerDeliveryNote": {"quantityValue": 24, "itemUnit": "unit:piece"},
            "numberOfPartsPerPackage": {"quantityValue": 4, "itemUnit": "unit:piece"},
        }
        sent = tier1.post(
            "/api/blocks",
            json={
                "parts": [M2, M4],
                "problem_id": PROBLEM,
                "problem_description": "Cell venting in modules of week 7.",
                "values": values,
                "send": True,
            },
        ).json()
        assert sent["status"] == "RECEIVED", sent
        received = oem.get("/api/blocks/1").json()
        assert received["direction"] == "inbound"
        yield tier1, oem, loopback, sent["id"], received["id"]


def _update(client: TestClient, pk: int, parts=None, close=False, reason=None):
    return client.post(
        f"/api/blocks/{pk}/update", json={"parts": parts or {}, "close": close, "reason": reason}
    )


def _state(client: TestClient, pk: int) -> tuple[str, dict[str, tuple[str, bool]]]:
    detail = client.get(f"/api/blocks/{pk}").json()
    return detail["status"], {
        p["catenax_id"]: (p["block_status"], p["local_only"]) for p in detail["parts"]
    }


def _agree_feedback(oem: TestClient) -> None:
    """The OEM agreed with Tier-1 to tell it when parts are blocked."""
    response = oem.put(f"/api/partners/{TIER1}", json={"block_feedback_agreed": True})
    assert response.json()["block_feedback_agreed"] is True


def _refused(response, *fragments: str) -> list[str]:
    assert response.status_code == 422, response.text
    problems = response.json()["detail"]["problems"]
    for fragment in fragments:
        assert any(fragment in p for p in problems), (fragment, problems)
    return problems


# -- the receiver blocks parts ---------------------------------------------------------------


def test_part_blocked_stays_here_without_the_feedback_agreement(net):
    tier1, oem, loopback, sent, received = net
    assert oem.get("/api/partners").json()[-1]["block_feedback_agreed"] is False  # the default
    response = _update(oem, received, {M2: "PART_BLOCKED"})
    assert response.status_code == 200, response.text
    assert loopback.updates() == []  # nothing is told
    assert _state(oem, received) == (
        "RECEIVED",  # nothing told, so nothing acknowledged
        {M2: ("PART_BLOCKED", True), M4: ("ACTIVE", False)},
    )
    assert _state(tier1, sent)[1][M2] == ("ACTIVE", False)
    assert [m["operation"] for m in response.json()["messages"]] == ["receive"]


def test_part_blocked_is_sent_back_with_the_feedback_agreement(net):
    tier1, oem, loopback, sent, received = net
    _agree_feedback(oem)
    response = _update(oem, received, {M2: "PART_BLOCKED"}, reason="Sorted out at the line.")
    assert response.status_code == 200, response.text
    [body] = loopback.updates()
    assert (
        body["header"]["relatedMessageId"]
        == oem.get(f"/api/blocks/{received}").json()["message_id"]
    )
    assert body["content"] == {
        "notificationStatus": "ACKNOWLEDGED",
        "updateReason": "Sorted out at the line.",
        "problemId": PROBLEM,
        "blockInformations": [{"catenaXId": M2, "blockStatus": "PART_BLOCKED"}],
    }
    assert _state(oem, received) == (
        "ACKNOWLEDGED",
        {M2: ("PART_BLOCKED", False), M4: ("ACTIVE", False)},
    )
    assert _state(tier1, sent) == (
        "ACKNOWLEDGED",
        {M2: ("PART_BLOCKED", False), M4: ("ACTIVE", False)},
    )


def test_without_agreement_only_the_cancellation_is_sent(net):
    tier1, oem, loopback, sent, received = net
    assert _update(oem, received, {M2: "PART_BLOCKED", M4: "CANCELED"}).status_code == 200
    [body] = loopback.updates()
    assert body["content"]["blockInformations"] == [{"catenaXId": M4, "blockStatus": "CANCELED"}]
    assert _state(oem, received)[1] == {M2: ("PART_BLOCKED", True), M4: ("CANCELED", False)}
    assert _state(tier1, sent)[1] == {M2: ("ACTIVE", False), M4: ("CANCELED", False)}


def test_the_sender_can_cancel_a_part_we_blocked_without_telling_it(net):
    """For Tier-1 the part is still ACTIVE, so its cancellation is valid and accepted."""
    tier1, oem, loopback, sent, received = net
    _update(oem, received, {M2: "PART_BLOCKED"})
    assert _update(
        tier1, sent, {M2: "CANCELED"}, reason="Analysis: cells are fine."
    ).status_code == (200)
    assert _state(oem, received)[1][M2] == ("CANCELED", False)


# -- cancelling and closing ------------------------------------------------------------------


def test_either_side_cancels(net):
    tier1, oem, loopback, sent, received = net
    assert _update(tier1, sent, {M2: "CANCELED"}, reason="Sent by mistake.").status_code == 200
    assert _update(oem, received, {M4: "CANCELED"}, reason="Parts are fine.").status_code == 200
    sender_update, receiver_update = loopback.updates()
    assert sender_update["content"]["notificationStatus"] == "SENT"
    assert receiver_update["content"]["notificationStatus"] == "ACKNOWLEDGED"
    for client, pk in ((tier1, sent), (oem, received)):
        assert _state(client, pk)[1] == {M2: ("CANCELED", False), M4: ("CANCELED", False)}


def test_only_the_sender_closes_and_parts_may_still_change_afterwards(net):
    tier1, oem, loopback, sent, received = net
    _refused(_update(oem, received, close=True), "only the side that sent")
    assert loopback.updates() == []

    assert _update(tier1, sent, close=True, reason="Analysis finished.").status_code == 200
    [body] = loopback.updates()
    assert (body["content"]["notificationStatus"], body["content"]["blockInformations"]) == (
        "CLOSED",
        [],
    )
    # Closing blocks nothing less: both parts stay ACTIVE on both sides.
    assert _state(oem, received) == ("CLOSED", {M2: ("ACTIVE", False), M4: ("ACTIVE", False)})
    assert _state(tier1, sent)[0] == "CLOSED"

    assert _update(tier1, sent, {M2: "CANCELED"}).status_code == 200
    assert loopback.updates()[-1]["content"]["notificationStatus"] == "CLOSED"
    assert _state(oem, received) == ("CLOSED", {M2: ("CANCELED", False), M4: ("ACTIVE", False)})
    _refused(_update(tier1, sent, close=True), "closed already")


def test_a_failed_delivery_changes_nothing(net):
    tier1, oem, loopback, sent, received = net
    loopback.down = True
    response = _update(tier1, sent, {M2: "CANCELED"})
    assert response.status_code == 502
    detail = tier1.get(f"/api/blocks/{sent}").json()
    assert detail["parts"][0]["block_status"] == "ACTIVE"
    assert "timeout" in detail["last_error"]
    loopback.down = False
    assert _update(tier1, sent, {M2: "CANCELED"}).status_code == 200
    assert tier1.get(f"/api/blocks/{sent}").json()["last_error"] is None


# -- forbidden changes we would send: refused here, nothing sent -----------------------------


@pytest.mark.parametrize(
    ("side", "before", "parts", "close", "problem"),
    [
        # A status set to ACTIVE, by either side.
        ("receiver", {}, {M2: "ACTIVE"}, False, "ACTIVE is only set by the first message"),
        ("sender", {}, {M2: "ACTIVE"}, False, "ACTIVE is only set by the first message"),
        # The sender setting PART_BLOCKED.
        ("sender", {}, {M2: "PART_BLOCKED"}, False, "only the receiver of the block notification"),
        # Going backwards from a final status.
        (
            "receiver",
            {"receiver": {M2: "PART_BLOCKED"}},
            {M2: "CANCELED"},
            False,
            "is PART_BLOCKED, a final state: it cannot change to CANCELED",
        ),
        (
            "receiver",
            {"sender": {M2: "CANCELED"}},
            {M2: "PART_BLOCKED"},
            False,
            "is CANCELED, a final state: it cannot change to PART_BLOCKED",
        ),
        (
            "sender",
            {"sender": {M2: "CANCELED"}},
            {M2: "ACTIVE"},
            False,
            "ACTIVE is only set by the first message",
        ),
        # A repeat: nothing to send.
        ("sender", {"sender": {M2: "CANCELED"}}, {M2: "CANCELED"}, False, "is already CANCELED"),
        # Closing by the receiver.
        ("receiver", {}, {}, True, "only the side that sent a block notification can close it"),
        # A part that is not in this notification.
        ("sender", {}, {mock._module(6): "CANCELED"}, False, "is not a part of this block"),
        ("sender", {}, {M2: "BLOCKED"}, False, "'BLOCKED' is not a block status"),
    ],
)
def test_forbidden_changes_we_would_send_are_refused(net, side, before, parts, close, problem):
    tier1, oem, loopback, sent, received = net
    clients = {"sender": (tier1, sent), "receiver": (oem, received)}
    for who, change in before.items():
        client, pk = clients[who]
        assert _update(client, pk, change).status_code == 200
    told = len(loopback.sent)
    states = {who: _state(c, pk) for who, (c, pk) in clients.items()}

    client, pk = clients[side]
    _refused(_update(client, pk, parts, close), problem)
    assert len(loopback.sent) == told  # nothing was sent
    assert {who: _state(c, pk) for who, (c, pk) in clients.items()} == states


# -- forbidden changes a partner sends us: refused with 422, nothing changes ------------------


def _oem_block(oem: TestClient, received: int) -> str:
    return oem.get(f"/api/blocks/{received}").json()["message_id"]


def _from(client: TestClient, body: dict):
    return client.post("/api/blocknotifications/update", json=body, headers={"X-Api-Key": API_KEY})


@pytest.mark.parametrize(
    ("sender", "to", "parts", "status", "problem"),
    [
        # A partner setting ACTIVE: the sender, and the receiver.
        (TIER1, OEM, [(M2, "ACTIVE")], "SENT", "ACTIVE is only set by the first message"),
        (OEM, TIER1, [(M2, "ACTIVE")], "ACKNOWLEDGED", "ACTIVE is only set by the first message"),
        # The sender setting PART_BLOCKED.
        (TIER1, OEM, [(M2, "PART_BLOCKED")], "SENT", "only the receiver of the block notification"),
        # The receiver closing.
        (OEM, TIER1, [], "CLOSED", "only the side that sent a block notification can close it"),
        # The sender acknowledging.
        (TIER1, OEM, [], "ACKNOWLEDGED", "only the receiver of a block notification acknowledges"),
    ],
)
def test_forbidden_changes_from_a_partner_are_refused(net, sender, to, parts, status, problem):
    tier1, oem, loopback, sent, received = net
    clients = {TIER1: (tier1, sent), OEM: (oem, received)}
    client, pk = clients[to]
    before = _state(client, pk)
    body = update_body(mid(), parts, PROBLEM, sender=sender, receiver=to, status=status)
    response = _from(client, body)
    assert response.status_code == 422
    assert problem in response.json()["detail"]
    assert _state(client, pk) == before


@pytest.mark.parametrize(
    ("first", "then", "problem"),
    [
        # The receiver going back from PART_BLOCKED to CANCELED.
        (("receiver", "PART_BLOCKED"), (OEM, TIER1, "CANCELED"), "is PART_BLOCKED, a final"),
        # The receiver blocking a part the sender canceled.
        (("sender", "CANCELED"), (OEM, TIER1, "PART_BLOCKED"), "is CANCELED, a final"),
        # The sender reactivating a part it canceled.
        (("sender", "CANCELED"), (TIER1, OEM, "ACTIVE"), "ACTIVE is only set by"),
    ],
)
def test_a_status_never_goes_backwards_when_a_partner_sends_it(net, first, then, problem):
    """The first change is made through the app (both sides then agree on it); then the
    partner sends a change back from it, which the other side refuses."""
    tier1, oem, loopback, sent, received = net
    _agree_feedback(oem)
    side, status = first
    client, pk = (tier1, sent) if side == "sender" else (oem, received)
    assert _update(client, pk, {M2: status}).status_code == 200
    for each, each_pk in ((tier1, sent), (oem, received)):
        assert _state(each, each_pk)[1][M2] == (status, False)

    sender, to, status = then
    target, target_pk = (tier1, sent) if to == TIER1 else (oem, received)
    before = _state(target, target_pk)
    reported = "ACKNOWLEDGED" if sender == OEM else "SENT"
    body = update_body(mid(), [(M2, status)], PROBLEM, sender=sender, receiver=to, status=reported)
    response = _from(target, body)
    assert response.status_code == 422
    assert problem in response.json()["detail"]
    assert _state(target, target_pk) == before


def test_an_update_about_another_partners_notification_is_refused(net):
    """Tier-2 names the OEM's block notification from Tier-1: the problem, the part, even its
    first message. It has no block notification with the OEM, so nothing is found."""
    tier1, oem, loopback, sent, received = net
    first = _oem_block(oem, received)
    for parts, status in (([(M2, "CANCELED")], "SENT"), ([], "CLOSED")):
        body = update_body(
            mid(), parts, PROBLEM, sender=TIER2, receiver=OEM, status=status, related=first
        )
        response = _from(oem, body)
        assert response.status_code == 422
        assert "with you" in response.json()["detail"]
    assert _state(oem, received) == ("RECEIVED", {M2: ("ACTIVE", False), M4: ("ACTIVE", False)})


def test_we_cannot_update_a_notification_that_is_not_sent_yet(net):
    tier1, oem, loopback, sent, received = net
    draft = tier1.post(
        "/api/blocks",
        json={
            "parts": [mock._module(6)],
            "problem_id": "OEM-QM-2026-0099",
            "problem_description": "Draft only.",
            "values": {
                "manufacturingLocationId": "BPNA00000000T1A1",
                "sizeOfProductionLot": {"quantityValue": 1, "itemUnit": "unit:piece"},
                "deliveryNoteNumber": "LS-1",
                "packageNumber": "P-1",
                "deliveryPlace": "1",
                "deliveryDate": "2026-02-16",
                "numberOfPartsPerDeliveryNote": {"quantityValue": 1, "itemUnit": "unit:piece"},
                "numberOfPartsPerPackage": {"quantityValue": 1, "itemUnit": "unit:piece"},
            },
        },
    ).json()
    _refused(_update(tier1, draft["id"], {mock._module(6): "CANCELED"}), "not been sent yet")


# -- a repeat of a part that is already canceled ---------------------------------------------


def test_a_partner_repeating_a_cancellation_is_accepted_and_changes_nothing(net):
    tier1, oem, loopback, sent, received = net
    assert _update(tier1, sent, {M2: "CANCELED"}).status_code == 200
    log_before = len(oem.get(f"/api/blocks/{received}").json()["messages"])

    # Tier-1 repeats it, e.g. a retry after a lost answer, with a new messageId.
    body = update_body(mid(), [(M2, "CANCELED")], PROBLEM, sender=TIER1, receiver=OEM)
    assert _from(oem, body).status_code == 201
    assert _state(oem, received) == ("RECEIVED", {M2: ("CANCELED", False), M4: ("ACTIVE", False)})
    messages = oem.get(f"/api/blocks/{received}").json()["messages"]
    assert len(messages) == log_before + 1  # logged, nothing else
    # The very same message again is a duplicate.
    assert _from(oem, body).status_code == 405
    # From our side, repeating it is refused: there would be nothing to send.
    _refused(_update(tier1, sent, {M2: "CANCELED"}), "is already CANCELED")


# -- the expected response date --------------------------------------------------------------


def test_an_expected_response_date_in_the_past_is_refused(net):
    tier1, oem, loopback, sent, received = net
    past = (datetime.now(UTC) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    response = tier1.post(
        "/api/blocks",
        json={
            "parts": [mock._module(6)],
            "problem_id": "OEM-QM-2026-0100",
            "problem_description": "Too late.",
            "expected_response_by": past,
            "values": {},
        },
    )
    problems = response.json()["detail"]["problems"]
    assert f"the expected response date {past} is in the past" in problems[0]


@responses.activate
def test_in_development_mode_updates_go_to_the_partner_apps_update_endpoint():
    posted = responses.post("http://oem.local/api/blocknotifications/update", status=201)
    body = update_body(mid(), [(M2, "CANCELED")], PROBLEM, sender=TIER1, receiver=OEM)
    sender = DirectNotificationSender(API_KEY)
    version = sender.send(
        Partner(OEM, "http://oem.local"),
        "https://w3id.org/catenax/taxonomy#UpdateBlockNotification",
        lambda v: body,
        versions=("2.0.0",),
    )
    assert version == "2.0.0"
    assert json.loads(posted.calls[0].request.body) == body
    assert posted.calls[0].request.headers["X-Api-Key"] == API_KEY


# -- what the web app reads: lists, counts, the actions each side may take ------------------


def test_inbox_outbox_and_counts(net):
    tier1, oem, loopback, sent, received = net
    outbox = tier1.get("/api/blocks", params={"direction": "outbound"}).json()
    assert outbox["total"] == 1
    [item] = outbox["items"]
    assert (item["id"], item["partner_bpnl"], item["problem_id"], item["status"]) == (
        sent,
        OEM,
        PROBLEM,
        "RECEIVED",
    )
    assert item["parts"] == {"ACTIVE": 2}
    assert tier1.get("/api/blocks", params={"direction": "inbound"}).json()["total"] == 0
    assert tier1.get("/api/blocks/summary").json() == {
        "inbound_open": 0,
        "inbound_new": 0,
        "outbound_open": 1,
    }
    assert oem.get("/api/blocks/summary").json() == {
        "inbound_open": 1,
        "inbound_new": 1,
        "outbound_open": 0,
    }

    _update(tier1, sent, {M2: "CANCELED"})
    _update(tier1, sent, close=True)
    assert oem.get("/api/blocks", params={"open_only": True}).json()["total"] == 0
    [closed] = oem.get("/api/blocks").json()["items"]
    assert (closed["status"], closed["parts"]) == ("CLOSED", {"ACTIVE": 1, "CANCELED": 1})
    assert tier1.get("/api/health").json()["block_notifications"] is True


def test_the_detail_says_what_each_side_may_do(net):
    tier1, oem, loopback, sent, received = net
    as_sender = tier1.get(f"/api/blocks/{sent}").json()
    as_receiver = oem.get(f"/api/blocks/{received}").json()
    assert as_sender["actions"] == ["close"]
    assert as_receiver["actions"] == []  # only the sender closes
    assert [p["allowed"] for p in as_sender["parts"]] == [["CANCELED"], ["CANCELED"]]
    assert [p["allowed"] for p in as_receiver["parts"]] == [
        ["PART_BLOCKED", "CANCELED"],
        ["PART_BLOCKED", "CANCELED"],
    ]
    # A part the OEM has cached (here module 2, as a partner sync would) gets a link.
    assert [p["local_part_id"] for p in as_receiver["parts"]] == [None, None]
    with oem.app.state.session_factory.begin() as session:
        session.add(
            PartRow(
                global_asset_id=M2,
                kind="jis",
                semantic_id="urn:samm:io.catenax.just_in_sequence_part:4.0.0#JustInSequencePart",
                manufacturer_id=TIER1,
                is_own=False,
                synced_at=datetime.now(UTC),
            )
        )
    parts = oem.get(f"/api/blocks/{received}").json()["parts"]
    assert [(p["local_part_id"], p["known_locally"]) for p in parts] == [(M2, True), (None, False)]
    assert as_receiver["block_feedback_agreed"] is False
    _agree_feedback(oem)
    assert oem.get(f"/api/blocks/{received}").json()["block_feedback_agreed"] is True

    _update(oem, received, {M2: "PART_BLOCKED"})
    parts = oem.get(f"/api/blocks/{received}").json()["parts"]
    assert [p["allowed"] for p in parts] == [[], ["PART_BLOCKED", "CANCELED"]]
    _update(tier1, sent, close=True)
    assert tier1.get(f"/api/blocks/{sent}").json()["actions"] == []  # closed already


def test_a_draft_can_be_sent_or_discarded(net):
    tier1, oem, loopback, sent, received = net
    draft = tier1.post(
        "/api/blocks",
        json={
            "parts": [mock._module(6)],
            "problem_id": "OEM-QM-2026-0101",
            "problem_description": "Draft.",
            "values": {
                "manufacturingLocationId": "BPNA00000000T1A1",
                "sizeOfProductionLot": {"quantityValue": 1, "itemUnit": "unit:piece"},
                "deliveryNoteNumber": "LS-1",
                "packageNumber": "P-1",
                "deliveryPlace": "1",
                "deliveryDate": "2026-02-16",
                "numberOfPartsPerDeliveryNote": {"quantityValue": 1, "itemUnit": "unit:piece"},
                "numberOfPartsPerPackage": {"quantityValue": 1, "itemUnit": "unit:piece"},
            },
        },
    ).json()
    assert draft["actions"] == ["send", "discard"]
    assert draft["parts"][0]["allowed"] == []
    plan = tier1.post("/api/blocks/plan", json={"parts": [M2]}).json()
    assert "unit:piece" in plan["item_units"] and len(plan["item_units"]) == 35
