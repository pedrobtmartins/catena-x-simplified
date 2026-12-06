"""Receiving block notifications and partners' updates (Block Notification API 2.0.0).

We are Tier-1. Tier-2, our supplier, sends us block notifications (inbound). Blocks we sent to
the OEM (outbound) cannot be created yet (there is no sending side), so they are stored directly.
"""

from __future__ import annotations

from datetime import UTC, datetime
from itertools import count

import pytest
import scenario
from block_payloads import PROBLEM, UNKNOWN_PART, block_entry, receive_body, update_body

from catenax_simplified.block_notifications import (
    BlockNotificationService,
    BlockStatus,
    Duplicate,
    NotificationStatus,
    partner_block_change,
    partner_notification_change,
)
from catenax_simplified.notifications import Direction, NotificationError, TransitionError
from catenax_simplified.storage import (
    BlockNotificationRepository,
    BlockNotificationRow,
    BlockPartRow,
    NotificationRepository,
    PartRow,
    init_schema,
    make_engine,
    make_session_factory,
)

CLOCK = datetime(2026, 10, 14, 12, 0, tzinfo=UTC)
_ids = count(1)


def mid() -> str:
    """A new messageId."""
    return f"9d2b7c1e-8a51-4f0e-9c44-{next(_ids):012d}"


@pytest.fixture
def sessions():
    engine = make_engine("sqlite:///:memory:")
    init_schema(engine)
    return make_session_factory(engine)


@pytest.fixture
def service(sessions):
    return BlockNotificationService(sessions, scenario.TIER1, clock=lambda: CLOCK)


def _status(service, pk: int) -> tuple[str, dict[str, str]]:
    view = service.get(pk)
    return view.notification.status, {p.row.catenax_id: p.row.block_status for p in view.parts}


def _refused(call, status_code: int, *fragments: str) -> str:
    with pytest.raises(NotificationError) as info:
        call()
    assert info.value.status_code == status_code, str(info.value)
    for fragment in fragments:
        assert fragment in str(info.value)
    return str(info.value)


def _sent_to_oem(sessions, parts: list[str], problem_id: str = "OEM-4711") -> BlockNotificationRow:
    """A block notification we sent to the OEM, as the sending side will store it."""
    with sessions.begin() as session:
        return BlockNotificationRepository(session).add(
            BlockNotificationRow(
                message_id=mid(),
                direction="outbound",
                partner_bpnl=scenario.OEM,
                problem_id=problem_id,
                status="RECEIVED",
                api_version="2.0.0",
                created_at=CLOCK,
                updated_at=CLOCK,
            ),
            [
                BlockPartRow(
                    catenax_id=p,
                    part_key=p,
                    block_status="ACTIVE",
                    data=block_entry(p),
                    updated_at=CLOCK,
                )
                for p in parts
            ],
        )


def _from_oem(message_id: str, parts, problem_id: str = "OEM-4711", **kwargs):
    return update_body(
        message_id,
        parts,
        problem_id,
        sender=scenario.OEM,
        receiver=scenario.TIER1,
        reason="Sorted out at the line.",
        **kwargs,
    )


# -- receive ---------------------------------------------------------------------------------


def test_a_received_block_notification_is_stored_with_its_parts_and_message(service, sessions):
    with sessions.begin() as session:  # CELL_1 is known locally (a partner part in our cache)
        session.add(
            PartRow(
                global_asset_id=scenario.CELL_1,
                kind="serial",
                semantic_id="urn:samm:io.catenax.serial_part:3.0.0#SerialPart",
                manufacturer_id=scenario.TIER2,
                is_own=False,
                synced_at=CLOCK,
            )
        )
    cell_1_upper = "urn:uuid:" + scenario.CELL_1.removeprefix("urn:uuid:").upper()
    entries = [block_entry(cell_1_upper), block_entry(UNKNOWN_PART)]
    message_id = mid()
    row = service.receive(receive_body(message_id, entries))

    view = service.get(row.id)
    notification = view.notification
    assert (notification.direction, notification.partner_bpnl, notification.status) == (
        "inbound",
        scenario.TIER2,
        "RECEIVED",
    )
    assert (notification.message_id, notification.problem_id, notification.api_version) == (
        message_id,
        PROBLEM,
        "2.0.0",
    )
    assert notification.problem_description == "Cells may short-circuit under vibration."
    assert [(p.row.catenax_id, p.row.block_status) for p in view.parts] == [
        (cell_1_upper, "ACTIVE"),
        (UNKNOWN_PART, "ACTIVE"),
    ]
    assert view.parts[0].row.data == entries[0]  # all the block information, as received
    # Known although written in upper case; the unknown part is accepted and marked.
    assert [p.known_locally for p in view.parts] == [True, False]
    assert view.unknown_parts == [UNKNOWN_PART]
    assert [(m.operation, m.message_id, m.notification_status) for m in view.messages] == [
        ("receive", message_id, "SENT")
    ]


