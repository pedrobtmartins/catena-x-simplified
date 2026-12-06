"""Sending block notifications about our parts to the customer that received them.

We are the Tier-1 module maker of the demo data (``devtools/mock_participant.py``): modules 2, 4
and 6 are just-in-sequence parts built into the OEM's vehicles; modules 1, 3 and 5 went to no
customer our data knows. Every payload sent, through the EDC sender or in development mode, is
validated against the KIT's OpenAPI.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import responses
from block_payloads import assert_valid
from fakes import FakeReader, FakeRegistry
from fastapi.testclient import TestClient

from catenax_simplified.api import create_app
from catenax_simplified.api_versions import BLOCK_NOTIFICATION_API_VERSIONS
from catenax_simplified.block_notifications.compose import FROM_ALL, FROM_DATA, FROM_PART
from catenax_simplified.config import Settings
from catenax_simplified.dataspace import DataspaceError
from catenax_simplified.dataspace.direct import DirectNotificationSender
from catenax_simplified.dataspace.edc import ASSET_ID_KEY, DCT_TYPE_KEYS, Partner
from catenax_simplified.dataspace.notifications import EdcNotificationSender, NotificationRejected
from catenax_simplified.storage import BlockNotificationRow, BlockPartRow, PartRow, RelationRow

HERE = Path(__file__).parent
_spec = importlib.util.spec_from_file_location(
    "mock_participant", HERE.parent / "devtools" / "mock_participant.py"
)
mock = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock)

TIER1, TIER2, OEM = mock.TIER1, mock.TIER2, mock.OEM
OTHER_CUSTOMER = "BPNL0000000OTHER"
MODULE = {n: mock._module(n) for n in range(1, 7)}
VEHICLE = mock.VEHICLES
RECEIVE_BLOCK = "https://w3id.org/catenax/taxonomy#ReceiveBlockNotification"
API_KEY = "s3cret"
IN_A_WEEK = (datetime.now(UTC) + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")

VALUES = {
    "manufacturingLocationId": "BPNA000000000T1A",
    "sizeOfProductionLot": {"quantityValue": 120, "itemUnit": "unit:piece"},
    "deliveryNoteNumber": "LS-2026-004711",
    "packageNumber": "PKG-2026-0001",
    "deliveryPlace": "22610",
    "deliveryDate": "2026-10-07",
    "numberOfPartsPerDeliveryNote": {"quantityValue": 24, "itemUnit": "unit:piece"},
    "numberOfPartsPerPackage": {"quantityValue": 4, "itemUnit": "unit:piece"},
}


def _dataset(participant: str):
    shells, submodels = mock.build_dataset(participant)
    return shells, {f"{{base}}{path}": payload for path, payload in submodels.items()}


class ValidatingSender:
    """Plays the EDC: checks every payload against the OpenAPI, then answers like the
    customer's connector (``answers``: status codes for the next sends, 201 when empty)."""

    def __init__(self):
        self.sent: list[tuple[Partner, str, tuple[str, ...], dict[str, Any]]] = []
        self.answers: list[int] = []

    def send(self, partner, asset_type, build, versions=("2.0.0", "1.2.1")):
        body = build(versions[0])
        assert_valid(body, "BlockNotificationReceive")
        status = self.answers.pop(0) if self.answers else 201
        if status == 0:
            raise DataspaceError(f"negotiation with {partner.bpnl} failed: timeout")
        if status >= 300:
            raise NotificationRejected(partner.bpnl, status, "refused")
        self.sent.append((partner, asset_type, tuple(versions), body))
        return versions[0]


def _app(sender, **settings) -> TestClient:
    shells, payloads = _dataset("tier1")
    values = {
        "own_bpnl": TIER1,
        "database_url": "sqlite:///:memory:",
        "notification_api_key": API_KEY,
        "block_notifications": True,
        "partner_connectors": {OEM: "https://edc.oem.example/api/v1/dsp"},
    }
    app = create_app(
        Settings(**{**values, **settings}),
        registry=FakeRegistry(shells),
        reader=FakeReader(payloads),
        notification_sender=sender,
    )
    return TestClient(app)


@pytest.fixture
def sender():
    return ValidatingSender()


