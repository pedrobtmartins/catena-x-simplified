"""Block notification payloads of the Traceability KIT's Block Notification API 2.0.0.

The messages use the shared message header 3.0.0. Unlike quality notifications they carry no
notification ID: a block is identified per part by the partner, the ``problemId`` (the customer's
reference of the problem) and the part's ``catenaXId``.

The parser follows the API's schema, with two deliberate tolerances for defects of the
specification itself:

- timestamps are accepted in any ISO 8601 form Python reads (the API's own example,
  ``2024-10-07T10:15+00:00``, has no seconds and fails its pattern; aspect models give production
  dates without a time);
- ``header.context`` only has to name block notifications (the 2.0.0 API's example still says
  ``Traceability-BlockNotification:1.0.0``; an aspect model URN is the header model's default).

Everything else the schema requires is required here too; a violation is a ``MessageFormatError``
(HTTP 400) naming the field.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from ..api_versions import BLOCK_NOTIFICATION_API_VERSIONS
from ..notifications.messages import MessageFormatError

# Block Notification API versions we speak; 1.0.0 is not compatible.
API_VERSIONS = BLOCK_NOTIFICATION_API_VERSIONS
HEADER_VERSION = "3.0.0"  # io.catenax.shared.message_header
# The header's context for what we send; any context naming block notifications is read.
CONTEXT = "Traceability-BlockNotification:2.0.0"
TEXT_MAX_LENGTH = 1000  # problemDescription, updateReason
# The API sets no limit; one is needed to index it, and references are short in practice.
PROBLEM_ID_MAX_LENGTH = 255

_UUID = re.compile(r"^(urn:uuid:)?[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
_BPNL = re.compile(r"^BPNL[a-zA-Z0-9]{12}$")
_BPNA = re.compile(r"^BPNA[a-zA-Z0-9]{12}$")
_SEMVER = re.compile(r"^\d+\.\d+\.\d+([-+][0-9A-Za-z.+-]+)?$")
_LOCAL_KEY = re.compile(r"^(manufacturerId|partInstanceId|batchId|van|customKey:\w+)$")
_BLOCK_CONTEXT = re.compile(r"block[_-]?notification", re.IGNORECASE)

ITEM_UNITS = frozenset(
    f"unit:{name}"
    for name in [
        "piece",
        "set",
        "pair",
        "page",
        "cycle",
        "kilowattHour",
        "gram",
        "kilogram",
        "tonneMetricTon",
        "tonUsOrShortTonUkorus",
        "ounceAvoirdupois",
        "pound",
        "metre",
        "centimetre",
        "kilometre",
        "inch",
        "foot",
        "yard",
        "squareCentimetre",
        "squareMetre",
        "squareInch",
        "squareFoot",
        "squareYard",
        "cubicCentimetre",
        "cubicMetre",
        "cubicInch",
        "cubicFoot",
        "cubicYard",
        "litre",
        "millilitre",
        "hectolitre",
        "secondUnitOfTime",
        "minuteUnitOfTime",
        "hourUnitOfTime",
        "day",
    ]
)


class Operation(StrEnum):
    """The API's two endpoints."""

    RECEIVE = "receive"  # a new block notification with the full block information
    UPDATE = "update"  # new block statuses of parts of block notifications already sent


class NotificationStatus(StrEnum):
    """The status of a block notification (the quality model without ACCEPTED and DECLINED)."""

    CREATED = "CREATED"
    SENT = "SENT"
    RECEIVED = "RECEIVED"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    CLOSED = "CLOSED"


class BlockStatus(StrEnum):
    """The block status of one part."""

    ACTIVE = "ACTIVE"  # must be blocked; set by the sender in the first message only
    PART_BLOCKED = "PART_BLOCKED"  # the receiver blocked it; final
    CANCELED = "CANCELED"  # the block is withdrawn (by either side); final


