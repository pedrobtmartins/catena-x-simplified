"""The partner health check with block notifications on: the partner's block notification
assets, by its role, in Block Notification API 2.0.0, judged apart from the connector and from
the quality notifications."""

from __future__ import annotations

import pytest
import scenario
from fakes import FakeReader, FakeRegistry
from fastapi.testclient import TestClient

from catenax_simplified.api import create_app
from catenax_simplified.config import Settings
from catenax_simplified.dataspace.edc import DCT_TYPE_KEYS, Partner
from catenax_simplified.dataspace.health import (
    CheckStep,
    DirectHealthChecker,
    EdcHealthChecker,
    notification_types,
)
from catenax_simplified.dataspace.partners import DTR_ASSET_TYPE
from catenax_simplified.notifications import NotificationType
from catenax_simplified.traceability.partner_health import (
    block_notifications_status,
    notifications_status,
    overall_status,
)

TAXONOMY = "https://w3id.org/catenax/taxonomy#"
RECEIVE_BLOCK, UPDATE_BLOCK = (
    f"{TAXONOMY}ReceiveBlockNotification",
    f"{TAXONOMY}UpdateBlockNotification",
)
RECEIVE_ALERT = NotificationType.ALERT.asset_type("receive")
UPDATE_INVESTIGATION = NotificationType.INVESTIGATION.asset_type("update")
CUSTOMER = Partner(scenario.OEM, "https://edc.oem/api/v1/dsp")


def test_the_block_assets_follow_the_partners_role():
    # A customer receives our block notifications and our updates of them; a supplier only our
    # updates of its block notifications.
    assert notification_types(["customer"], block_notifications=True) == [
        RECEIVE_ALERT,
        UPDATE_INVESTIGATION,
        RECEIVE_BLOCK,
        UPDATE_BLOCK,
    ]
    assert notification_types(["supplier"], block_notifications=True)[2:] == [UPDATE_BLOCK]
    assert notification_types([], block_notifications=True)[4:] == [RECEIVE_BLOCK, UPDATE_BLOCK]
    # Off (the default): the quality notification assets only.
    assert notification_types(["customer"]) == [RECEIVE_ALERT, UPDATE_INVESTIGATION]


def _dataset(asset_id: str, version: str) -> dict:
    return {"@id": asset_id, "@type": "dcat:Dataset", "cx-common:version": version}


class Consumer:
    """The OEM's catalog: the registry, the quality assets, ReceiveBlockNotification in 1.0.0
    and 2.0.0, but UpdateBlockNotification only in 1.0.0, which is not compatible."""

    CATALOG = {
        DTR_ASSET_TYPE: [_dataset("dtr", "3.0")],
        RECEIVE_ALERT: [_dataset("alert", "2.0.0")],
        UPDATE_INVESTIGATION: [_dataset("investigation", "2.0.0")],
        RECEIVE_BLOCK: [_dataset("block-1", "1.0.0"), _dataset("block-2", "2.0.0")],
        UPDATE_BLOCK: [_dataset("block-update-1", "1.0.0")],
    }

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
        condition = filter_expression[0]
        datasets = []
        if condition["operandLeft"] == DCT_TYPE_KEYS[0]:
            datasets = self.CATALOG.get(condition["operandRight"], [])
        return {"@id": "catalog", "dcat:dataset": datasets}


def test_block_offers_are_checked_in_2_0_0_and_judged_on_their_own():
    steps = EdcHealthChecker(Consumer(), accepted_policies=None).check(
        CUSTOMER, "catalog", notification_types(["customer"], block_notifications=True)
    )
    by_key = {s.key: s for s in steps}
    assert (
        by_key["block:ReceiveBlockNotification"].status,
        by_key["block:ReceiveBlockNotification"].detail,
    ) == ("ok", "Block Notification API 2.0.0")
    assert (
        by_key["block:UpdateBlockNotification"].status,
        by_key["block:UpdateBlockNotification"].detail,
    ) == (
        "warn",
        "no compatible version (offered: 1.0.0)",
    )
    assert by_key["notification:ReceiveQualityAlertNotification"].detail == (
        "Notification API 2.0.0"
    )
    # The optional use case changes neither the connector's status nor the quality one's.
    assert overall_status(steps) == "healthy"
    assert notifications_status(steps) == "ready"
    assert block_notifications_status(steps) == "incomplete"


def test_without_block_steps_the_block_status_is_unchecked():
    steps = [CheckStep("discovery", "Connector discovery", "ok", "")]
    assert block_notifications_status(steps) == "unchecked"


def test_development_mode_skips_the_block_offers_under_their_own_keys():
    checker = DirectHealthChecker({}, session=None)
    checker._get = lambda url, **params: (True, "answered")
    steps = checker.check(
        CUSTOMER, "catalog", notification_types(["customer"], block_notifications=True)
    )
    keys = {s.key: s.status for s in steps}
    assert keys["block:ReceiveBlockNotification"] == "skipped"
    assert keys["block:UpdateBlockNotification"] == "skipped"


class RecordingChecker:
    """Answers every offer with ok, except UpdateBlockNotification, which is missing."""

    def __init__(self):
        self.types: list[list[str]] = []

    def check(self, partner, level, notification_types):
        self.types.append(list(notification_types))
        steps = [CheckStep("discovery", "Connector discovery", "ok", "")]
        for asset_type in notification_types:
            name = asset_type.rsplit("#", 1)[-1]
            block = name.endswith("BlockNotification")
            key = f"{'block' if block else 'notification'}:{name}"
            missing = name == "UpdateBlockNotification"
            steps.append(CheckStep(key, name, "warn" if missing else "ok", ""))
        return steps


@pytest.mark.parametrize("enabled", [True, False])
def test_the_app_checks_block_offers_only_with_block_notifications_on(enabled):
    checker = RecordingChecker()
    app = create_app(
        Settings(
            own_bpnl=scenario.TIER1,
            database_url="sqlite:///:memory:",
            partner_connectors={scenario.OEM: CUSTOMER.connector_address},
            block_notifications=enabled,
        ),
        registry=FakeRegistry(scenario.shells()),
        reader=FakeReader(scenario.payloads()),
        health_checker=checker,
    )
    with TestClient(app) as client:
        client.post("/api/sync", params={"wait": True})
        check = client.post(f"/api/partners/{scenario.OEM}/checks", json={"level": "catalog"})
        check = check.json()
    block_types = [t for t in checker.types[0] if t.endswith("BlockNotification")]
    if enabled:
        assert block_types == [RECEIVE_BLOCK, UPDATE_BLOCK]
        assert check["block_notifications"] == "incomplete"
    else:
        assert block_types == []
        assert check["block_notifications"] == "unchecked"
    assert (check["status"], check["notifications"]) == ("healthy", "ready")