@pytest.fixture
def client(sender):
    with _app(sender) as test_client:
        assert test_client.post("/api/sync", params={"wait": True}).status_code == 200
        yield test_client


def _create(client, parts, **changes):
    body = {
        "parts": parts,
        "problem_id": "OEM-QM-2026-0042",
        "problem_description": "Cell venting found in modules of this production week.",
        "values": VALUES,
        **changes,
    }
    return client.post("/api/blocks", json=body)


def _problems(response) -> list[str]:
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["message"] == "The block notification cannot be created"
    return detail["problems"]


def _investigation_from_oem(
    client, notification_id: str, items: list[str], info: str, kind: str = "Investigation"
):
    body = {
        "header": {
            "messageId": notification_id.replace("4", "5", 1),
            "context": f"Traceability-QualityNotification-{kind}:2.0.0",
            "sentDateTime": "2026-10-14T14:35:24Z",
            "senderBpn": OEM,
            "receiverBpn": TIER1,
        },
        "content": {
            "notificationId": notification_id,
            "status": "SENT",
            "severity": "CRITICAL",
            "information": info,
            "listOfAffectedItems": items,
        },
    }
    response = client.post(
        "/api/qualitynotifications/receive", json=body, headers={"X-Api-Key": API_KEY}
    )
    assert response.status_code == 201, response.text


# -- planning --------------------------------------------------------------------------------


def test_the_plan_shows_the_customer_our_data_and_what_the_user_must_give(client):
    _investigation_from_oem(
        client, "41d743c3-6e8a-4393-88af-10494e50be01", [VEHICLE[0]], "Range loss"
    )
    _investigation_from_oem(
        client, "41d743c3-6e8a-4393-88af-10494e50be02", [MODULE[2]], "Cell venting"
    )
    plan = client.post("/api/blocks/plan", json={"parts": [MODULE[2], MODULE[6]]}).json()

    assert plan["customer"] == OEM
    assert plan["problems"] == []
    module_2, module_6 = plan["parts"]
    assert module_2["label"] == f"JIS-T1-000001 / OEM-ORD-2026-0001 / 2026-02-14 ({MODULE[2]})"
    assert module_2["customers"] == [OEM]
    assert module_2["from_data"] == {
        "customerPartId": "OEM-BAT-0815",
        "productionDate": "2026-02-15T00:00:00",  # the JustInSequencePart 4 date, at 00:00
        "localIdentifiers": [
            {"key": "manufacturerId", "value": TIER1},
            {"key": "customKey:jisNumber", "value": "JIS-T1-000001"},
            {"key": "customKey:parentOrderNumber", "value": "OEM-ORD-2026-0001"},
            {"key": "customKey:jisCallDate", "value": "2026-02-14"},
        ],
    }
    assert module_6["from_data"]["productionDate"] == "2026-06-15T10:00:00+00:00"  # v3
    assert module_2["needs"] == [
        "manufacturingLocationId",
        "sizeOfProductionLot",
        "deliveryNoteNumber",
        "packageNumber",
        "deliveryPlace",
        "deliveryDate",
        "numberOfPartsPerDeliveryNote",
        "numberOfPartsPerPackage",
    ]
    [customer] = plan["customers"]
    assert (customer["bpnl"], customer["parts"]) == (OEM, [MODULE[2], MODULE[6]])
    # The OEM's investigations: the one about a chosen part first.
    assert [(s["problem_id"], s["concerns"]) for s in customer["suggestions"]] == [
        ("41d743c3-6e8a-4393-88af-10494e50be02", [MODULE[2]]),
        ("41d743c3-6e8a-4393-88af-10494e50be01", []),
    ]
    assert {f["name"] for f in plan["fields"] if f["from_data"]} == {
        "customerPartId",
        "productionDate",
    }


def test_only_the_customers_investigations_are_suggested(client):
    """An alert the OEM sent us about the same part is not a problem ID to suggest."""
    _investigation_from_oem(
        client, "41d743c3-6e8a-4393-88af-10494e50be03", [MODULE[2]], "Alert", kind="Alert"
    )
    _investigation_from_oem(
        client, "41d743c3-6e8a-4393-88af-10494e50be04", [MODULE[2]], "Investigation"
    )
    plan = client.post("/api/blocks/plan", json={"parts": [MODULE[2]]}).json()
    [customer] = plan["customers"]
    assert [(s["problem_id"], s["type"]) for s in customer["suggestions"]] == [
        ("41d743c3-6e8a-4393-88af-10494e50be04", "investigation")
    ]