def test_block_notifications_stay_out_of_the_quality_notifications(service, sessions):
    service.receive(receive_body(mid(), [block_entry(scenario.CELL_1)]))
    with sessions() as session:
        assert NotificationRepository(session).list()[1] == 0


def test_a_repeated_message_id_is_refused_with_405(service):
    message_id = mid()
    body = receive_body(message_id, [block_entry(scenario.CELL_1)])
    service.receive(body)
    _refused(lambda: service.receive(body), 405, "received before")

    update = update_body(mid(), [(scenario.CELL_1, "CANCELED")])
    service.update(update)
    _refused(lambda: service.update(update), 405)
    # The messageId of a receive cannot come back as an update either.
    reused = update_body(message_id, [(scenario.CELL_1, "CANCELED")])
    _refused(lambda: service.update(reused), 405)


def test_a_retry_with_a_new_message_id_is_accepted_and_not_stored_twice(service):
    """A sender that lost our answer sends the same notification again with a new messageId."""
    entries = [block_entry(scenario.CELL_1), block_entry(scenario.CELL_2)]
    first = service.receive(receive_body(mid(), entries))
    retry = service.receive(receive_body(mid(), entries))
    assert retry.id == first.id
    assert [m.operation for m in service.get(first.id).messages] == ["receive", "receive"]


def test_a_part_already_active_for_the_problem_is_refused(service):
    first = service.receive(
        receive_body(mid(), [block_entry(scenario.CELL_1), block_entry(scenario.CELL_2)])
    )
    first_message = first.message_id
    # Fewer parts than the first notification: not a repeat.
    _refused(
        lambda: service.receive(receive_body(mid(), [block_entry(scenario.CELL_1)])),
        422,
        scenario.CELL_1,
        first_message,
        "already ACTIVE",
    )
    # Same parts, other block information: not a repeat either.
    changed = [
        block_entry(scenario.CELL_1, integrationLevel="other"),
        block_entry(scenario.CELL_2),
    ]
    _refused(lambda: service.receive(receive_body(mid(), changed)), 422, "already ACTIVE")
    # Another problem is another block.
    other = service.receive(receive_body(mid(), [block_entry(scenario.CELL_1)], "SN-26-OTHER"))
    assert other.id != first.id


def test_a_part_can_be_blocked_again_with_a_new_notification_after_a_final_state(service):
    first = service.receive(receive_body(mid(), [block_entry(scenario.CELL_1)]))
    service.update(update_body(mid(), [(scenario.CELL_1, "CANCELED")]))
    again = service.receive(receive_body(mid(), [block_entry(scenario.CELL_1)]))
    assert again.id != first.id
    assert _status(service, again.id)[1] == {scenario.CELL_1: "ACTIVE"}
    assert _status(service, first.id)[1] == {scenario.CELL_1: "CANCELED"}


@pytest.mark.parametrize(
    ("change", "fragments"),
    [
        (lambda b: b["header"].update(receiverBpn=scenario.OEM), ["not this company"]),
        (lambda b: b["header"].update(senderBpn=scenario.TIER1), ["senderBpn is this company"]),
        (lambda b: b["content"].update(notificationStatus="CLOSED"), ["cannot be CLOSED"]),
        (lambda b: b["content"].update(blockInformations=[]), ["lists no parts"]),
        (
            lambda b: b["content"]["blockInformations"].append(
                block_entry(scenario.CELL_1.upper().replace("URN:UUID:", ""), integrationLevel="x")
            ),
            ["listed more than once", "CCCCCCCC-0000-4000-8000-000000000001"],
        ),
        (
            lambda b: b["content"]["blockInformations"].extend(
                [
                    block_entry(scenario.CELL_2, "PART_BLOCKED"),
                    block_entry(scenario.CELL_3, "CANCELED"),
                ]
            ),
            ["every part ACTIVE", f"{scenario.CELL_2} (PART_BLOCKED)", f"{scenario.CELL_3} (CAN"],
        ),
    ],
)
def test_receives_that_make_no_sense_are_refused_with_422(service, change, fragments):
    body = receive_body(mid(), [block_entry(scenario.CELL_1)])
    change(body)
    _refused(lambda: service.receive(body), 422, *fragments)


