"""Composing the block information of our parts for a block notification we send.

Each part's entry of ``blockInformations`` is filled from two sources, and from nothing else:

- **our data** (the part as cached from our twins): the Catena-X ID, the customer part ID, the
  local identifiers and the production date;
- **the user**: every other field, given once for all the chosen parts, with exceptions per part.

For a field our data may have (customer part ID, production date), our data wins: a value for all
parts fills only the parts our data has none for, and an exception that contradicts our data is
refused. A required value that neither source gives is reported, with every other problem, in one
``CompositionError`` that says which value is missing for which parts.

Two conversions are made so that the values fit the API, and no others: a date without a time
(aspect models give production dates so) is sent as that day at ``00:00:00`` without a time zone,
and a local identifier key the API does not know (e.g. ``jisNumber``) is sent as
``customKey:jisNumber``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from ..aspects.identifiers import instance_id
from ..storage import PartRow
from .messages import ITEM_UNITS, BlockStatus

COMPONENT = "componentLevelContainment"
PERIOD = "periodAndVolumeLevelContainment"
LOCATION = "locationInTheContainer"

# Where a value came from, as recorded per part and field.
FROM_DATA = "our data"
FROM_ALL = "user, for all parts"
FROM_PART = "user, for this part"

# The API's Timestamp pattern (samm-characteristic 2.1.0): what we send must match it.
SPEC_TIMESTAMP = re.compile(
    r"^-?([1-9][0-9]{3,}|0[0-9]{3})-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T"
    r"(([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](\.[0-9]+)?|(24:00:00(\.0+)?))"
    r"(Z|(\+|-)((0[0-9]|1[0-3]):[0-5][0-9]|14:00))?$"
)
_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_BPNA = re.compile(r"^BPNA[a-zA-Z0-9]{12}$")
_LOCAL_KEY = re.compile(r"^(manufacturerId|partInstanceId|batchId|van|customKey:\w+)$")
_WORD = re.compile(r"^\w+$")


@dataclass(frozen=True)
class Field:
    """A field of a part's block information that the user (or our data) fills."""

    name: str  # the API's name
    group: str  # the object it belongs to
    label: str  # how a person calls it
    kind: str  # text | bpna | quantity | timestamp
    required: bool
    from_data: bool = False  # our data may have it

    def describe(self) -> str:
        return f"{self.label} ({self.name})"


FIELDS: tuple[Field, ...] = (
    Field(
        "manufacturingLocationId",
        COMPONENT,
        "Location the parts were delivered from (BPNA)",
        "bpna",
        True,
    ),
    Field("integrationLevel", COMPONENT, "Integration level (E/E)", "text", False),
    Field("customerPartId", COMPONENT, "Customer part ID", "text", True, from_data=True),
    Field("sizeOfProductionLot", PERIOD, "Size of the production lot", "quantity", True),
    Field("deliveryNoteNumber", PERIOD, "Delivery note number", "text", True),
    Field("packageNumber", PERIOD, "Package number", "text", True),
    Field("deliveryPlace", PERIOD, "Delivery place (unloading point)", "text", True),
    Field("deliveryDate", PERIOD, "Delivery date", "timestamp", True),
    Field("numberOfPartsPerDeliveryNote", PERIOD, "Parts per delivery note", "quantity", True),
    Field("productionDate", PERIOD, "Production date", "timestamp", True, from_data=True),
    Field("numberOfPartsPerPackage", PERIOD, "Parts per package", "quantity", True),
    Field("orderNumber", PERIOD, "Order number (just in sequence)", "text", False),
    Field("xPosition", LOCATION, "X position in the small load carrier", "text", False),
    Field("yPosition", LOCATION, "Y position in the small load carrier", "text", False),
    Field("smallLoadCarrierLayer", LOCATION, "Layer of the small load carrier", "text", False),
)
FIELDS_BY_NAME = {f.name: f for f in FIELDS}
# Filled from our data only: the user cannot give them.
LOCAL_IDENTIFIERS = "localIdentifiers"


class CompositionError(ValueError):
    """The block information cannot be composed; ``problems`` lists every reason, each a
    sentence a user can act on."""

    def __init__(self, problems: Sequence[str]):
        self.problems = list(problems)
        super().__init__(
            "The block notification cannot be created:\n" + "\n".join(f"- {p}" for p in problems)
        )


