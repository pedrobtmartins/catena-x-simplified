"""Composing the block information of our parts: from our data and the user's values only."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from block_payloads import assert_valid

from catenax_simplified.block_notifications.compose import (
    FROM_ALL,
    FROM_DATA,
    FROM_PART,
    CompositionError,
    compose,
    local_identifiers,
    spec_timestamp,
)
from catenax_simplified.storage import PartRow

ENTRY_SCHEMA = "urn_samm_io.catenax.block_notification_data_2.0.0_PartBlockingInformationEntity"
SERIAL = "urn:uuid:aaaaaaaa-aaaa-4bbb-8ccc-000000000001"
BATCH = "urn:uuid:bbbbbbbb-aaaa-4bbb-8ccc-000000000001"
JIS = "urn:uuid:aaaaaaaa-aaaa-4bbb-8ccc-000000000002"

# Everything the user has to give when our data has the customer part ID and production date.
USER_VALUES = {
    "manufacturingLocationId": "BPNA000000000T1A",
    "sizeOfProductionLot": {"quantityValue": 500, "itemUnit": "unit:piece"},
    "deliveryNoteNumber": "LS-2026-0815",
    "packageNumber": "PKG-0001",
    "deliveryPlace": "Gate 4",
    "deliveryDate": "2026-10-07",
    "numberOfPartsPerDeliveryNote": {"quantityValue": 40, "itemUnit": "unit:piece"},
    "numberOfPartsPerPackage": {"quantityValue": 8, "itemUnit": "unit:piece"},
}


def _part(gid: str, kind: str = "serial", **fields) -> PartRow:
    values = dict(
        global_asset_id=gid,
        kind=kind,
        semantic_id="urn:samm:io.catenax.serial_part:3.0.0#SerialPart",
        manufacturer_id="BPNL000000000T1A",
        is_own=True,
        manufacturer_part_id="BM-48V-12S",
        customer_part_id="OEM-BAT-0815",
        local_identifiers={"partInstanceId": "MOD-2026-0001"},
        production_date="2026-01-15T10:00:00",
        synced_at=datetime(2026, 10, 14, tzinfo=UTC),
    )
    values.update(fields)
    return PartRow(**values)


def _batch() -> PartRow:
    """A batch: the Batch aspect has no customer part ID."""
    return _part(
        BATCH,
        "batch",
        customer_part_id=None,
        local_identifiers={"batchId": "L-2026-12", "manufacturerId": "BPNL000000000T1A"},
        production_date="2026-01-02",
    )


def _jis() -> PartRow:
    return _part(
        JIS,
        "jis",
        local_identifiers={
            "manufacturerId": "BPNL000000000T1A",
            "jisNumber": "JIS-T1-000001",
            "parentOrderNumber": "OEM-ORD-2026-0001",
            "jisCallDate": "2026-02-14",
        },
        production_date="2026-02-15",
    )


def _problems(parts, values, exceptions=None) -> list[str]:
    with pytest.raises(CompositionError) as info:
        compose(parts, values, exceptions or {})
    return info.value.problems


def test_our_data_and_the_users_values_make_a_valid_entry():
    [result] = compose([_part(SERIAL)], USER_VALUES, {})
    assert_valid(result.entry, ENTRY_SCHEMA)
    assert result.entry == {
        "catenaXId": SERIAL,
        "blockStatus": "ACTIVE",
        "componentLevelContainment": {
            "manufacturingLocationId": "BPNA000000000T1A",
            "customerPartId": "OEM-BAT-0815",
            "localIdentifiers": [{"key": "partInstanceId", "value": "MOD-2026-0001"}],
        },
        "periodAndVolumeLevelContainment": {
            "sizeOfProductionLot": {"itemUnit": "unit:piece", "quantityValue": 500},
            "deliveryNoteNumber": "LS-2026-0815",
            "packageNumber": "PKG-0001",
            "deliveryPlace": "Gate 4",
            "deliveryDate": "2026-10-07T00:00:00",
            "numberOfPartsPerDeliveryNote": {"itemUnit": "unit:piece", "quantityValue": 40},
            "productionDate": "2026-01-15T10:00:00",
            "numberOfPartsPerPackage": {"itemUnit": "unit:piece", "quantityValue": 8},
        },
    }
    assert result.sources == {
        "manufacturingLocationId": FROM_ALL,
        "customerPartId": FROM_DATA,
        "localIdentifiers": FROM_DATA,
        "sizeOfProductionLot": FROM_ALL,
        "deliveryNoteNumber": FROM_ALL,
        "packageNumber": FROM_ALL,
        "deliveryPlace": FROM_ALL,
        "deliveryDate": FROM_ALL,
        "numberOfPartsPerDeliveryNote": FROM_ALL,
        "productionDate": FROM_DATA,
        "numberOfPartsPerPackage": FROM_ALL,
    }


def test_exceptions_per_part_win_over_the_values_for_all():
    serial, jis = compose(
        [_part(SERIAL), _jis()],
        {**USER_VALUES, "orderNumber": "7334663"},
        {JIS: {"packageNumber": "PKG-0002", "xPosition": "F", "yPosition": "10"}},
    )
    for result in (serial, jis):
        assert_valid(result.entry, ENTRY_SCHEMA)
    assert serial.entry["periodAndVolumeLevelContainment"]["packageNumber"] == "PKG-0001"
    assert jis.entry["periodAndVolumeLevelContainment"]["packageNumber"] == "PKG-0002"
    assert jis.sources["packageNumber"] == FROM_PART
    assert jis.sources["orderNumber"] == FROM_ALL
    assert jis.entry["locationInTheContainer"] == {"xPosition": "F", "yPosition": "10"}
    assert "locationInTheContainer" not in serial.entry  # only what was given


def test_jis_identifiers_and_dates_are_converted_and_nothing_else():
    [result] = compose([_jis()], USER_VALUES, {})
    assert_valid(result.entry, ENTRY_SCHEMA)
    assert result.entry["componentLevelContainment"]["localIdentifiers"] == [
        {"key": "manufacturerId", "value": "BPNL000000000T1A"},
        {"key": "customKey:jisNumber", "value": "JIS-T1-000001"},
        {"key": "customKey:parentOrderNumber", "value": "OEM-ORD-2026-0001"},
        {"key": "customKey:jisCallDate", "value": "2026-02-14"},
    ]
    # A date alone becomes that day at midnight, with no time zone made up.
    assert result.entry["periodAndVolumeLevelContainment"]["productionDate"] == (
        "2026-02-15T00:00:00"
    )
    # The JIS parent order number is not taken as the order number: the API does not say so.
    assert "orderNumber" not in result.entry["periodAndVolumeLevelContainment"]


def test_a_value_our_data_lacks_comes_from_the_user():
    batch, serial = compose(
        [_batch(), _part(SERIAL)], {**USER_VALUES, "customerPartId": "OEM-CELL-LOT"}, {}
    )
    assert batch.entry["componentLevelContainment"]["customerPartId"] == "OEM-CELL-LOT"
    assert batch.sources["customerPartId"] == FROM_ALL
    # For the serial part our data has it, and wins over a value for all parts.
    assert serial.entry["componentLevelContainment"]["customerPartId"] == "OEM-BAT-0815"
    assert serial.sources["customerPartId"] == FROM_DATA


def test_an_exception_that_contradicts_our_data_is_refused():
    problems = _problems([_part(SERIAL)], USER_VALUES, {SERIAL: {"customerPartId": "OTHER"}})
    assert problems == [
        "Customer part ID (customerPartId) of MOD-2026-0001 "
        f"({SERIAL}) comes from our data ('OEM-BAT-0815') and cannot be changed here "
        "(given: 'OTHER')"
    ]
    # The same value is no contradiction.
    compose([_part(SERIAL)], USER_VALUES, {SERIAL: {"customerPartId": "OEM-BAT-0815"}})


def test_missing_values_are_reported_together_in_sentences():
    values = {k: v for k, v in USER_VALUES.items() if k not in ("deliveryNoteNumber",)}
    del values["manufacturingLocationId"]
    problems = _problems(
        [_batch(), _part(SERIAL)],
        values,
        {SERIAL: {"manufacturingLocationId": "BPNA000000000T1A"}},
    )
    assert problems == [
        "Location the parts were delivered from (BPNA) (manufacturingLocationId) is required "
        f"and missing for 1 of 2 parts: L-2026-12 ({BATCH}); give it for all parts or for "
        "each of them",
        "Customer part ID (customerPartId) is required and missing for 1 of 2 parts: "
        f"L-2026-12 ({BATCH}) and our data does not have it; give it for all parts or for "
        "each of them",
        "Delivery note number (deliveryNoteNumber) is required and missing for every chosen "
        "part; give it once for all parts",
    ]


def test_a_production_date_our_data_has_wrong_is_named():
    problems = _problems([_part(SERIAL, production_date="Q1/2026")], USER_VALUES)
    assert problems == [
        "Production date (productionDate) is required and missing for every chosen part and "
        "our data does not have it; give it once for all parts "
        f"(MOD-2026-0001 ({SERIAL}): our data has 'Q1/2026', which is not a date)"
    ]
    [result] = compose(
        [_part(SERIAL, production_date="Q1/2026")],
        {**USER_VALUES, "productionDate": "2026-01-15"},
        {},
    )
    assert result.sources["productionDate"] == FROM_ALL


@pytest.mark.parametrize(
    ("values", "problem"),
    [
        (
            {"manufacturingLocationId": "BPNS00000000T1S1"},
            "Location the parts were delivered from (BPNA) (manufacturingLocationId) must be a "
            "BPNA (BPNA and 12 letters or digits), not 'BPNS00000000T1S1'",
        ),
        (
            {"sizeOfProductionLot": {"quantityValue": 500, "itemUnit": "pieces"}},
            "Size of the production lot (sizeOfProductionLot) has the unit 'pieces', which is "
            "not a Catena-X item unit",
        ),
        (
            {"deliveryDate": "07.10.2026"},
            "Delivery date (deliveryDate) must be a date (YYYY-MM-DD) or date and time, not "
            "'07.10.2026'",
        ),
        (
            {"packageNumber": "  "},
            "Package number (packageNumber) must be a text that is not empty",
        ),
        ({"localIdentifiers": []}, "localIdentifiers cannot be given (it comes from our data)"),
        ({"colour": "red"}, "colour cannot be given"),
    ],
)
def test_invalid_values_are_refused_once(values, problem):
    assert _problems([_part(SERIAL)], {**USER_VALUES, **values}) == [problem]


def test_values_for_a_part_not_chosen_are_refused():
    assert _problems([_part(SERIAL)], USER_VALUES, {JIS: {"packageNumber": "P"}}) == [
        f"values are given for {JIS}, which is not among the chosen parts"
    ]


def test_a_local_identifier_key_the_api_cannot_take_is_refused():
    part = _part(SERIAL, local_identifiers={"serial-no": "1"})
    with pytest.raises(ValueError, match="serial-no"):
        local_identifiers(part)
    [problem] = _problems([part], USER_VALUES)
    assert "the local identifier 'serial-no'" in problem
    assert "correct it in our data" in problem


@pytest.mark.parametrize(
    ("value", "sent"),
    [
        ("2026-02-15", "2026-02-15T00:00:00"),
        ("2026-02-15T10:00:00", "2026-02-15T10:00:00"),
        ("2026-02-15T10:00:00Z", "2026-02-15T10:00:00+00:00"),
        ("2026-02-15T10:00:00.250+02:00", "2026-02-15T10:00:00.250000+02:00"),
        ("2024-10-07T10:15+00:00", "2024-10-07T10:15:00+00:00"),  # the API's own example
    ],
)
def test_timestamps_are_sent_in_the_apis_form(value, sent):
    assert spec_timestamp(value) == sent
    assert_valid(sent, "urn_samm_org.eclipse.esmf.samm_characteristic_2.1.0_Timestamp")


@pytest.mark.parametrize("value", ["15.02.2026", "2026-02-30", "", "2026-02-15T25:00:00"])
def test_what_is_not_a_date_is_refused(value):
    with pytest.raises(ValueError):
        spec_timestamp(value)