def test_a_malformed_receive_is_refused_with_400(service):
    body = receive_body(mid(), [block_entry(scenario.CELL_1)])
    del body["content"]["problemId"]
    _refused(lambda: service.receive(body), 400, "missing content.problemId")


# -- updates from the sender (we received the block notification) ---------------------------


def test_the_sender_cancels_parts(service):
    row = service.receive(
        receive_body(mid(), [block_entry(scenario.CELL_1), block_entry(scenario.CELL_2)])
    )
    # Without the urn:uuid: prefix and in upper case: the same part.
    cell_2 = scenario.CELL_2.removeprefix("urn:uuid:").upper()
    changed = service.update(update_body(mid(), [(cell_2, "CANCELED")]))
    assert [r.id for r in changed] == [row.id]
    assert _status(service, row.id) == (
        "RECEIVED",
        {scenario.CELL_1: "ACTIVE", scenario.CELL_2: "CANCELED"},
    )
    log = service.get(row.id).messages
    assert [(m.operation, m.text) for m in log] == [
        ("receive", "Cells may short-circuit under vibration."),
        ("update", "Sent by mistake."),
    ]
    # Repeating the final status changes nothing and is accepted.
    service.update(update_body(mid(), [(scenario.CELL_2, "CANCELED")]))
    assert _status(service, row.id)[1][scenario.CELL_2] == "CANCELED"


def test_the_sender_cannot_set_part_blocked_or_active(service):
    service.receive(receive_body(mid(), [block_entry(scenario.CELL_1)]))
    _refused(
        lambda: service.update(update_body(mid(), [(scenario.CELL_1, "PART_BLOCKED")])),
        422,
        "only the receiver of the block notification can set PART_BLOCKED",
    )
    service.update(update_body(mid(), [(scenario.CELL_1, "CANCELED")]))
    _refused(
        lambda: service.update(update_body(mid(), [(scenario.CELL_1, "ACTIVE")])),
        422,
        "ACTIVE is only set by the first message, never by an update",
    )


def test_an_update_applies_completely_or_not_at_all(service):
    row = service.receive(
        receive_body(mid(), [block_entry(scenario.CELL_1), block_entry(scenario.CELL_2)])
    )
    service.update(update_body(mid(), [(scenario.CELL_2, "CANCELED")]))
    message = _refused(
        lambda: service.update(
            update_body(
                mid(),
                [
                    (scenario.CELL_1, "CANCELED"),  # fine on its own
                    (scenario.CELL_2, "ACTIVE"),  # never by an update
                    (UNKNOWN_PART, "CANCELED"),  # no block
                ],
            )
        ),
        422,
        "nothing changed",
        f"{scenario.CELL_2}: ACTIVE is only set by the first message",
        f"{UNKNOWN_PART}: no block with you for this problem",
    )
    assert scenario.CELL_1 not in message
    assert _status(service, row.id)[1] == {
        scenario.CELL_1: "ACTIVE",
        scenario.CELL_2: "CANCELED",
    }
    assert len(service.get(row.id).messages) == 2  # the refused update is not logged


def test_an_update_finds_parts_by_problem_across_notifications(service):
    first = service.receive(receive_body(mid(), [block_entry(scenario.CELL_1)]))
    second = service.receive(receive_body(mid(), [block_entry(scenario.CELL_2)]))
    changed = service.update(
        update_body(mid(), [(scenario.CELL_1, "CANCELED"), (scenario.CELL_2, "CANCELED")])
    )
    assert [r.id for r in changed] == [first.id, second.id]
    for row in (first, second):
        assert set(_status(service, row.id)[1].values()) == {"CANCELED"}
        assert [m.operation for m in service.get(row.id).messages] == ["receive", "update"]