def test_the_plan_says_why_parts_cannot_be_blocked(client):
    unknown = "urn:uuid:ffffffff-0000-4000-8000-000000000000"
    plan = client.post("/api/blocks/plan", json={"parts": [MODULE[1], unknown, MODULE[2]]}).json()
    assert plan["problems"] == [
        f"our data shows no customer that received MOD-2026-0001 ({MODULE[1]})",
        f"{unknown} is not in our data",
    ]
    assert plan["customer"] == OEM


# -- creating and sending --------------------------------------------------------------------


def test_a_draft_is_composed_from_our_data_and_the_users_values(client, sender):
    response = _create(
        client,
        [MODULE[2], MODULE[4]],
        exceptions={MODULE[4]: {"packageNumber": "PKG-2026-0002"}},
        expected_response_by=IN_A_WEEK,
    )
    assert response.status_code == 201, response.text
    draft = response.json()
    assert (draft["direction"], draft["partner_bpnl"], draft["status"]) == (
        "outbound",
        OEM,
        "CREATED",
    )
    assert draft["problem_id"] == "OEM-QM-2026-0042"
    assert draft["expected_response_by"] == IN_A_WEEK
    assert sender.sent == []  # a draft only
    module_2, module_4 = draft["parts"]
    assert module_2["block_status"] == "ACTIVE"
    assert module_2["data"]["periodAndVolumeLevelContainment"]["packageNumber"] == ("PKG-2026-0001")
    assert module_4["data"]["periodAndVolumeLevelContainment"]["packageNumber"] == ("PKG-2026-0002")
    assert module_4["sources"]["packageNumber"] == FROM_PART
    assert module_4["sources"]["deliveryNoteNumber"] == FROM_ALL
    assert module_4["sources"]["customerPartId"] == FROM_DATA
    assert module_4["sources"]["localIdentifiers"] == FROM_DATA


def test_sending_a_draft_posts_a_valid_receive_to_the_customers_2_0_0_asset(client, sender):
    draft = _create(client, [MODULE[2], MODULE[6]]).json()
    sent = client.post(f"/api/blocks/{draft['id']}/send")
    assert sent.status_code == 200, sent.text
    result = sent.json()
    assert (result["status"], result["api_version"], result["last_error"]) == (
        "RECEIVED",
        "2.0.0",
        None,
    )

    [(partner, asset_type, versions, body)] = sender.sent
    assert (partner.bpnl, partner.connector_address) == (OEM, "https://edc.oem.example/api/v1/dsp")
    assert asset_type == RECEIVE_BLOCK
    assert versions == BLOCK_NOTIFICATION_API_VERSIONS == ("2.0.0",)
    header, content = body["header"], body["content"]
    assert header["messageId"] == draft["message_id"]
    assert (header["senderBpn"], header["receiverBpn"]) == (TIER1, OEM)
    assert (header["context"], header["version"]) == (
        "Traceability-BlockNotification:2.0.0",
        "3.0.0",
    )
    assert content["notificationStatus"] == "SENT"
    assert content["problemId"] == "OEM-QM-2026-0042"
    assert [e["catenaXId"] for e in content["blockInformations"]] == [MODULE[2], MODULE[6]]
    period = content["blockInformations"][0]["periodAndVolumeLevelContainment"]
    assert period["sizeOfProductionLot"] == {"itemUnit": "unit:piece", "quantityValue": 120}
    assert isinstance(period["sizeOfProductionLot"]["quantityValue"], int)  # as entered
    assert [m["payload"] for m in result["messages"]] == [body]  # the log has what was sent


def test_create_and_send_at_once(client, sender):
    response = _create(client, [MODULE[4]], send=True)
    assert response.json()["status"] == "RECEIVED"
    assert len(sender.sent) == 1