@dataclass
class ComposedPart:
    """One part's entry of ``blockInformations``, and where each of its values came from."""

    part: PartRow
    entry: dict[str, Any]
    sources: dict[str, str] = field(default_factory=dict)


def part_label(part: PartRow) -> str:
    """The part as a person recognizes it: its serial, lot or JIS label and its Catena-X ID."""
    label = instance_id(part.local_identifiers or {}, part.kind) or part.manufacturer_part_id
    return f"{label} ({part.global_asset_id})" if label else part.global_asset_id


# -- values ----------------------------------------------------------------------------------


def spec_timestamp(value: str) -> str:
    """An ISO 8601 date or date and time in the form the API's Timestamp pattern accepts.

    A date alone becomes that day at ``00:00:00``, without a time zone (which the pattern
    allows); a date and time keeps its time, fraction and zone. Raises ``ValueError``.
    """
    value = value.strip()
    if _DATE_ONLY.match(value):
        result = date.fromisoformat(value).isoformat() + "T00:00:00"
    else:
        result = datetime.fromisoformat(value).isoformat()
    if not SPEC_TIMESTAMP.match(result):
        raise ValueError(f"{value!r} cannot be sent as an API timestamp")
    return result


def _user_value(spec: Field, value: Any) -> Any:
    """A value the user gave, checked and in the API's form; raises ``ValueError`` with a
    reason a user understands."""
    if spec.kind == "quantity":
        if not isinstance(value, Mapping):
            raise ValueError("must be a quantity with quantityValue and itemUnit")
        number, unit = value.get("quantityValue"), value.get("itemUnit")
        if isinstance(number, bool) or not isinstance(number, int | float):
            raise ValueError("needs a number as quantityValue")
        if unit not in ITEM_UNITS:
            raise ValueError(f"has the unit {unit!r}, which is not a Catena-X item unit")
        return {"itemUnit": unit, "quantityValue": number}
    if not isinstance(value, str) or not value.strip():
        raise ValueError("must be a text that is not empty")
    value = value.strip()
    if spec.kind == "bpna" and not _BPNA.match(value):
        raise ValueError(f"must be a BPNA (BPNA and 12 letters or digits), not {value!r}")
    if spec.kind == "timestamp":
        try:
            return spec_timestamp(value)
        except ValueError:
            raise ValueError(
                f"must be a date (YYYY-MM-DD) or date and time, not {value!r}"
            ) from None
    return value


def data_value(spec: Field, part: PartRow) -> tuple[Any, str | None]:
    """The value our data has for the part, if any, and a note when what it has is unusable."""
    if spec.name == "customerPartId":
        value = (part.customer_part_id or "").strip()
        return (value or None), None
    if spec.name == "productionDate":
        if not part.production_date:
            return None, None
        try:
            return spec_timestamp(part.production_date), None
        except ValueError:
            return None, f"our data has {part.production_date!r}, which is not a date"
    return None, None


def local_identifiers(part: PartRow) -> list[dict[str, str]]:
    """The part's local identifiers as the API wants them. Keys the API does not know become
    ``customKey:<key>``; raises ``ValueError`` for a key that cannot become one."""
    result = []
    for key, value in (part.local_identifiers or {}).items():
        if not _LOCAL_KEY.match(key):
            if not _WORD.match(key):
                raise ValueError(key)
            key = f"customKey:{key}"
        result.append({"key": key, "value": str(value)})
    return result


# -- composing -------------------------------------------------------------------------------