def test_the_problem_must_match(service):
    service.receive(receive_body(mid(), [block_entry(scenario.CELL_1)]))
    _refused(
        lambda: service.update(
            update_body(mid(), [(scenario.CELL_1, "CANCELED")], "sn-25-diu-2xj")
        ),
        422,
        "no block with you",
    )


def test_another_partner_cannot_change_the_block(service):
    service.receive(receive_body(mid(), [block_entry(scenario.CELL_1)]))
    _refused(
        lambda: service.update(_from_oem(mid(), [(scenario.CELL_1, "CANCELED")], PROBLEM)),
        422,
        "no block with you",
    )


def test_related_message_id_narrows_the_search(service):
    old = service.receive(receive_body(mid(), [block_entry(scenario.CELL_1)]))
    service.update(update_body(mid(), [(scenario.CELL_1, "CANCELED")]))
    new = service.receive(receive_body(mid(), [block_entry(scenario.CELL_1)]))

    # Naming the old notification: a repeat of its final status, the new block is untouched.
    changed = service.update(
        update_body(mid(), [(scenario.CELL_1, "CANCELED")], related=old.message_id)
    )
    assert [r.id for r in changed] == [old.id]
    assert _status(service, new.id)[1] == {scenario.CELL_1: "ACTIVE"}

    # A relatedMessageId we do not know is ignored: the ACTIVE block is found.
    changed = service.update(
        update_body(
            mid(), [(scenario.CELL_1, "CANCELED")], related="00000000-0000-4000-8000-000000000000"
        )
    )
    assert [r.id for r in changed] == [new.id]
    assert _status(service, new.id)[1] == {scenario.CELL_1: "CANCELED"}


def test_the_sender_closes_and_can_still_cancel_afterwards(service):
    row = service.receive(
        receive_body(mid(), [block_entry(scenario.CELL_1), block_entry(scenario.CELL_2)])
    )
    service.update(update_body(mid(), [], status="CLOSED", reason=None))
    assert _status(service, row.id) == (
        "CLOSED",
        {scenario.CELL_1: "ACTIVE", scenario.CELL_2: "ACTIVE"},  # closing blocks nothing less
    )
    service.update(update_body(mid(), [(scenario.CELL_1, "CANCELED")]))
    assert _status(service, row.id) == (
        "CLOSED",
        {scenario.CELL_1: "CANCELED", scenario.CELL_2: "ACTIVE"},
    )


def test_the_sender_cannot_acknowledge(service):
    service.receive(receive_body(mid(), [block_entry(scenario.CELL_1)]))
    _refused(
        lambda: service.update(
            update_body(mid(), [(scenario.CELL_1, "CANCELED")], status="ACKNOWLEDGED")
        ),
        422,
        "only the receiver of a block notification acknowledges it",
    )


def test_an_update_without_parts_needs_a_notification_about_the_problem(service):
    _refused(
        lambda: service.update(update_body(mid(), [], status="CLOSED", reason=None)),
        422,
        f"no block notification with you for problem {PROBLEM!r}",
    )


# -- updates from the receiver (we sent the block notification) -----------------------------


def test_the_receiver_reports_parts_blocked_and_acknowledges(service, sessions):
    sent = _sent_to_oem(sessions, [scenario.MODULE_A, scenario.MODULE_B])
    service.update(_from_oem(mid(), [(scenario.MODULE_A, "PART_BLOCKED")]))
    assert _status(service, sent.id) == (
        "ACKNOWLEDGED",  # any update from the receiver acknowledges
        {scenario.MODULE_A: "PART_BLOCKED", scenario.MODULE_B: "ACTIVE"},
    )
    service.update(_from_oem(mid(), [(scenario.MODULE_B, "CANCELED")]))
    assert _status(service, sent.id)[1] == {
        scenario.MODULE_A: "PART_BLOCKED",
        scenario.MODULE_B: "CANCELED",
    }
    _refused(
        lambda: service.update(_from_oem(mid(), [(scenario.MODULE_A, "CANCELED")])),
        422,
        "is PART_BLOCKED, a final state",
    )


