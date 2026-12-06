"""Block Notification API 2.0.0 payloads for tests, checked against the KIT's OpenAPI.

``receive_body`` and ``update_body`` build payloads and assert they validate against the official
specification (``fixtures/openapi``) before a test uses them, so the tests exercise the API as
specified. A test that sends something the specification does not allow (a malformed body, a
tolerated spec defect) changes a built body afterwards and says so.
"""

from __future__ import annotations

import copy
from functools import cache
from pathlib import Path
from typing import Any

import scenario
import yaml
from jsonschema import Draft202012Validator

SPEC_FILE = (
    Path(__file__).parent
    / "fixtures"
    / "openapi"
    / "kit_traceability-block-notifications-openAPI_2-0-0.yaml"
)

CONTEXT = "Traceability-BlockNotification:2.0.0"
PROBLEM = "SN-25-DIU-2XJ"  # the API's example problemId
UNKNOWN_PART = "urn:uuid:ffffffff-0000-4000-8000-000000000000"


@cache
def spec() -> dict[str, Any]:
    return yaml.safe_load(SPEC_FILE.read_text(encoding="utf-8"))


def validator(schema: str | dict[str, Any]) -> Draft202012Validator:
    """A validator for a schema of the specification (by name) or any schema that refers to
    its components."""
    if isinstance(schema, str):
        schema = {"$ref": f"#/components/schemas/{schema}"}
    return Draft202012Validator({**schema, "components": spec()["components"]})


def schema_errors(body: Any, schema: str) -> list[str]:
    """What the specification finds wrong with ``body``; empty if it is valid."""
    return [
        f"{'/'.join(map(str, e.absolute_path))}: {e.message}"
        for e in validator(schema).iter_errors(body)
    ]


def assert_valid(body: Any, schema: str) -> None:
    errors = schema_errors(body, schema)
    assert not errors, f"not a valid {schema}: {errors}"


def _quantity(value: float, unit: str = "unit:piece") -> dict[str, Any]:
    return {"itemUnit": unit, "quantityValue": value}


def block_entry(catenax_id: str, status: str = "ACTIVE", **changes: Any) -> dict[str, Any]:
    """One part's full block information, with the API's example values."""
    entry = {
        "catenaXId": catenax_id,
        "blockStatus": status,
        "componentLevelContainment": {
            "manufacturingLocationId": "BPNA000000000T2A",
            "integrationLevel": "S18A-19-03-400",
            "customerPartId": "884267902",
            "localIdentifiers": [
                {"key": "manufacturerId", "value": scenario.TIER2},
                {"key": "partInstanceId", "value": "SN12345678"},
            ],
        },
        "periodAndVolumeLevelContainment": {
            "sizeOfProductionLot": _quantity(500),
            "deliveryNoteNumber": "68988545",
            "packageNumber": "12295140916130",
            "deliveryPlace": "22610",
            "deliveryDate": "2026-10-07T10:15:00+00:00",
            "numberOfPartsPerDeliveryNote": _quantity(100),
            "productionDate": "2026-10-01T06:00:00Z",
            "numberOfPartsPerPackage": _quantity(20),
            "orderNumber": "7334663",
        },
        "locationInTheContainer": {
            "xPosition": "F",
            "yPosition": "10",
            "smallLoadCarrierLayer": "53BUN6555599345283155+000000008",
        },
    }
    entry.update(changes)
    return entry


def header(
    message_id: str,
    sender: str = scenario.TIER2,
    receiver: str = scenario.TIER1,
    related: str | None = None,
) -> dict[str, Any]:
    result = {
        "messageId": message_id,
        "context": CONTEXT,
        "sentDateTime": "2026-10-14T14:35:24Z",
        "senderBpn": sender,
        "receiverBpn": receiver,
        "expectedResponseBy": "2026-10-21T14:35:24Z",
        "version": "3.0.0",
    }
    if related:
        result["relatedMessageId"] = related
    return result


def receive_body(
    message_id: str,
    parts: list[dict[str, Any]],
    problem_id: str = PROBLEM,
    *,
    sender: str = scenario.TIER2,
    receiver: str = scenario.TIER1,
    status: str = "SENT",
) -> dict[str, Any]:
    """A new block notification; ``parts`` are ``block_entry`` results."""
    body = {
        "header": header(message_id, sender, receiver),
        "content": {
            "notificationStatus": status,
            "problemDescription": "Cells may short-circuit under vibration.",
            "problemId": problem_id,
            "blockInformations": copy.deepcopy(parts),
        },
    }
    assert_valid(body, "BlockNotificationReceive")
    return body


def update_body(
    message_id: str,
    parts: list[tuple[str, str]],
    problem_id: str = PROBLEM,
    *,
    sender: str = scenario.TIER2,
    receiver: str = scenario.TIER1,
    status: str = "SENT",
    related: str | None = None,
    reason: str | None = "Sent by mistake.",
) -> dict[str, Any]:
    """A status update; ``parts`` are ``(catenaXId, blockStatus)`` pairs."""
    content: dict[str, Any] = {
        "notificationStatus": status,
        "problemId": problem_id,
        "blockInformations": [{"catenaXId": i, "blockStatus": s} for i, s in parts],
    }
    if reason:
        content["updateReason"] = reason
    body = {"header": header(message_id, sender, receiver, related), "content": content}
    assert_valid(body, "BlockNotificationUpdate")
    return body
