"""Block notifications with direct partners (Block Notification API 2.0.0): sending them to our
customers, receiving them from our suppliers, and both sides' updates.

Sending: the user picks our parts; the customer they went to comes from our data (usage
relations), never from a typed BPNL. The block information is composed from our data and the
user's values (``compose``), stored as a draft and sent through the EDC to the customer's
``ReceiveBlockNotification`` asset in 2.0.0. The draft keeps its ``messageId`` across delivery
attempts, so a partner that answers a retry with 405 already has it.

Receiving:

A block is identified per part by the partner, the problem (``problemId``, the customer's
reference, compared exactly) and the part's Catena-X ID (compared in one form, see
``part_key``); at most one block per such key is ACTIVE. A partner's update finds its parts by
that key; a ``relatedMessageId`` naming a block notification's first message only narrows the
search. An update applies completely or not at all.

Answers, as the API defines them: 201 accepted, 400 malformed, 405 a ``messageId`` received
before, 422 not acceptable for what it means (not for us, a part listed twice, a status the
partner may not set, a part the update names that has no block). Parts unknown in the local
cache are accepted: parts to be blocked are usually in stock, not yet built into anything we
know of, and refusing a block would keep it from everyone.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from ..aspects.ids import normalize_global_asset_id
from ..dataspace import DataspaceError
from ..dataspace.edc import Partner
from ..dataspace.notification_assets import BLOCK_ASSET_TYPES
from ..dataspace.notifications import NotificationRejected, NotificationSender
from ..notifications.messages import (
    MessageFormatError,
    NotificationType,
    new_uuid,
    timestamp,
)
from ..notifications.service import (
    Conflict,
    DeliveryFailed,
    Invalid,
    Malformed,
    NotFound,
    NotificationError,
    Unavailable,
)
from ..notifications.states import Direction, TransitionError
from ..storage import (
    BlockMessageRow,
    BlockNotificationRepository,
    BlockNotificationRow,
    BlockPartRow,
    NotificationRepository,
    PartnerRepository,
    PartRepository,
    PartRow,
)
from .compose import (
    FIELDS,
    LOCAL_IDENTIFIERS,
    CompositionError,
    compose,
    data_value,
    local_identifiers,
    part_label,
)
from .messages import (
    API_VERSIONS,
    PROBLEM_ID_MAX_LENGTH,
    TEXT_MAX_LENGTH,
    BlockMessage,
    BlockStatus,
    NotificationStatus,
    Operation,
    PartBlock,
    build_receive,
    build_update,
    parse_block_message,
    part_key,
)
from .states import (
    local_block_change,
    local_notification_change,
    partner_block_change,
    partner_notification_change,
)

log = logging.getLogger(__name__)


class Duplicate(NotificationError):
    """A message with this ``messageId`` was received before (HTTP 405, as the API defines)."""

    status_code = 405


class Rejected(Invalid):
    """A block notification or an update of ours cannot be made as asked (HTTP 422);
    ``problems`` lists every reason, each a sentence the user can act on."""

    def __init__(
        self, problems: Sequence[str], message: str = "The block notification cannot be created"
    ):
        self.problems = list(problems)
        self.message = message
        super().__init__(f"{message}:\n" + "\n".join(f"- {p}" for p in self.problems))


def _as_partner_knows(block: BlockPartRow) -> BlockStatus:
    """A part's block status as the partner knows it: PART_BLOCKED we kept to ourselves (no
    feedback agreed) is still ACTIVE for the partner, who may for instance cancel it."""
    return BlockStatus.ACTIVE if block.local_only else BlockStatus(block.block_status)


@dataclass(frozen=True)
class ProblemSuggestion:
    """A problem ID to suggest: the ID of a quality notification the customer sent us."""

    problem_id: str  # the quality notification's notificationId
    type: str  # investigation
    status: str
    description: str | None
    created_at: datetime
    # The chosen parts it is about (its affected items among them).
    concerns: list[str]


@dataclass
class PlannedPart:
    """A chosen part: what our data has for its block information, who received it, what the
    user still has to give, or why it cannot be blocked."""

    global_asset_id: str
    label: str
    customers: list[str] = field(default_factory=list)
    from_data: dict[str, Any] = field(default_factory=dict)
    needs: list[str] = field(default_factory=list)  # required fields the user must give
    problem: str | None = None


@dataclass
class CustomerOption:
    """A customer that received some of the chosen parts, per our data."""

    bpnl: str
    name: str | None
    parts: list[str]
    suggestions: list[ProblemSuggestion]


@dataclass
class BlockPlan:
    """What a block notification about the chosen parts would be: one customer, the parts, the
    values our data gives, and the problems that prevent it."""

    parts: list[PlannedPart]
    customers: list[CustomerOption]
    customer: str | None
    problems: list[str]


@dataclass(frozen=True)
class BlockedPart:
    """A part of a block notification, with the cached part it is, if we know it."""

    row: BlockPartRow
    part: PartRow | None

    @property
    def known_locally(self) -> bool:
        return self.part is not None


@dataclass(frozen=True)
class BlockNotificationView:
    """A block notification with its parts and message log, and what we may do with it: the
    notification's actions (``send`` and ``discard`` for a draft, ``close``) and, per part
    (by ``id``), the block statuses we may set. Both follow the state rules that are enforced
    when we act (``states``), so they never offer what would be refused."""

    notification: BlockNotificationRow
    parts: list[BlockedPart]
    messages: list[BlockMessageRow]
    actions: list[str] = field(default_factory=list)
    allowed: dict[int, list[str]] = field(default_factory=dict)
    # The partner agreed to be told about PART_BLOCKED (matters when we received it).
    block_feedback_agreed: bool = False

    @property
    def unknown_parts(self) -> list[str]:
        """Catena-X IDs of the parts not in the local cache."""
        return [p.row.catenax_id for p in self.parts if not p.known_locally]


def _aware(value: datetime) -> datetime:
    """A datetime with a time zone; one without is taken as UTC, as the API's timestamps are."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _parse_time(value: str) -> datetime:
    return _aware(datetime.fromisoformat(value))