def test_a_failed_delivery_keeps_the_draft_and_a_retry_reuses_the_message_id(client, sender):
    draft = _create(client, [MODULE[2]]).json()
    sender.answers = [0]  # timeout
    failed = client.post(f"/api/blocks/{draft['id']}/send")
    assert failed.status_code == 502
    again = client.get(f"/api/blocks/{draft['id']}").json()
    assert again["status"] == "CREATED"
    assert "timeout" in again["last_error"]

    # The first attempt did arrive after all: the customer answers the retry with 405.
    sender.answers = [405]
    retried = client.post(f"/api/blocks/{draft['id']}/send")
    assert retried.status_code == 200
    assert retried.json()["status"] == "RECEIVED"
    assert retried.json()["messages"][0]["message_id"] == draft["message_id"]


def test_a_405_to_a_first_attempt_is_a_failure(client, sender):
    draft = _create(client, [MODULE[2]]).json()
    sender.answers = [405]
    assert client.post(f"/api/blocks/{draft['id']}/send").status_code == 502
    assert client.get(f"/api/blocks/{draft['id']}").json()["status"] == "CREATED"


def test_a_draft_that_would_not_be_valid_is_not_sent_and_stays_a_draft(client, sender):
    draft = _create(client, [MODULE[2]]).json()
    with client.app.state.session_factory.begin() as session:
        part = session.query(BlockPartRow).one()
        part.data = {k: v for k, v in part.data.items() if k != "periodAndVolumeLevelContainment"}
    response = client.post(f"/api/blocks/{draft['id']}/send")
    assert response.status_code == 422
    assert "periodAndVolumeLevelContainment" in response.json()["detail"]
    assert client.get(f"/api/blocks/{draft['id']}").json()["status"] == "CREATED"
    assert sender.sent == []