@dataclass(frozen=True)
class Header:
    """The message header (``io.catenax.shared.message_header`` 3.0.0)."""

    message_id: str
    context: str
    sent_at: str
    sender_bpn: str
    receiver_bpn: str
    version: str
    expected_response_by: str | None = None
    related_message_id: str | None = None


@dataclass(frozen=True)
class PartBlock:
    """One entry of ``blockInformations``: a part and its block status. ``data`` is the entry as
    received (in a ``receive``: all the block information of the part).
    """

    catenax_id: str
    block_status: BlockStatus
    data: Mapping[str, Any] = field(default_factory=dict, compare=False)

    @property
    def key(self) -> str:
        """The part's Catena-X ID as the app compares it (see ``part_key``)."""
        return part_key(self.catenax_id)


@dataclass(frozen=True)
class BlockMessage:
    """A ``receive`` or ``update`` message of the Block Notification API."""

    operation: Operation
    header: Header
    notification_status: NotificationStatus
    problem_id: str
    # problemDescription of a receive, updateReason of an update.
    text: str | None
    parts: tuple[PartBlock, ...]
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)


def part_key(catenax_id: str) -> str:
    """A Catena-X ID in one form, ``urn:uuid:`` and lower case, for comparing. Publishers differ
    in both (the API's own examples mix cases), and a missed match would reject an update.
    """
    value = catenax_id.strip().lower()
    return value if value.startswith("urn:uuid:") else f"urn:uuid:{value}"


# -- validation helpers ----------------------------------------------------------------------