def _our_options(
    row: BlockNotificationRow, parts: Sequence[BlockPartRow]
) -> tuple[list[str], dict[int, list[str]]]:
    """What we may do with a block notification, by trying the state rules we act by."""
    direction, status = Direction(row.direction), NotificationStatus(row.status)
    if direction is Direction.OUTBOUND and status is NotificationStatus.CREATED:
        return ["send", "discard"], {}
    actions: list[str] = []
    try:
        local_notification_change(direction, status, close=True)
        actions.append("close")
    except TransitionError:
        pass
    allowed: dict[int, list[str]] = {}
    for part in parts:
        options = []
        for target in (BlockStatus.PART_BLOCKED, BlockStatus.CANCELED):
            try:
                local_block_change(direction, BlockStatus(part.block_status), target)
                options.append(target.value)
            except TransitionError:
                pass
        allowed[part.id] = options
    return actions, allowed


def _listed_twice(parts: Sequence[PartBlock]) -> list[str]:
    seen: set[str] = set()
    twice = []
    for part in parts:
        if part.key in seen:
            twice.append(part.catenax_id)
        seen.add(part.key)
    return twice


class BlockNotificationService:
    """Block notifications received from partners and partners' updates of block statuses."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        own_bpnl: str,
        sender: NotificationSender | None = None,
        configured_connectors: Mapping[str, str] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        id_factory: Callable[[], str] = new_uuid,
    ):
        self._sessions = session_factory
        self._own_bpnl = own_bpnl
        self._sender = sender
        self._connectors = dict(configured_connectors or {})
        self._clock = clock
        self._new_id = id_factory

    @property
    def can_send(self) -> bool:
        """Whether a sender (an EDC, or development mode) is configured."""
        return self._sender is not None

    # -- reading -----------------------------------------------------------------------------

    def get(self, pk: int) -> BlockNotificationView:
        """A block notification by its local ID, with which of its parts are cached locally;
        raises ``NotFound``."""
        with self._sessions() as session:
            repository = BlockNotificationRepository(session)
            row = repository.get(pk)
            if row is None:
                raise NotFound("block notification not found")
            parts = repository.parts(pk)
            cached = self._cached_parts(session, parts)
            partner = PartnerRepository(session).get(row.partner_bpnl)
            actions, allowed = _our_options(row, parts)
            return BlockNotificationView(
                notification=row,
                parts=[BlockedPart(p, cached.get(p.part_key)) for p in parts],
                messages=list(repository.messages(pk)),
                actions=actions,
                allowed=allowed,
                block_feedback_agreed=bool(partner and partner.block_feedback_agreed),
            )

    def list(
        self,
        direction: str | None = None,
        open_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[tuple[BlockNotificationRow, dict[str, int]]], int]:
        """A page of block notifications, most recently updated first, each with how many of its
        parts have each block status; and the total."""
        with self._sessions() as session:
            repository = BlockNotificationRepository(session)
            rows, total = repository.list(
                direction=direction, open_only=open_only, limit=limit, offset=offset
            )
            counts = repository.part_counts([r.id for r in rows])
            return [(r, counts[r.id]) for r in rows], total

    def summary(self) -> dict[str, int]:
        """Open block notifications per direction, and received ones not acknowledged yet."""
        with self._sessions() as session:
            return BlockNotificationRepository(session).counts()

    @staticmethod
    def _cached_parts(session: Session, parts: Sequence[BlockPartRow]) -> dict[str, PartRow]:
        """Cached parts by ``part_key``. Looks up the ID as written and in lower case, both by
        the primary key, rather than comparing every cached ID in lower case."""
        forms = {p.part_key: (normalize_global_asset_id(p.catenax_id), p.part_key) for p in parts}
        found = PartRepository(session).get_parts({f for pair in forms.values() for f in pair})
        cached = {}
        for key, pair in forms.items():
            for form in pair:
                if form in found:
                    cached[key] = found[form]
                    break
        return cached

    # -- sending: choosing parts, customer and problem ---------------------------------------

    def _customers(self, parts: PartRepository, gid: str) -> list[str]:
        """The partners our data says received the part: the owners of the parents it went
        into (usage relations)."""
        partners = [r.business_partner for r in parts.parents(gid)]
        return [p for p in dict.fromkeys(partners) if p and p != self._own_bpnl]

    def _resolve(
        self, session: Session, ids: Sequence[str]
    ) -> tuple[list[PartRow], dict[str, list[str]], list[PlannedPart], list[str]]:
        """The chosen parts that are ours, the customers of each, every chosen part as planned,
        and the problems (unknown, not ours, no customer, chosen twice)."""
        repository = PartRepository(session)
        wanted = [normalize_global_asset_id(i) for i in ids]
        cached = repository.get_parts(wanted)
        problems: list[str] = []
        twice = sorted({i for i in wanted if wanted.count(i) > 1})
        if twice:
            problems.append(f"parts chosen more than once: {', '.join(twice)}")
        own: list[PartRow] = []
        customers: dict[str, list[str]] = {}
        planned: list[PlannedPart] = []
        for gid in dict.fromkeys(wanted):
            part = cached.get(gid)
            if part is None:
                planned.append(PlannedPart(gid, gid, problem=f"{gid} is not in our data"))
                problems.append(planned[-1].problem)
                continue
            label = part_label(part)
            if not part.is_own:
                maker = f" (made by {part.manufacturer_id})" if part.manufacturer_id else ""
                planned.append(PlannedPart(gid, label, problem=f"{label} is not our part{maker}"))
                problems.append(planned[-1].problem)
                continue
            item = PlannedPart(gid, label, customers=self._customers(repository, gid))
            for spec in FIELDS:
                value = data_value(spec, part)[0] if spec.from_data else None
                if value is not None:
                    item.from_data[spec.name] = value
                elif spec.required:
                    item.needs.append(spec.name)
            try:
                item.from_data[LOCAL_IDENTIFIERS] = local_identifiers(part)
            except ValueError as exc:
                item.problem = f"the local identifier {exc.args[0]!r} of {label} cannot be sent"
                problems.append(item.problem)
            if not item.customers:
                item.problem = f"our data shows no customer that received {label}"
                problems.append(item.problem)
            planned.append(item)
            own.append(part)
            customers[gid] = item.customers
        return own, customers, planned, problems

    @staticmethod
    def _customer(
        chosen: str | None, customers: Mapping[str, list[str]], labels: Mapping[str, str]
    ) -> tuple[str | None, str | None]:
        """The one customer the notification goes to, and the problem if there is none."""
        every = list(dict.fromkeys(c for cs in customers.values() for c in cs))
        if chosen is not None:
            if chosen not in every:
                return None, f"our data shows no chosen part that went to {chosen}"
            others = [labels[g] for g, cs in customers.items() if cs and chosen not in cs]
            if others:
                return None, (
                    f"according to our data these parts did not go to {chosen}: "
                    + ", ".join(others)
                )
            return chosen, None
        if len(every) > 1:
            split = "; ".join(
                f"{c}: " + ", ".join(labels[g] for g, cs in customers.items() if c in cs)
                for c in every
            )
            return None, (
                "the parts went to several customers, and a block notification goes to one "
                f"(its problem ID is that customer's reference): choose one ({split})"
            )
        return (every[0] if every else None), None

    def _suggestions(
        self, session: Session, customer: str, gids: Sequence[str]
    ) -> list[ProblemSuggestion]:
        """Problem IDs to suggest for this customer: the quality investigations it sent us
        (not alerts), those about the chosen parts first, then open ones, newest first."""
        rows, _ = NotificationRepository(session).list(
            direction=Direction.INBOUND.value,
            type=NotificationType.INVESTIGATION.value,
            partner_bpnl=customer,
            limit=200,
        )
        keys = {part_key(g): g for g in gids}
        suggestions = [
            ProblemSuggestion(
                problem_id=row.notification_id,
                type=row.type,
                status=row.status,
                description=row.description,
                created_at=row.created_at,
                concerns=[
                    keys[k] for k in dict.fromkeys(map(part_key, row.affected_items)) if k in keys
                ],
            )
            for row in rows
        ]
        suggestions.sort(key=lambda s: s.created_at, reverse=True)
        suggestions.sort(key=lambda s: (not s.concerns, s.status == "CLOSED"))
        return suggestions[:20]

    def plan(self, ids: Sequence[str], customer: str | None = None) -> BlockPlan:
        """What a block notification about these parts would be: the customer (from our data),
        what our data gives for each part, what the user must give, the problem ID suggestions
        and everything that prevents it. Nothing is stored."""
        with self._sessions() as session:
            _, customers, planned, problems = self._resolve(session, ids)
            labels = {p.global_asset_id: p.label for p in planned}
            chosen, problem = self._customer(customer, customers, labels)
            if problem:
                problems.append(problem)
            names = {
                p.bpnl: p.name
                for p in (PartnerRepository(session).get(c) for c in self._all(customers))
                if p is not None
            }
            options = [
                CustomerOption(
                    bpnl=c,
                    name=names.get(c),
                    parts=[g for g, cs in customers.items() if c in cs],
                    suggestions=self._suggestions(
                        session, c, [g for g, cs in customers.items() if c in cs]
                    ),
                )
                for c in self._all(customers)
            ]
            return BlockPlan(parts=planned, customers=options, customer=chosen, problems=problems)

    @staticmethod
    def _all(customers: Mapping[str, list[str]]) -> list[str]:
        return list(dict.fromkeys(c for cs in customers.values() for c in cs))

    # -- sending: drafts -------------------------------------------------------------------

    def create(
        self,
        ids: Sequence[str],
        problem_id: str,
        problem_description: str,
        values: Mapping[str, Any],
        exceptions: Mapping[str, Mapping[str, Any]] | None = None,
        customer: str | None = None,
        expected_response_by: datetime | None = None,
    ) -> BlockNotificationRow:
        """A draft block notification (CREATED) about our parts ``ids`` to the customer our data
        says received them (``customer`` chooses among several). Every part is ACTIVE.

        Raises ``Rejected`` listing every problem: parts that are not ours or went to no or
        another customer, a missing problem ID or description, missing or invalid values,
        parts already ACTIVE for this problem and customer.
        """
        problems: list[str] = []
        if not ids:
            raise Rejected(["choose at least one part"])
        problem_id = (problem_id or "").strip()
        if not problem_id:
            problems.append(
                "the problem ID is required: the customer's reference of the problem (see the "
                "suggestions from the quality notifications the customer sent us)"
            )
        elif len(problem_id) > PROBLEM_ID_MAX_LENGTH:
            problems.append(f"the problem ID is longer than {PROBLEM_ID_MAX_LENGTH} characters")
        problem_description = (problem_description or "").strip()
        if not problem_description:
            problems.append("the problem description is required: why the parts must be blocked")
        elif len(problem_description) > TEXT_MAX_LENGTH:
            problems.append(f"the problem description is longer than {TEXT_MAX_LENGTH} characters")
        exceptions = {normalize_global_asset_id(k): v for k, v in (exceptions or {}).items()}
        now = self._clock()
        if expected_response_by is not None and _aware(expected_response_by) <= now:
            problems.append(
                f"the expected response date {timestamp(expected_response_by)} is in the past: "
                "it must be after the block notification is sent"
            )
        with self._sessions.begin() as session:
            own, customers, planned, part_problems = self._resolve(session, ids)
            problems += part_problems
            labels = {p.global_asset_id: p.label for p in planned}
            chosen, problem = self._customer(customer, customers, labels)
            if problem:
                problems.append(problem)
            chosen_ids = set(labels)
            problems += [
                f"values are given for {gid}, which is not among the chosen parts"
                for gid in exceptions
                if gid not in chosen_ids
            ]
            refused = {p.global_asset_id for p in planned if p.problem}
            composable = [p for p in own if p.global_asset_id not in refused]
            try:
                composed = compose(
                    composable,
                    values,
                    {g: v for g, v in exceptions.items() if g in {p.global_asset_id for p in own}},
                )
            except CompositionError as exc:
                problems += exc.problems
                composed = []
            repository = BlockNotificationRepository(session)
            if chosen and problem_id:
                active = [
                    b
                    for b in repository.blocks(
                        chosen, problem_id, [part_key(p.global_asset_id) for p in own]
                    )
                    if b.direction == Direction.OUTBOUND and b.block_status == BlockStatus.ACTIVE
                ]
                if active:
                    problems.append(
                        f"already ACTIVE for problem {problem_id!r} with {chosen} (draft or "
                        "sent): "
                        + ", ".join(
                            labels.get(normalize_global_asset_id(b.catenax_id), b.catenax_id)
                            for b in active
                        )
                    )
            if problems or chosen is None:
                raise Rejected(problems or ["our data shows no customer for the chosen parts"])
            try:
                return repository.add(
                    BlockNotificationRow(
                        message_id=self._new_id(),
                        direction=Direction.OUTBOUND.value,
                        partner_bpnl=chosen,
                        problem_id=problem_id,
                        status=NotificationStatus.CREATED.value,
                        problem_description=problem_description,
                        expected_response_by=timestamp(expected_response_by)
                        if expected_response_by
                        else None,
                        created_at=now,
                        updated_at=now,
                    ),
                    [
                        BlockPartRow(
                            catenax_id=c.part.global_asset_id,
                            part_key=part_key(c.part.global_asset_id),
                            block_status=BlockStatus.ACTIVE.value,
                            data=c.entry,
                            sources=c.sources,
                            updated_at=now,
                        )
                        for c in composed
                    ],
                )
            except IntegrityError:
                raise Rejected(
                    [
                        f"a block notification about these parts and problem {problem_id!r} was "
                        "created at the same time"
                    ]
                ) from None

    def discard(self, pk: int) -> None:
        """Deletes a draft that was never delivered."""
        with self._sessions.begin() as session:
            repository = BlockNotificationRepository(session)
            row = self._outbound(repository, pk)
            if row.status != NotificationStatus.CREATED:
                raise Invalid(f"only drafts can be discarded (status is {row.status})")
            repository.delete(row)

    @staticmethod
    def _outbound(repository: BlockNotificationRepository, pk: int) -> BlockNotificationRow:
        row = repository.get(pk)
        if row is None:
            raise NotFound("block notification not found")
        if row.direction != Direction.OUTBOUND:
            raise Invalid("this block notification was sent to us")
        return row

    def _partner(self, session: Session, bpnl: str) -> Partner:
        stored = PartnerRepository(session).get(bpnl)
        address = (stored.connector_address if stored else None) or self._connectors.get(bpnl)
        if not address:
            raise Invalid(
                f"no connector address known for {bpnl} "
                "(set it with PUT /api/partners/{bpnl} or CXS_PARTNER_CONNECTORS)"
            )
        return Partner(bpnl=bpnl, connector_address=address)

    def send(self, pk: int) -> BlockNotificationRow:
        """Sends a draft to the customer's ``ReceiveBlockNotification`` asset (2.0.0): CREATED →
        SENT, then RECEIVED once the customer answers with success. A failed delivery puts the
        draft back to CREATED with the error, so it can be sent again (with the same
        ``messageId``: a 405 to a retry means the customer has it already)."""
        with self._sessions.begin() as session:
            repository = BlockNotificationRepository(session)
            row = self._outbound(repository, pk)
            if row.status != NotificationStatus.CREATED:
                raise Invalid(f"only drafts can be sent (status is {row.status})")
            if self._sender is None:
                raise Unavailable("no EDC configured")
            partner = self._partner(session, row.partner_bpnl)
            retry = row.last_error is not None
            sending = self._clock()
            sent_at = timestamp(sending)
            if row.expected_response_by and _parse_time(row.expected_response_by) <= sending:
                raise Invalid(
                    f"the expected response date {row.expected_response_by} is not after the "
                    f"sending time {sent_at}: discard this draft and create it again with a "
                    "later date"
                )
            # Built (and read back by the parser) before the status changes, so that an error
            # in it leaves the draft as it was; it is then exactly what is sent and logged.
            try:
                body = build_receive(
                    message_id=row.message_id,
                    sender_bpn=self._own_bpnl,
                    receiver_bpn=row.partner_bpnl,
                    sent_at=sent_at,
                    problem_id=row.problem_id,
                    problem_description=row.problem_description,
                    expected_response_by=row.expected_response_by,
                    entries=[p.data for p in repository.parts(pk)],
                )
            except MessageFormatError as exc:
                raise Invalid(f"the draft would not be a valid block notification: {exc}") from exc
            row.status = NotificationStatus.SENT.value
            row.updated_at = self._clock()

        def build(version: str) -> dict[str, Any]:
            if version not in API_VERSIONS:
                raise DataspaceError(f"Block Notification API {version} is not supported")
            return body

        error: DataspaceError | None = None
        version = API_VERSIONS[0]
        try:
            version = self._sender.send(
                partner, BLOCK_ASSET_TYPES["receive"], build, versions=API_VERSIONS
            )
        except DataspaceError as exc:
            if not (retry and isinstance(exc, NotificationRejected) and exc.status_code == 405):
                error = exc
        with self._sessions.begin() as session:
            repository = BlockNotificationRepository(session)
            row = self._outbound(repository, pk)
            row.updated_at = self._clock()
            if error is not None:
                row.status = NotificationStatus.CREATED.value
                row.last_error = str(error)[:2000]
            else:
                row.status = NotificationStatus.RECEIVED.value
                row.api_version = version
                row.sent_at = sent_at
                row.last_error = None
                repository.log(
                    BlockMessageRow(
                        notification_pk=row.id,
                        direction=Direction.OUTBOUND.value,
                        operation=Operation.RECEIVE.value,
                        partner_bpnl=row.partner_bpnl,
                        message_id=row.message_id,
                        notification_status=NotificationStatus.SENT.value,
                        text=row.problem_description,
                        at=self._clock(),
                        payload=body,
                    )
                )
        if error is not None:
            raise DeliveryFailed(str(error)) from error
        return row

    # -- updates we send (both sides) ------------------------------------------------------

    def change(
        self,
        pk: int,
        parts: Mapping[str, BlockStatus | str],
        close: bool = False,
        reason: str | None = None,
    ) -> BlockNotificationRow:
        """An update of ours: new block statuses of parts (Catena-X ID → status) and/or, as the
        side that sent the notification, closing it.

        The same rules as for a partner's update decide who may set what (``states``); we also
        refuse repeats. PART_BLOCKED is sent to the partner only if it agreed to that feedback
        (``block_feedback_agreed``); otherwise it is kept here (``local_only``) and, if nothing
        else is to be told, no message is sent. A message goes to the partner's
        ``UpdateBlockNotification`` asset (2.0.0), and nothing changes here unless the partner
        accepted it. Raises ``Rejected`` listing every problem.
        """
        if not parts and not close:
            raise Rejected(
                ["name the parts to change, or close the notification"], "The update cannot be made"
            )
        reason = (reason or "").strip() or None
        if reason and len(reason) > TEXT_MAX_LENGTH:
            raise Rejected(
                [f"the reason is longer than {TEXT_MAX_LENGTH} characters"],
                "The update cannot be made",
            )
        problems: list[str] = []
        with self._sessions() as session:
            repository = BlockNotificationRepository(session)
            row = repository.get(pk)
            if row is None:
                raise NotFound("block notification not found")
            direction = Direction(row.direction)
            by_key = {p.part_key: p for p in repository.parts(pk)}
            changes: list[tuple[BlockPartRow, BlockStatus]] = []
            seen: set[str] = set()
            for catenax_id, requested in parts.items():
                key = part_key(catenax_id)
                block = by_key.get(key)
                if block is None:
                    problems.append(f"{catenax_id} is not a part of this block notification")
                    continue
                if key in seen:
                    problems.append(f"{catenax_id} is named more than once")
                    continue
                seen.add(key)
                try:
                    status = BlockStatus(requested)
                except ValueError:
                    problems.append(f"{catenax_id}: {requested!r} is not a block status")
                    continue
                try:
                    current = BlockStatus(block.block_status)
                    changes.append((block, local_block_change(direction, current, status)))
                except TransitionError as exc:  # a ValueError too: caught on its own
                    problems.append(f"{block.catenax_id}: {exc}")
            try:
                new_status, reported = local_notification_change(
                    direction, NotificationStatus(row.status), close
                )
            except TransitionError as exc:
                problems.append(str(exc))
            if problems:
                raise Rejected(problems, "The update cannot be made")

            stored = PartnerRepository(session).get(row.partner_bpnl)
            feedback = bool(stored and stored.block_feedback_agreed)
            # PART_BLOCKED is told only with the partner's agreement; everything else always.
            told = [(b, s) for b, s in changes if s is not BlockStatus.PART_BLOCKED or feedback]
            kept = [(b, s) for b, s in changes if s is BlockStatus.PART_BLOCKED and not feedback]
            body = None
            if told or close:
                if self._sender is None:
                    raise Unavailable("no EDC configured")
                partner = self._partner(session, row.partner_bpnl)
                try:
                    body = build_update(
                        message_id=self._new_id(),
                        sender_bpn=self._own_bpnl,
                        receiver_bpn=row.partner_bpnl,
                        sent_at=timestamp(self._clock()),
                        related_message_id=row.message_id,
                        notification_status=reported,
                        problem_id=row.problem_id,
                        update_reason=reason,
                        parts=[(b.catenax_id, s) for b, s in told],
                    )
                except MessageFormatError as exc:
                    raise Invalid(f"the update would not be valid: {exc}") from exc
            else:
                new_status = NotificationStatus(row.status)  # nothing told, nothing acknowledged
            expected = {b.id: b.block_status for b, _ in changes}
            expected_status = row.status

        error: DataspaceError | None = None
        if body is not None:
            try:
                self._sender.send(
                    partner,
                    BLOCK_ASSET_TYPES["update"],
                    lambda version: body,
                    versions=API_VERSIONS,
                )
            except DataspaceError as exc:
                error = exc
        now = self._clock()
        with self._sessions.begin() as session:
            repository = BlockNotificationRepository(session)
            row = repository.get(pk)
            if error is not None:
                row.last_error = str(error)[:2000]
                row.updated_at = now
            else:
                current = {b.id: b for b in repository.parts(pk)}
                if row.status != expected_status or any(
                    current[i].block_status != s for i, s in expected.items()
                ):
                    raise Conflict("the block notification changed meanwhile; reload it")
                for block, status in told:
                    current[block.id].block_status = status.value
                    current[block.id].local_only = False
                    current[block.id].updated_at = now
                for block, status in kept:
                    current[block.id].block_status = status.value
                    current[block.id].local_only = True
                    current[block.id].updated_at = now
                row.status = new_status.value
                row.last_error = None
                row.updated_at = now
                if body is not None:
                    repository.log(
                        BlockMessageRow(
                            notification_pk=row.id,
                            direction=Direction.OUTBOUND.value,
                            operation=Operation.UPDATE.value,
                            partner_bpnl=row.partner_bpnl,
                            message_id=body["header"]["messageId"],
                            notification_status=reported.value,
                            text=reason,
                            at=now,
                            payload=body,
                        )
                    )
        if error is not None:
            raise DeliveryFailed(str(error)) from error
        return row

    # -- partner requests (Block Notification API) -------------------------------------------

    @staticmethod
    def _parse(body: Any, operation: Operation) -> BlockMessage:
        try:
            return parse_block_message(body, operation)
        except MessageFormatError as exc:
            raise Malformed(str(exc)) from exc

    def _check_parties(self, message: BlockMessage) -> None:
        if message.header.receiver_bpn != self._own_bpnl:
            raise Invalid(f"receiverBpn {message.header.receiver_bpn} is not this company")
        if message.header.sender_bpn == self._own_bpnl:
            raise Invalid("senderBpn is this company")

    def _log(
        self,
        repository: BlockNotificationRepository,
        row: BlockNotificationRow,
        message: BlockMessage,
    ) -> None:
        repository.log(
            BlockMessageRow(
                notification_pk=row.id,
                direction=Direction.INBOUND.value,
                operation=message.operation.value,
                partner_bpnl=message.header.sender_bpn,
                message_id=message.header.message_id,
                notification_status=message.notification_status.value,
                text=message.text,
                at=self._clock(),
                payload=dict(message.raw),
            )
        )

    def receive(self, body: Any) -> BlockNotificationRow:
        """``POST …/receive`` — a partner sends a new block notification.

        Every part must be ACTIVE and listed once. A part that already has an ACTIVE block from
        this partner for this problem is refused (422), unless the message repeats that
        notification exactly (same parts, same block information, all still ACTIVE): a sender
        retrying after a lost answer, with a new ``messageId``, gets 201 and nothing is stored
        twice.
        """
        message = self._parse(body, Operation.RECEIVE)
        self._check_parties(message)
        if message.notification_status in (
            NotificationStatus.ACKNOWLEDGED,
            NotificationStatus.CLOSED,
        ):
            raise Invalid(f"a new block notification cannot be {message.notification_status.value}")
        if not message.parts:
            raise Invalid("the block notification lists no parts")
        twice = _listed_twice(message.parts)
        if twice:
            raise Invalid(f"parts listed more than once: {', '.join(twice)}")
        not_active = [
            f"{p.catenax_id} ({p.block_status.value})"
            for p in message.parts
            if p.block_status is not BlockStatus.ACTIVE
        ]
        if not_active:
            raise Invalid(
                "a new block notification sets every part ACTIVE; not: " + ", ".join(not_active)
            )
        try:
            row, repeat = self._store(message)
        except IntegrityError:
            # Another request stored the same message, or an overlapping block, meanwhile.
            with self._sessions() as session:
                if BlockNotificationRepository(session).message_seen(
                    message.header.sender_bpn, message.header.message_id
                ):
                    raise Duplicate("this messageId was received before") from None
            raise Invalid(
                "overlaps a block notification received at the same time; send it again"
            ) from None
        view = self.get(row.id)
        log.warning(
            "%s block notification from %s for problem %r: %d parts, %d not found locally",
            "repeated" if repeat else "received",
            message.header.sender_bpn,
            message.problem_id,
            len(view.parts),
            len(view.unknown_parts),
        )
        return row

    def _store(self, message: BlockMessage) -> tuple[BlockNotificationRow, bool]:
        header, now = message.header, self._clock()
        with self._sessions.begin() as session:
            repository = BlockNotificationRepository(session)
            if repository.message_seen(header.sender_bpn, header.message_id):
                raise Duplicate("this messageId was received before")
            active = [
                b
                for b in repository.blocks(
                    header.sender_bpn, message.problem_id, [p.key for p in message.parts]
                )
                if b.direction == Direction.INBOUND and b.block_status == BlockStatus.ACTIVE
            ]
            if active:
                existing = self._repeated(repository, message, active)
                if existing is None:
                    first = repository.get_many({b.notification_pk for b in active})
                    names = ", ".join(
                        f"{b.catenax_id} (message {first[b.notification_pk].message_id})"
                        for b in active
                    )
                    raise Invalid(
                        f"already ACTIVE for problem {message.problem_id!r} from you: {names}"
                    )
                self._log(repository, existing, message)
                return existing, True
            row = repository.add(
                BlockNotificationRow(
                    message_id=header.message_id,
                    direction=Direction.INBOUND.value,
                    partner_bpnl=header.sender_bpn,
                    problem_id=message.problem_id,
                    status=NotificationStatus.RECEIVED.value,
                    problem_description=message.text,
                    sent_at=header.sent_at,
                    expected_response_by=header.expected_response_by,
                    related_message_id=header.related_message_id,
                    api_version=API_VERSIONS[0],
                    created_at=now,
                    updated_at=now,
                ),
                [
                    BlockPartRow(
                        catenax_id=p.catenax_id,
                        part_key=p.key,
                        block_status=p.block_status.value,
                        data=dict(p.data),
                        updated_at=now,
                    )
                    for p in message.parts
                ],
            )
            self._log(repository, row, message)
            return row, False

    @staticmethod
    def _repeated(
        repository: BlockNotificationRepository,
        message: BlockMessage,
        active: Sequence[BlockPartRow],
    ) -> BlockNotificationRow | None:
        """The notification this message repeats exactly, if it does."""
        if len({b.notification_pk for b in active}) != 1:
            return None
        pk = active[0].notification_pk
        stored = {p.part_key: p for p in repository.parts(pk)}
        sent = {p.key: p for p in message.parts}
        if stored.keys() != sent.keys():
            return None
        for key, part in stored.items():
            if part.block_status != BlockStatus.ACTIVE or part.data != dict(sent[key].data):
                return None
        return repository.get(pk)

    def update(self, body: Any) -> list[BlockNotificationRow]:
        """``POST …/update`` — a partner changes block statuses of parts, the notification's
        status, or both. Returns the notifications it concerned.

        Each listed part must have a block with this partner for this problem (the ACTIVE one
        if there is one) that the partner may change as asked; otherwise nothing changes and the
        answer (422) names every part that failed. Without parts, the update concerns the
        notification named by ``relatedMessageId``, or else every notification with this
        partner about this problem (to acknowledge or close them).
        """
        message = self._parse(body, Operation.UPDATE)
        self._check_parties(message)
        header, now = message.header, self._clock()
        twice = _listed_twice(message.parts)
        if twice:
            raise Invalid(f"parts listed more than once: {', '.join(twice)}")
        with self._sessions.begin() as session:
            repository = BlockNotificationRepository(session)
            if repository.message_seen(header.sender_bpn, header.message_id):
                raise Duplicate("this messageId was received before")
            narrowed = None
            if header.related_message_id:
                named = repository.by_first_message(header.sender_bpn, header.related_message_id)
                if named is not None and named.problem_id == message.problem_id:
                    narrowed = named.id

            changes: list[tuple[BlockPartRow, BlockStatus]] = []
            failures: list[str] = []
            blocks = repository.blocks(
                header.sender_bpn, message.problem_id, [p.key for p in message.parts]
            )
            if narrowed is not None:
                blocks = [b for b in blocks if b.notification_pk == narrowed]
            for part in message.parts:
                candidates = [b for b in blocks if b.part_key == part.key]
                try:
                    changes.append(self._change(candidates, part.block_status))
                except TransitionError as exc:
                    failures.append(f"{part.catenax_id}: {exc}")
            if failures:
                raise Invalid(
                    f"update refused, nothing changed (problem {message.problem_id!r}): "
                    + "; ".join(failures)
                )

            if message.parts:
                pks = {block.notification_pk for block, _ in changes}
            elif narrowed is not None:
                pks = {narrowed}
            else:
                pks = {n.id for n in repository.by_problem(header.sender_bpn, message.problem_id)}
            if not pks:
                raise Invalid(f"no block notification with you for problem {message.problem_id!r}")
            notifications = repository.get_many(pks)
            statuses = {}
            for pk, row in notifications.items():
                try:
                    statuses[pk] = partner_notification_change(
                        Direction(row.direction),
                        NotificationStatus(row.status),
                        message.notification_status,
                    )
                except TransitionError as exc:
                    raise Invalid(f"update refused, nothing changed: {exc}") from exc

            for block, status in changes:
                if block.block_status != status or block.local_only:
                    block.block_status = status.value
                    block.local_only = False
                    block.updated_at = now
            for pk, row in sorted(notifications.items()):
                row.status = statuses[pk].value
                row.updated_at = now
                self._log(repository, row, message)
            return [notifications[pk] for pk in sorted(notifications)]

    @staticmethod
    def _change(
        candidates: Sequence[BlockPartRow], requested: BlockStatus
    ) -> tuple[BlockPartRow, BlockStatus]:
        """The block an update of a part changes, and its new status: the ACTIVE block (as the
        partner knows it) if there is one, else (only a repeat of a final status is possible
        then) the newest."""
        if not candidates:
            raise TransitionError("no block with you for this problem")
        active = [b for b in candidates if _as_partner_knows(b) == BlockStatus.ACTIVE]
        error: TransitionError | None = None
        for block in reversed(active or candidates):
            try:
                return block, partner_block_change(
                    Direction(block.direction), _as_partner_knows(block), requested
                )
            except TransitionError as exc:
                error = error or exc
        assert error is not None
        raise error