def test_an_expected_response_date_in_the_past_is_refused(client, sender):
    past = (datetime.now(UTC) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    [problem] = _problems(_create(client, [MODULE[2]], expected_response_by=past))
    assert problem == (
        f"the expected response date {past} is in the past: it must be after the block "
        "notification is sent"
    )


def test_a_draft_whose_expected_response_date_passed_is_not_sent(client, sender):
    """Checked again against the actual sending time: a draft may wait too long."""
    draft = _create(client, [MODULE[2]], expected_response_by=IN_A_WEEK).json()
    with client.app.state.session_factory.begin() as session:
        row = session.get(BlockNotificationRow, draft["id"])
        row.expected_response_by = "2026-01-01T00:00:00Z"  # as if the week had passed
    response = client.post(f"/api/blocks/{draft['id']}/send")
    assert response.status_code == 422
    assert response.json()["detail"].startswith(
        "the expected response date 2026-01-01T00:00:00Z is not after the sending time"
    )
    assert client.get(f"/api/blocks/{draft['id']}").json()["status"] == "CREATED"
    assert sender.sent == []


def test_drafts_can_be_discarded_sent_ones_not(client):
    draft = _create(client, [MODULE[2]]).json()
    assert client.delete(f"/api/blocks/{draft['id']}").status_code == 204
    assert client.get(f"/api/blocks/{draft['id']}").status_code == 404
    sent = _create(client, [MODULE[2]], send=True).json()
    assert client.delete(f"/api/blocks/{sent['id']}").status_code == 422


# -- refused requests ------------------------------------------------------------------------


def test_missing_values_are_refused_with_every_problem(client, sender):
    values = {k: v for k, v in VALUES.items() if k not in ("deliveryNoteNumber", "deliveryDate")}
    problems = _problems(
        _create(client, [MODULE[2], MODULE[4]], values=values, problem_id=" ", send=True)
    )
    assert problems == [
        "the problem ID is required: the customer's reference of the problem (see the "
        "suggestions from the quality notifications the customer sent us)",
        "Delivery note number (deliveryNoteNumber) is required and missing for every chosen "
        "part; give it once for all parts",
        "Delivery date (deliveryDate) is required and missing for every chosen part; give it "
        "once for all parts",
    ]
    assert sender.sent == []
    assert client.post("/api/blocks/1/send").status_code == 404  # nothing was stored


def test_parts_that_are_not_ours_or_went_to_no_customer_are_refused(client, sender):
    with client.app.state.session_factory.begin() as session:
        session.add(_cell_row())  # Tier-2's cell, cached by the partner sync
    problems = _problems(_create(client, [MODULE[2], MODULE[1], mock._cells(2)[0]]))
    assert problems == [
        f"our data shows no customer that received MOD-2026-0001 ({MODULE[1]})",
        f"C-2617-021 ({mock._cells(2)[0]}) is not our part (made by {TIER2})",
    ]


def _cell_row() -> PartRow:
    return PartRow(
        global_asset_id=mock._cells(2)[0],
        kind="serial",
        semantic_id="urn:samm:io.catenax.serial_part:3.0.0#SerialPart",
        manufacturer_id=TIER2,
        is_own=False,
        local_identifiers={"partInstanceId": "C-2617-021"},
        synced_at=datetime(2026, 10, 14, tzinfo=UTC),
    )


def _also_to_other_customer(client, module: str) -> None:
    """Our data also says the module went into another customer's product."""
    with client.app.state.session_factory.begin() as session:
        session.add(
            RelationRow(
                parent_id="urn:uuid:99999999-0000-4000-8000-000000000001",
                child_id=module,
                source="usage",
                declared_by=module,
                business_partner=OTHER_CUSTOMER,
            )
        )


def test_the_customer_comes_from_our_data(client, sender):
    _also_to_other_customer(client, MODULE[2])
    # Two customers: the user chooses one of them, not any BPNL.
    [problem] = _problems(_create(client, [MODULE[2], MODULE[4]]))
    assert problem.startswith("the parts went to several customers")
    assert f"{OEM}: JIS-T1-000001" in problem and f"{OTHER_CUSTOMER}: JIS-T1-000001" in problem

    assert _problems(_create(client, [MODULE[2], MODULE[4]], customer=OTHER_CUSTOMER)) == [
        f"according to our data these parts did not go to {OTHER_CUSTOMER}: "
        f"JIS-T1-000002 / OEM-ORD-2026-0002 / 2026-04-14 ({MODULE[4]})"
    ]
    assert _problems(_create(client, [MODULE[2]], customer="BPNL00000000TYPD")) == [
        "our data shows no chosen part that went to BPNL00000000TYPD"
    ]
    created = _create(client, [MODULE[2], MODULE[4]], customer=OEM, send=True)
    assert created.json()["partner_bpnl"] == OEM
    assert [p.bpnl for p, *_ in sender.sent] == [OEM]


def test_a_part_already_active_for_the_problem_is_refused(client):
    assert _create(client, [MODULE[2], MODULE[4]]).status_code == 201  # a draft
    [problem] = _problems(_create(client, [MODULE[4], MODULE[6]]))
    assert problem == (
        "already ACTIVE for problem 'OEM-QM-2026-0042' with BPNL000000000OEM (draft or sent): "
        f"JIS-T1-000002 / OEM-ORD-2026-0002 / 2026-04-14 ({MODULE[4]})"
    )
    assert _create(client, [MODULE[4]], problem_id="OEM-QM-2026-0043").status_code == 201


def test_an_exception_contradicting_our_data_is_refused(client):
    [problem] = _problems(
        _create(client, [MODULE[2]], exceptions={MODULE[2]: {"customerPartId": "X-1"}})
    )
    assert "comes from our data ('OEM-BAT-0815') and cannot be changed here" in problem


def test_unknown_fields_are_refused_by_the_request_schema(client):
    response = _create(client, [MODULE[2]], values={**VALUES, "localIdentifiers": []})
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "extra_forbidden"


def test_sending_needs_a_connector_address(sender):
    with _app(sender, partner_connectors={}) as client:
        client.post("/api/sync", params={"wait": True})
        draft = _create(client, [MODULE[2]]).json()
        response = client.post(f"/api/blocks/{draft['id']}/send")
        assert response.status_code == 422
        assert f"no connector address known for {OEM}" in response.json()["detail"]


# -- through the EDC, and in development mode ------------------------------------------------


class _Consumer:
    """The own EDC's consumer side, as the SDK offers it: the OEM offers its block
    notification assets in 1.0.0 and 2.0.0."""

    def __init__(self):
        self.negotiated: list[str] = []

    def get_discovery_info(self, bpnl, counter_party_address=None):
        return counter_party_address, f"did:web:{bpnl}", "dataspace-protocol-http:2025-1"

    def get_catalog_with_filter(
        self,
        counter_party_id,
        counter_party_address,
        filter_expression,
        timeout=None,
        protocol=None,
    ):
        left, right = filter_expression[0]["operandLeft"], filter_expression[0]["operandRight"]
        if left == DCT_TYPE_KEYS[0] and right == RECEIVE_BLOCK:
            datasets = [
                {"@id": "oem-block-1", "cx-common:version": "1.0.0", "odrl:hasPolicy": {}},
                {"@id": "oem-block-2", "cx-common:version": "2.0.0", "odrl:hasPolicy": {}},
            ]
        elif left == ASSET_ID_KEY:
            datasets = [{"@id": right, "cx-common:version": "2.0.0", "odrl:hasPolicy": {}}]
        else:
            datasets = []
        return {"@id": "catalog", "dcat:dataset": datasets}

    def do_dsp(
        self, counter_party_id, counter_party_address, filter_expression, policies, protocol
    ):
        self.negotiated.append(filter_expression[0]["operandRight"])
        return "https://edc.oem.example/api/public", "edr-token"


@responses.activate
def test_through_the_edc_the_2_0_0_asset_is_negotiated_and_the_payload_is_valid():
    consumer = _Consumer()
    # None accepts any policy (development only); the policy check has its own tests.
    edc = EdcNotificationSender(consumer, accepted_policies=None)
    posted = responses.post("https://edc.oem.example/api/public", status=201)
    with _app(edc) as client:
        client.post("/api/sync", params={"wait": True})
        result = _create(client, [MODULE[2]], send=True).json()
    assert result["status"] == "RECEIVED", result["last_error"]
    assert consumer.negotiated == ["oem-block-2"]  # never the 1.0.0 asset
    body = json.loads(posted.calls[0].request.body)
    assert_valid(body, "BlockNotificationReceive")
    assert posted.calls[0].request.headers["Authorization"] == "edr-token"


class _ToOemApp:
    """Development mode: the partner's "connector address" is its app; this session delivers
    the POST to the OEM's app, after checking the payload against the OpenAPI."""

    def __init__(self, oem: TestClient):
        self.oem = oem
        self.bodies: list[dict] = []

    def post(self, url, json, headers, timeout):  # noqa: A002 (requests' names)
        assert url == "http://oem.local/api/blocknotifications/receive"
        assert_valid(json, "BlockNotificationReceive")
        self.bodies.append(json)
        response = self.oem.post("/api/blocknotifications/receive", json=json, headers=headers)
        # What requests would return.
        return SimpleNamespace(
            ok=response.is_success, status_code=response.status_code, text=response.text
        )


def test_in_development_mode_the_oem_app_receives_it():
    oem_shells, oem_payloads = _dataset("oem")
    oem_app = create_app(
        Settings(
            own_bpnl=OEM,
            database_url="sqlite:///:memory:",
            notification_api_key=API_KEY,
            block_notifications=True,
        ),
        registry=FakeRegistry(oem_shells),
        reader=FakeReader(oem_payloads),
    )
    with TestClient(oem_app) as oem:
        oem.post("/api/sync", params={"wait": True})
        session = _ToOemApp(oem)
        direct = DirectNotificationSender(API_KEY, session=session)
        with _app(direct, dev_direct=True, partner_connectors={OEM: "http://oem.local"}) as tier1:
            tier1.post("/api/sync", params={"wait": True})
            result = _create(tier1, [MODULE[2], MODULE[4]], send=True).json()
        assert result["status"] == "RECEIVED", result["last_error"]
        assert len(session.bodies) == 1
        # The OEM stored it as received, with both parts ACTIVE.
        received = oem.get("/api/blocks/1").json()
        assert (received["direction"], received["partner_bpnl"], received["status"]) == (
            "inbound",
            TIER1,
            "RECEIVED",
        )
        assert received["message_id"] == result["message_id"]
        assert [(p["catenax_id"], p["block_status"]) for p in received["parts"]] == [
            (MODULE[2], "ACTIVE"),
            (MODULE[4], "ACTIVE"),
        ]
