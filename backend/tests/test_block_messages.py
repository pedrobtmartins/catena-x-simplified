"""Parsing Block Notification API 2.0.0 messages, checked against the KIT's OpenAPI."""

from __future__ import annotations

import copy
from typing import Any

import pytest
import scenario
from block_payloads import (
    CONTEXT,
    PROBLEM,
    block_entry,
    receive_body,
    schema_errors,
    spec,
    update_body,
    validator,
)

from catenax_simplified.block_notifications import (
    API_VERSIONS,
    BlockStatus,
    NotificationStatus,
    Operation,
    parse_block_message,
    part_key,
)
from catenax_simplified.dataspace.notifications import Offer, choose_offer, offers_in
from catenax_simplified.notifications import MessageFormatError
from catenax_simplified.notifications.messages import api_version_of

M1 = "9d2b7c1e-8a51-4f0e-9c44-2b1f7a6c3d01"
M2 = "9d2b7c1e-8a51-4f0e-9c44-2b1f7a6c3d02"


# -- the specification's own examples -------------------------------------------------------


def _examples(node: Any, path: tuple = ()):
    """Every schema in the specification's components that has an ``example``."""
    if isinstance(node, dict):
        if "example" in node and path and isinstance(path[-1], str):
            yield "/".join(map(str, path)), node
        for key, value in node.items():
            yield from _examples(value, (*path, key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _examples(value, (*path, index))


def test_the_specification_has_exactly_two_examples_that_break_its_own_schemas():
    """Known defects of the official API. If the KIT fixes them, this test says so, and the
    tolerance for timestamps without seconds may be reconsidered."""
    broken = {}
    for path, node in _examples(spec()["components"]):
        schema = {k: v for k, v in node.items() if k != "example"}
        if list(validator(schema).iter_errors(node["example"])):
            broken[path.rsplit("/", 1)[-1]] = node["example"]
    assert broken == {
        # No seconds: fails the Timestamp pattern.
        "urn_samm_org.eclipse.esmf.samm_characteristic_2.1.0_Timestamp": "2024-10-07T10:15+00:00",
        # Its third catenaXId is not a UUID ('s' and 'w' are not hexadecimal).
        "urn_samm_io.catenax.block_notification_status_update_2.0.0_PartBlockingInformationSet": [
            {"catenaXId": "580d3adf-1981-44a0-a214-13d6ceed9379", "blockStatus": "PART_BLOCKED"},
            {"catenaXId": "6a3cA7E1-1682-5F25-FE1d-cF112433C2f4", "blockStatus": "PART_BLOCKED"},
            {"catenaXId": "550d3swf-1845-55sw-a2s8-13d6ceed4265", "blockStatus": "PART_BLOCKED"},
        ],
    }


def test_the_update_example_is_refused_for_its_invalid_id_and_its_valid_ids_are_read():
    example = spec()["components"]["schemas"][
        "urn_samm_io.catenax.block_notification_status_update_2.0.0_PartBlockingInformationSet"
    ]["example"]
    body = update_body(M1, [])
    body["content"]["blockInformations"] = copy.deepcopy(example)
    with pytest.raises(MessageFormatError, match=r"blockInformations\[2\]\.catenaXId"):
        parse_block_message(body, "update")

    body["content"]["blockInformations"] = copy.deepcopy(example[:2])
    parts = parse_block_message(body, "update").parts
    assert [p.key for p in parts] == [
        "urn:uuid:580d3adf-1981-44a0-a214-13d6ceed9379",
        "urn:uuid:6a3ca7e1-1682-5f25-fe1d-cf112433c2f4",  # mixed case in the example
    ]


def test_timestamps_like_the_specifications_example_are_tolerated():
    """The API's own example has no seconds, and aspect models give production dates without a
    time; a partner filling the fields from either must not have a block refused."""
    body = receive_body(M1, [block_entry(scenario.CELL_1)])
    body["header"]["sentDateTime"] = "2024-10-07T10:15+00:00"
    period = body["content"]["blockInformations"][0]["periodAndVolumeLevelContainment"]
    period["productionDate"] = "2025-09-26"
    assert len(schema_errors(body, "BlockNotificationReceive")) == 2  # the spec refuses both
    message = parse_block_message(body, "receive")
    assert message.header.sent_at == "2024-10-07T10:15+00:00"


@pytest.mark.parametrize(
    "context",
    [
        CONTEXT,
        "Traceability-BlockNotification:1.0.0",  # the 2.0.0 API's own example
        "urn:samm:io.catenax.block_notification:2.0.0",  # the header model's default form
    ],
)
def test_any_context_naming_block_notifications_is_read(context):
    body = receive_body(M1, [block_entry(scenario.CELL_1)])
    body["header"]["context"] = context
    assert parse_block_message(body, "receive").header.context == context


def test_a_quality_notification_context_is_refused():
    body = receive_body(M1, [block_entry(scenario.CELL_1)])
    body["header"]["context"] = "Traceability-QualityNotification-Alert:2.0.0"
    assert schema_errors(body, "BlockNotificationReceive") == []  # any string, for the spec
    with pytest.raises(MessageFormatError, match="not a block notification"):
        parse_block_message(body, "receive")


# -- parsing valid messages -----------------------------------------------------------------


CELL_2_UPPER = "urn:uuid:" + scenario.CELL_2.removeprefix("urn:uuid:").upper()


def test_receive_is_parsed():
    entry = block_entry(scenario.CELL_1)
    body = receive_body(M1, [entry, block_entry(CELL_2_UPPER)])
    message = parse_block_message(body, "receive")
    assert message.operation is Operation.RECEIVE
    assert message.header.message_id == M1
    assert (message.header.sender_bpn, message.header.receiver_bpn) == (
        scenario.TIER2,
        scenario.TIER1,
    )
    assert message.header.version == "3.0.0"
    assert message.notification_status is NotificationStatus.SENT
    assert message.problem_id == PROBLEM
    assert message.text == "Cells may short-circuit under vibration."
    assert [(p.catenax_id, p.block_status) for p in message.parts] == [
        (scenario.CELL_1, BlockStatus.ACTIVE),
        (CELL_2_UPPER, BlockStatus.ACTIVE),
    ]
    assert message.parts[0].data == entry
    assert message.parts[1].key == scenario.CELL_2


def test_receive_without_the_optional_fields_is_parsed():
    entry = block_entry(scenario.CELL_1)
    del entry["locationInTheContainer"]
    del entry["componentLevelContainment"]["integrationLevel"]
    del entry["periodAndVolumeLevelContainment"]["orderNumber"]
    body = receive_body(M1, [entry])
    del body["header"]["expectedResponseBy"]
    del body["content"]["problemDescription"]
    assert schema_errors(body, "BlockNotificationReceive") == []
    message = parse_block_message(body, "receive")
    assert (message.text, message.header.expected_response_by) == (None, None)


def test_update_is_parsed_and_may_list_no_parts():
    body = update_body(
        M2,
        [(scenario.CELL_1, "CANCELED"), ("cccccccc-aaaa-4bbb-8ccc-000000000002", "CANCELED")],
        related=M1,
    )
    message = parse_block_message(body, "update")
    assert message.operation is Operation.UPDATE
    assert message.header.related_message_id == M1
    assert message.text == "Sent by mistake."
    assert [p.key for p in message.parts] == [scenario.CELL_1, scenario.CELL_2]

    acknowledge = update_body(M2, [], status="ACKNOWLEDGED", reason=None)
    assert parse_block_message(acknowledge, "update").parts == ()


def test_the_full_block_information_is_not_needed_in_an_update():
    body = update_body(M2, [(scenario.CELL_1, "PART_BLOCKED")])
    assert parse_block_message(body, "update").parts[0].block_status is BlockStatus.PART_BLOCKED


# -- everything the specification requires, the parser requires ------------------------------


def _resolve(schema: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in schema:
        schema = spec()["components"]["schemas"][schema["$ref"].rsplit("/", 1)[-1]]
    return schema


def _constraints(schema: dict[str, Any], instance: Any, path: tuple = ()):
    """(kind, path) for every required field present in ``instance`` and every value the
    specification constrains (pattern, enumeration, number)."""
    schema = _resolve(schema)
    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key in instance:
                yield "missing", (*path, key)
        for key, sub in schema.get("properties", {}).items():
            if key in instance:
                yield from _constraints(sub, instance[key], (*path, key))
    elif isinstance(instance, list):
        if instance:
            yield from _constraints(schema.get("items", {}), instance[0], (*path, 0))
    else:
        if "pattern" in schema or "enum" in schema:
            yield "invalid", path
        if schema.get("type") == "number":
            yield "not a number", path


def _mutated(body: dict[str, Any], kind: str, path: tuple) -> dict[str, Any]:
    body = copy.deepcopy(body)
    parent = body
    for key in path[:-1]:
        parent = parent[key]
    if kind == "missing":
        del parent[path[-1]]
    elif kind == "invalid":
        parent[path[-1]] = "not valid!"
    else:
        parent[path[-1]] = "20"
    return body


def _full_receive() -> dict[str, Any]:
    body = receive_body(M1, [block_entry(scenario.CELL_1)])
    body["header"]["relatedMessageId"] = M2
    return body


def _full_update() -> dict[str, Any]:
    return update_body(M2, [(scenario.CELL_1, "PART_BLOCKED")], related=M1)


RECEIVE_CASES = list(
    _constraints({"$ref": "#/components/schemas/BlockNotificationReceive"}, _full_receive())
)
UPDATE_CASES = list(
    _constraints({"$ref": "#/components/schemas/BlockNotificationUpdate"}, _full_update())
)


def test_the_walk_covers_the_specification():
    """Guards the generated cases below against an empty or partial walk."""
    receive = {(kind, "/".join(map(str, path))) for kind, path in RECEIVE_CASES}
    assert len(RECEIVE_CASES) == 54
    assert {
        ("missing", "content/problemId"),
        ("missing", "header/version"),
        ("missing", "content/blockInformations/0/componentLevelContainment/localIdentifiers"),
        ("missing", "content/blockInformations/0/periodAndVolumeLevelContainment/deliveryDate"),
        (
            "missing",
            "content/blockInformations/0/periodAndVolumeLevelContainment/"
            "numberOfPartsPerPackage/itemUnit",
        ),
        (
            "invalid",
            "content/blockInformations/0/componentLevelContainment/manufacturingLocationId",
        ),
        ("invalid", "content/blockInformations/0/componentLevelContainment/localIdentifiers/0/key"),
        (
            "not a number",
            "content/blockInformations/0/periodAndVolumeLevelContainment/"
            "sizeOfProductionLot/quantityValue",
        ),
        ("invalid", "header/relatedMessageId"),
    } <= receive
    assert len(UPDATE_CASES) == 23


@pytest.mark.parametrize(
    ("kind", "path"), RECEIVE_CASES, ids=[f"{k}:{'/'.join(map(str, p))}" for k, p in RECEIVE_CASES]
)
def test_receive_violating_the_specification_is_refused(kind, path):
    body = _mutated(_full_receive(), kind, path)
    assert schema_errors(body, "BlockNotificationReceive")
    with pytest.raises(MessageFormatError):
        parse_block_message(body, "receive")


@pytest.mark.parametrize(
    ("kind", "path"), UPDATE_CASES, ids=[f"{k}:{'/'.join(map(str, p))}" for k, p in UPDATE_CASES]
)
def test_update_violating_the_specification_is_refused(kind, path):
    body = _mutated(_full_update(), kind, path)
    assert schema_errors(body, "BlockNotificationUpdate")
    with pytest.raises(MessageFormatError):
        parse_block_message(body, "update")


@pytest.mark.parametrize(
    ("change", "match"),
    [
        (lambda b: b.update(content=[]), "content must be an object"),
        (lambda b: b["content"].update(problemId=" "), "problemId must not be empty"),
        (lambda b: b["content"].update(problemId="P" * 256), "longer than 255"),
        (lambda b: b["content"].update(problemDescription="x" * 1001), "exceeds 1000"),
        (lambda b: b["content"].update(blockInformations={}), "must be a list"),
        (lambda b: b["content"]["blockInformations"].append("x"), r"\[1\] must be an object"),
    ],
)
def test_other_malformed_receives_are_refused(change, match):
    body = receive_body(M1, [block_entry(scenario.CELL_1)])
    change(body)
    with pytest.raises(MessageFormatError, match=match):
        parse_block_message(body, "receive")


def test_the_error_names_the_field():
    body = receive_body(M1, [block_entry(scenario.CELL_1)])
    del body["content"]["blockInformations"][0]["periodAndVolumeLevelContainment"]["packageNumber"]
    with pytest.raises(
        MessageFormatError,
        match=r"missing content\.blockInformations\[0\]\.periodAndVolumeLevelContainment"
        r"\.packageNumber",
    ):
        parse_block_message(body, "receive")


def test_part_key():
    assert part_key("580D3ADF-1981-44A0-A214-13D6CEED9379") == (
        "urn:uuid:580d3adf-1981-44a0-a214-13d6ceed9379"
    )
    assert part_key("urn:uuid:580d3adf-1981-44a0-a214-13d6ceed9379") == (
        "urn:uuid:580d3adf-1981-44a0-a214-13d6ceed9379"
    )


# -- versions -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("offered", "expected"),
    [("2.0.0", "2.0.0"), ("2.0", "2.0.0"), ("2", "2.0.0"), ("1.0.0", None), ("3.0.0", None)],
)
def test_block_notifications_have_their_own_version_list(offered, expected):
    assert API_VERSIONS == ("2.0.0",)
    assert api_version_of(offered, API_VERSIONS) == expected


def test_a_block_1_0_0_offer_is_not_compatible():
    catalog = {
        "dcat:dataset": [
            {"@id": "block-old", "cx-common:version": "1.0.0"},
            {"@id": "block-new", "cx-common:version": "2.0.0"},
        ]
    }
    offers = offers_in(catalog, API_VERSIONS)
    assert offers == [
        Offer("block-old", "1.0.0", None),
        Offer("block-new", "2.0.0", "2.0.0"),
    ]
    assert choose_offer(offers).asset_id == "block-new"
    only_old = offers_in({"dcat:dataset": [catalog["dcat:dataset"][0]]}, API_VERSIONS)
    assert choose_offer(only_old) is None
    # Matched against the Notification API's versions instead, 1.0.0 would pass as 1.2.1.
    assert offers_in(catalog)[0].api_version == "1.2.1"
