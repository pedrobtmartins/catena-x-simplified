"""The block notification state models: who may change what, in an update either side sends.

The same rules judge a partner's update and one we send; only the side differs. The sender is
the side that sent the block notification (the supplier), the receiver the side that received
it (the customer).

Each part has a block status (the KIT's block status model):

- ``ACTIVE`` is set by the sender in the first message only: an update never sets it;
- ``ACTIVE → PART_BLOCKED`` only by the receiver;
- ``ACTIVE → CANCELED`` by the sender or the receiver;
- ``PART_BLOCKED`` and ``CANCELED`` are final: to block a part again, the sender sends a new block
  notification.

A partner repeating a part's current status changes nothing and is accepted (a retry); we do not
send such repeats (``local_block_change`` refuses them).

The notification has its own status: only the sender closes it, the receiver acknowledges it,
and any update from the receiver counts as acknowledging. Closing does not touch the parts: a
block stays in force until it is canceled, so block statuses may still change after ``CLOSED``.
"""

from __future__ import annotations

from enum import StrEnum

from ..notifications.states import Direction, TransitionError
from .messages import BlockStatus, NotificationStatus

FINAL = frozenset({BlockStatus.PART_BLOCKED, BlockStatus.CANCELED})


class Role(StrEnum):
    """A side of a block notification."""

    SENDER = "sender"  # sent the block notification (the supplier)
    RECEIVER = "receiver"  # received it (the customer)


# What each side may set on a part in an update.
MAY_SET = {
    Role.SENDER: frozenset({BlockStatus.CANCELED}),
    Role.RECEIVER: frozenset({BlockStatus.PART_BLOCKED, BlockStatus.CANCELED}),
}

_RANK = {
    NotificationStatus.CREATED: 0,
    NotificationStatus.SENT: 1,
    NotificationStatus.RECEIVED: 2,
    NotificationStatus.ACKNOWLEDGED: 3,
    NotificationStatus.CLOSED: 4,
}


def role(direction: Direction, *, ours: bool) -> Role:
    """Our role (``ours``) or the partner's in a block notification of this direction
    (``OUTBOUND``: we sent it)."""
    we_sent_it = direction is Direction.OUTBOUND
    return Role.SENDER if we_sent_it == ours else Role.RECEIVER


def check_block_change(who: Role, current: BlockStatus, new: BlockStatus) -> BlockStatus:
    """The part's block status once ``who`` sets ``new``; ``current`` if it repeats it.

    Raises ``TransitionError``: ``ACTIVE`` in an update, a status this side may not set, or any
    change of a final status (no status goes back).
    """
    if new is BlockStatus.ACTIVE:
        raise TransitionError("ACTIVE is only set by the first message, never by an update")
    if new not in MAY_SET[who]:
        raise TransitionError("only the receiver of the block notification can set PART_BLOCKED")
    if new == current:
        return current
    if current in FINAL:
        raise TransitionError(f"is {current}, a final state: it cannot change to {new}")
    return new


def partner_block_change(
    direction: Direction, current: BlockStatus, new: BlockStatus
) -> BlockStatus:
    """The part's block status after the partner's update; ``direction`` is our side of the
    block notification. A repeat is accepted and changes nothing."""
    return check_block_change(role(direction, ours=False), current, new)


def local_block_change(direction: Direction, current: BlockStatus, new: BlockStatus) -> BlockStatus:
    """The part's block status after an update we send; a repeat is refused, as there would be
    nothing to send."""
    result = check_block_change(role(direction, ours=True), current, new)
    if result == current:
        raise TransitionError(f"is already {current}")
    return result


def partner_notification_change(
    direction: Direction, current: NotificationStatus, reported: NotificationStatus
) -> NotificationStatus:
    """The notification's status after a partner's update that reports ``reported``.

    From the sender (we received the notification): ``CLOSED`` closes it, ``ACKNOWLEDGED`` is
    not theirs to set, anything else is informational. From the receiver (we sent it):
    ``CLOSED`` is not theirs to set, anything else acknowledges the notification unless it is
    acknowledged or closed already.
    """
    if direction is Direction.INBOUND:
        if reported is NotificationStatus.ACKNOWLEDGED:
            raise TransitionError("only the receiver of a block notification acknowledges it")
        if reported is NotificationStatus.CLOSED:
            return NotificationStatus.CLOSED
        return current
    if reported is NotificationStatus.CLOSED:
        raise TransitionError("only the side that sent a block notification can close it")
    if current is NotificationStatus.CREATED:
        raise TransitionError("the block notification has not been sent yet")
    if _RANK[current] < _RANK[NotificationStatus.ACKNOWLEDGED]:
        return NotificationStatus.ACKNOWLEDGED
    return current


def local_notification_change(
    direction: Direction, current: NotificationStatus, close: bool
) -> tuple[NotificationStatus, NotificationStatus]:
    """For an update we send: (the notification's status here afterwards, the
    ``notificationStatus`` the message reports).

    Only the sender closes, once. As the receiver we report ``ACKNOWLEDGED`` (an update from the
    receiver acknowledges); as the sender ``SENT``, or ``CLOSED`` once closed. Raises
    ``TransitionError``.
    """
    if current is NotificationStatus.CREATED:
        raise TransitionError("the block notification has not been sent yet (discard the draft)")
    if close:
        if direction is Direction.INBOUND:
            raise TransitionError("only the side that sent a block notification can close it")
        if current is NotificationStatus.CLOSED:
            raise TransitionError("the block notification is closed already")
        return NotificationStatus.CLOSED, NotificationStatus.CLOSED
    if direction is Direction.OUTBOUND:
        closed = current is NotificationStatus.CLOSED
        return current, NotificationStatus.CLOSED if closed else NotificationStatus.SENT
    acknowledged = _RANK[current] >= _RANK[NotificationStatus.ACKNOWLEDGED]
    return (
        current if acknowledged else NotificationStatus.ACKNOWLEDGED,
        NotificationStatus.ACKNOWLEDGED,
    )