def compose(
    parts: Sequence[PartRow],
    values: Mapping[str, Any],
    exceptions: Mapping[str, Mapping[str, Any]],
) -> list[ComposedPart]:
    """The block information of ``parts`` (all ACTIVE): ``values`` are the user's values for all
    parts, ``exceptions`` the user's values for single parts by Catena-X ID (as chosen).

    Raises ``CompositionError`` listing every problem: unknown fields, invalid values,
    exceptions for parts not chosen or contradicting our data, and missing required values.
    """
    problems: list[str] = []
    by_id = {p.global_asset_id: p for p in parts}

    for name in list(values) + [n for e in exceptions.values() for n in e]:
        if name not in FIELDS_BY_NAME:
            problems.append(
                f"{name} cannot be given"
                + (" (it comes from our data)" if name == LOCAL_IDENTIFIERS else "")
            )
    for part_id in exceptions:
        if part_id not in by_id:
            problems.append(f"values are given for {part_id}, which is not among the chosen parts")

    common: dict[str, Any] = {}
    invalid: set[str] = set()  # given for all parts, but not valid: reported once, not as missing
    for name, value in values.items():
        spec = FIELDS_BY_NAME.get(name)
        if spec is None or value is None:
            continue
        try:
            common[name] = _user_value(spec, value)
        except ValueError as exc:
            invalid.add(name)
            problems.append(f"{spec.describe()} {exc}")

    composed: list[ComposedPart] = []
    missing: dict[str, list[str]] = {}  # field → labels of the parts it is missing for
    notes: dict[str, list[str]] = {}
    for part in parts:
        own = exceptions.get(part.global_asset_id, {})
        result = ComposedPart(
            part, {"catenaXId": part.global_asset_id, "blockStatus": BlockStatus.ACTIVE.value}
        )
        groups: dict[str, dict[str, Any]] = {COMPONENT: {}, PERIOD: {}, LOCATION: {}}
        for spec in FIELDS:
            given = own.get(spec.name)
            exception = None
            if given is not None:
                try:
                    exception = _user_value(spec, given)
                except ValueError as exc:
                    problems.append(f"{spec.describe()} of {part_label(part)} {exc}")
                    continue
            data, note = data_value(spec, part) if spec.from_data else (None, None)
            if data is not None:
                if exception is not None and exception != data:
                    problems.append(
                        f"{spec.describe()} of {part_label(part)} comes from our data "
                        f"({data!r}) and cannot be changed here (given: {exception!r})"
                    )
                value, source = data, FROM_DATA
            elif exception is not None:
                value, source = exception, FROM_PART
            elif spec.name in common:
                value, source = common[spec.name], FROM_ALL
            else:
                if spec.required and spec.name not in invalid:
                    missing.setdefault(spec.name, []).append(part_label(part))
                    if note:
                        notes.setdefault(spec.name, []).append(f"{part_label(part)}: {note}")
                continue
            groups[spec.group][spec.name] = value
            result.sources[spec.name] = source
        try:
            groups[COMPONENT][LOCAL_IDENTIFIERS] = local_identifiers(part)
            result.sources[LOCAL_IDENTIFIERS] = FROM_DATA
        except ValueError as exc:
            problems.append(
                f"the local identifier {exc.args[0]!r} of {part_label(part)} cannot be sent: the "
                "API allows manufacturerId, partInstanceId, batchId, van or customKey:<name>, "
                "with letters, digits and _ only; correct it in our data"
            )
        result.entry[COMPONENT] = _ordered(groups[COMPONENT], COMPONENT)
        result.entry[PERIOD] = _ordered(groups[PERIOD], PERIOD)
        if groups[LOCATION]:
            result.entry[LOCATION] = _ordered(groups[LOCATION], LOCATION)
        composed.append(result)

    for name, labels in missing.items():
        spec = FIELDS_BY_NAME[name]
        where = (
            "give it once for all parts"
            if len(labels) == len(parts)
            else "give it for all parts or for each of them"
        )
        whom = (
            "for every chosen part"
            if len(labels) == len(parts)
            else f"for {len(labels)} of {len(parts)} parts: {', '.join(labels)}"
        )
        source = " and our data does not have it" if spec.from_data else ""
        problem = f"{spec.describe()} is required and missing {whom}{source}; {where}"
        if name in notes:
            problem += f" ({'; '.join(notes[name])})"
        problems.append(problem)
    if problems:
        raise CompositionError(problems)
    return composed


def _ordered(values: dict[str, Any], group: str) -> dict[str, Any]:
    """The group's fields in the API's order (local identifiers after the customer part ID)."""
    order = [f.name for f in FIELDS if f.group == group]
    if group == COMPONENT:
        order.insert(order.index("customerPartId") + 1, LOCAL_IDENTIFIERS)
    return {name: values[name] for name in order if name in values}