def _object(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise MessageFormatError(f"{path} must be an object")
    return value


def _child(data: Mapping[str, Any], key: str, path: str) -> Mapping[str, Any]:
    if data.get(key) is None:
        raise MessageFormatError(f"missing {path}.{key}")
    return _object(data[key], f"{path}.{key}")


def _string(data: Mapping[str, Any], key: str, path: str, *, required: bool) -> str | None:
    value = data.get(key)
    if value is None:
        if required:
            raise MessageFormatError(f"missing {path}.{key}")
        return None
    if not isinstance(value, str):
        raise MessageFormatError(f"{path}.{key} must be a string")
    return value


def _required(data: Mapping[str, Any], key: str, path: str) -> str:
    value = _string(data, key, path, required=True)
    assert value is not None
    return value


def _matching(
    data: Mapping[str, Any], key: str, path: str, pattern: re.Pattern, what: str, *, required=True
) -> str | None:
    value = _string(data, key, path, required=required)
    if value is not None and not pattern.match(value):
        raise MessageFormatError(f"{path}.{key} must be {what}, not {value!r}")
    return value


def _timestamp(data: Mapping[str, Any], key: str, path: str, *, required: bool) -> str | None:
    value = _string(data, key, path, required=required)
    if value is not None:
        try:
            datetime.fromisoformat(value)
        except ValueError as exc:
            raise MessageFormatError(f"{path}.{key} must be an ISO 8601 timestamp") from exc
    return value


def _enum(enum: type[StrEnum], data: Mapping[str, Any], key: str, path: str) -> Any:
    value = data.get(key)
    if value is None:
        raise MessageFormatError(f"missing {path}.{key}")
    try:
        return enum(value)
    except ValueError as exc:
        allowed = ", ".join(e.value for e in enum)
        raise MessageFormatError(f"{path}.{key} must be one of {allowed}, not {value!r}") from exc


def _quantity(data: Mapping[str, Any], key: str, path: str, *, required: bool) -> None:
    value = data.get(key)
    if value is None:
        if required:
            raise MessageFormatError(f"missing {path}.{key}")
        return
    quantity = _object(value, f"{path}.{key}")
    unit = quantity.get("itemUnit")
    if unit is None:
        raise MessageFormatError(f"missing {path}.{key}.itemUnit")
    if unit not in ITEM_UNITS:
        raise MessageFormatError(f"{path}.{key}.itemUnit {unit!r} is not a Catena-X item unit")
    number = quantity.get("quantityValue")
    if number is None:
        raise MessageFormatError(f"missing {path}.{key}.quantityValue")
    if isinstance(number, bool) or not isinstance(number, int | float):
        raise MessageFormatError(f"{path}.{key}.quantityValue must be a number")


# -- parsing ---------------------------------------------------------------------------------


def _header(value: Any) -> Header:
    header = _object(value, "header")
    path = "header"
    context = _required(header, "context", path)
    if not _BLOCK_CONTEXT.search(context):
        raise MessageFormatError(f"header.context {context!r} is not a block notification")
    return Header(
        message_id=_matching(header, "messageId", path, _UUID, "a UUID"),
        context=context,
        sent_at=_timestamp(header, "sentDateTime", path, required=True),
        sender_bpn=_matching(header, "senderBpn", path, _BPNL, "a BPNL"),
        receiver_bpn=_matching(header, "receiverBpn", path, _BPNL, "a BPNL"),
        version=_matching(header, "version", path, _SEMVER, "a semantic version"),
        expected_response_by=_timestamp(header, "expectedResponseBy", path, required=False),
        related_message_id=_matching(
            header, "relatedMessageId", path, _UUID, "a UUID", required=False
        ),
    )


def _local_identifiers(value: Any, path: str) -> None:
    if value is None:
        raise MessageFormatError(f"missing {path}")
    if not isinstance(value, list):
        raise MessageFormatError(f"{path} must be a list")
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        entry = _object(item, item_path)
        _matching(
            entry,
            "key",
            item_path,
            _LOCAL_KEY,
            "manufacturerId, partInstanceId, batchId, van or customKey:<name>",
        )
        _required(entry, "value", item_path)


def _full_block(entry: Mapping[str, Any], path: str) -> None:
    """The block information of one part in a ``receive``, as the API requires it."""
    component = _child(entry, "componentLevelContainment", path)
    c_path = f"{path}.componentLevelContainment"
    _matching(component, "manufacturingLocationId", c_path, _BPNA, "a BPNA")
    _string(component, "integrationLevel", c_path, required=False)
    _required(component, "customerPartId", c_path)
    _local_identifiers(component.get("localIdentifiers"), f"{c_path}.localIdentifiers")

    p_path = f"{path}.periodAndVolumeLevelContainment"
    period = _child(entry, "periodAndVolumeLevelContainment", path)
    for key in ("sizeOfProductionLot", "numberOfPartsPerDeliveryNote", "numberOfPartsPerPackage"):
        _quantity(period, key, p_path, required=True)
    for key in ("deliveryNoteNumber", "packageNumber", "deliveryPlace"):
        _required(period, key, p_path)
    for key in ("deliveryDate", "productionDate"):
        _timestamp(period, key, p_path, required=True)
    _string(period, "orderNumber", p_path, required=False)

    location = entry.get("locationInTheContainer")
    if location is not None:
        l_path = f"{path}.locationInTheContainer"
        location = _object(location, l_path)
        for key in ("xPosition", "yPosition", "smallLoadCarrierLayer"):
            _string(location, key, l_path, required=False)


def _parts(value: Any, operation: Operation) -> tuple[PartBlock, ...]:
    path = "content.blockInformations"
    if value is None:
        raise MessageFormatError(f"missing {path}")
    if not isinstance(value, list):
        raise MessageFormatError(f"{path} must be a list")
    parts = []
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        entry = _object(item, item_path)
        catenax_id = _matching(entry, "catenaXId", item_path, _UUID, "a UUID")
        status = _enum(BlockStatus, entry, "blockStatus", item_path)
        if operation is Operation.RECEIVE:
            _full_block(entry, item_path)
        parts.append(PartBlock(catenax_id=catenax_id, block_status=status, data=dict(entry)))
    return tuple(parts)


def parse_block_message(body: Any, operation: Operation | str) -> BlockMessage:
    """Parse a ``receive`` or ``update`` request body of the Block Notification API 2.0.0.

    Raises ``MessageFormatError`` (HTTP 400) when the body does not follow the API. What the
    body means (whether it is for us, which parts it may change) is the service's concern.
    """
    operation = Operation(operation)
    body = _object(body, "body")
    header = _header(_child(body, "header", "body"))
    content = _child(body, "content", "body")
    status = _enum(NotificationStatus, content, "notificationStatus", "content")
    problem_id = _required(content, "problemId", "content")
    if not problem_id.strip():
        raise MessageFormatError("content.problemId must not be empty")
    if len(problem_id) > PROBLEM_ID_MAX_LENGTH:
        raise MessageFormatError(
            f"content.problemId longer than {PROBLEM_ID_MAX_LENGTH} characters is not supported"
        )
    text_key = "problemDescription" if operation is Operation.RECEIVE else "updateReason"
    text = _string(content, text_key, "content", required=False)
    if text is not None and len(text) > TEXT_MAX_LENGTH:
        raise MessageFormatError(f"content.{text_key} exceeds {TEXT_MAX_LENGTH} characters")
    return BlockMessage(
        operation=operation,
        header=header,
        notification_status=status,
        problem_id=problem_id,
        text=text or None,
        parts=_parts(content.get("blockInformations"), operation),
        raw=body,
    )


def build_receive(
    *,
    message_id: str,
    sender_bpn: str,
    receiver_bpn: str,
    sent_at: str,
    problem_id: str,
    problem_description: str | None,
    entries: Sequence[Mapping[str, Any]],
    expected_response_by: str | None = None,
) -> dict[str, Any]:
    """The body of a new block notification (``receive``) in Block Notification API 2.0.0.

    ``entries`` are the parts' complete ``blockInformations`` entries (see ``compose``). The
    result is read back with the parser, so that we never send what we would refuse.
    """
    header: dict[str, Any] = {
        "messageId": message_id,
        "context": CONTEXT,
        "sentDateTime": sent_at,
        "senderBpn": sender_bpn,
        "receiverBpn": receiver_bpn,
    }
    if expected_response_by:
        header["expectedResponseBy"] = expected_response_by
    header["version"] = HEADER_VERSION
    content: dict[str, Any] = {"notificationStatus": NotificationStatus.SENT.value}
    if problem_description:
        content["problemDescription"] = problem_description
    content["problemId"] = problem_id
    content["blockInformations"] = [dict(e) for e in entries]
    body = {"header": header, "content": content}
    parse_block_message(body, Operation.RECEIVE)
    return body


def build_update(
    *,
    message_id: str,
    sender_bpn: str,
    receiver_bpn: str,
    sent_at: str,
    related_message_id: str,
    notification_status: NotificationStatus,
    problem_id: str,
    update_reason: str | None,
    parts: Sequence[tuple[str, BlockStatus]],
) -> dict[str, Any]:
    """The body of an update (``update``) in Block Notification API 2.0.0: new block statuses
    of ``parts`` (Catena-X ID as first sent, status), possibly none (only closing).
    ``relatedMessageId`` names the block notification's first message. Read back with the
    parser, like ``build_receive``."""
    header = {
        "messageId": message_id,
        "context": CONTEXT,
        "sentDateTime": sent_at,
        "senderBpn": sender_bpn,
        "receiverBpn": receiver_bpn,
        "relatedMessageId": related_message_id,
        "version": HEADER_VERSION,
    }
    content: dict[str, Any] = {"notificationStatus": notification_status.value}
    if update_reason:
        content["updateReason"] = update_reason
    content["problemId"] = problem_id
    content["blockInformations"] = [
        {"catenaXId": catenax_id, "blockStatus": status.value} for catenax_id, status in parts
    ]
    body = {"header": header, "content": content}
    parse_block_message(body, Operation.UPDATE)
    return body