def test_the_receiver_acknowledges_without_parts(service, sessions):
    sent = _sent_to_oem(sessions, [scenario.MODULE_A])
    other = _sent_to_oem(sessions, [scenario.MODULE_B])
    service.update(_from_oem(mid(), [], status="ACKNOWLEDGED", related=sent.message_id))
    assert _status(service, sent.id)[0] == "ACKNOWLEDGED"
    assert _status(service, other.id)[0] == "RECEIVED"  # narrowed by relatedMessageId


def test_the_receiver_cannot_close(service, sessions):
    _sent_to_oem(sessions, [scenario.MODULE_A])
    _refused(
        lambda: service.update(
            _from_oem(mid(), [(scenario.MODULE_A, "PART_BLOCKED")], status="CLOSED")
        ),
        422,
        "only the side that sent a block notification can close it",
    )


# -- the state models ------------------------------------------------------------------------

A, B, C = BlockStatus.ACTIVE, BlockStatus.PART_BLOCKED, BlockStatus.CANCELED
IN, OUT = Direction.INBOUND, Direction.OUTBOUND


@pytest.mark.parametrize(
    ("direction", "current", "new", "result"),
    [
        (IN, A, C, C),  # the sender cancels
        (IN, A, B, None),  # only the receiver blocks
        (OUT, A, B, B),  # the receiver blocks
        (OUT, A, C, C),  # the receiver cancels
        (IN, A, A, None),  # ACTIVE is never set by an update, not even as a repeat
        (OUT, A, A, None),
        (OUT, B, B, B),
        (IN, C, C, C),
        (OUT, B, C, None),  # final
        (OUT, C, B, None),
        (IN, C, A, None),
        (OUT, C, A, None),
    ],
)
def test_block_status_model(direction, current, new, result):
    if result is None:
        with pytest.raises(TransitionError):
            partner_block_change(direction, current, new)
    else:
        assert partner_block_change(direction, current, new) is result


S = NotificationStatus


@pytest.mark.parametrize(
    ("direction", "current", "reported", "result"),
    [
        (IN, S.RECEIVED, S.SENT, S.RECEIVED),  # informational
        (IN, S.ACKNOWLEDGED, S.CLOSED, S.CLOSED),
        (IN, S.CLOSED, S.CLOSED, S.CLOSED),
        (IN, S.RECEIVED, S.ACKNOWLEDGED, None),
        (OUT, S.SENT, S.SENT, S.ACKNOWLEDGED),
        (OUT, S.RECEIVED, S.ACKNOWLEDGED, S.ACKNOWLEDGED),
        (OUT, S.CLOSED, S.ACKNOWLEDGED, S.CLOSED),  # closed stays closed; parts may change
        (OUT, S.RECEIVED, S.CLOSED, None),
        (OUT, S.CREATED, S.ACKNOWLEDGED, None),
    ],
)
def test_notification_status_model(direction, current, reported, result):
    if result is None:
        with pytest.raises(TransitionError):
            partner_notification_change(direction, current, reported)
    else:
        assert partner_notification_change(direction, current, reported) is result


def test_duplicate_is_405():
    assert Duplicate("x").status_code == 405


# -- two requests at the same time -----------------------------------------------------------


def test_a_race_on_an_active_block_ends_in_422(service, monkeypatch):
    """Two notifications for the same part pass the check at the same time: the database's
    unique index on ACTIVE blocks refuses the second."""
    service.receive(receive_body(mid(), [block_entry(scenario.CELL_1)]))
    monkeypatch.setattr(BlockNotificationRepository, "blocks", lambda *args: [])
    _refused(
        lambda: service.receive(receive_body(mid(), [block_entry(scenario.CELL_1)])),
        422,
        "at the same time",
    )


def test_a_race_on_a_message_id_ends_in_405(service, monkeypatch):
    body = receive_body(mid(), [block_entry(scenario.CELL_1)])
    service.receive(body)
    seen = iter([False, True])  # not yet seen when checked, seen once the insert failed
    monkeypatch.setattr(BlockNotificationRepository, "message_seen", lambda *a: next(seen))
    monkeypatch.setattr(BlockNotificationRepository, "blocks", lambda *args: [])
    _refused(lambda: service.receive(body), 405, "received before")
