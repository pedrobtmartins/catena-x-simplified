"""Block notifications (Block Notification API 2.0.0 of the Traceability KIT).

- ``kit_router``: the endpoints partners call through our EDC (``/api/blocknotifications``);
- ``router``: the app's own API to block our parts at a customer (``/api/blocks``).

Both exist only with ``CXS_BLOCK_NOTIFICATIONS``: without it, partners get 404 (we offer no
block notification assets then) and the app's API answers 503.
"""

from __future__ import annotations

import contextlib
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from ..block_notifications import BlockNotificationService, BlockNotificationView
from ..block_notifications.compose import FIELDS
from ..block_notifications.messages import ITEM_UNITS
from ..block_notifications.service import Rejected
from ..notifications import NotificationError
from .notifications import kit_call
from .schemas import (
    BlockCreate,
    BlockFieldOut,
    BlockMessageOut,
    BlockNotificationListItem,
    BlockNotificationOut,
    BlockNotificationPage,
    BlockPartOut,
    BlockPlanOut,
    BlockPlanRequest,
    BlockUpdateRequest,
    CustomerOptionOut,
    NotificationSummaryOut,
    PlannedPartOut,
)


def _service(request: Request) -> BlockNotificationService:
    return request.app.state.block_notifications


def _enabled(request: Request) -> bool:
    return request.app.state.settings.block_notifications


def _offered_to_partners(request: Request) -> None:
    if not _enabled(request):
        raise HTTPException(status_code=404, detail="block notifications are not offered")


def _available(request: Request) -> None:
    if not _enabled(request):
        raise HTTPException(
            status_code=503,
            detail="block notifications are off (CXS_BLOCK_NOTIFICATIONS)",
        )


ServiceDep = Annotated[BlockNotificationService, Depends(_service)]


# -- Block Notification API (called by partners) ---------------------------------------------

kit_router = APIRouter(
    prefix="/api/blocknotifications",
    tags=["Block Notification API"],
    dependencies=[Depends(_offered_to_partners)],
)


@kit_router.post("/receive", status_code=201, response_class=Response)
async def receive(
    request: Request, service: ServiceDep, x_api_key: Annotated[str | None, Header()] = None
) -> Response:
    """A partner sends a new block notification (Block Notification API 2.0.0) → `201`.

    `400` malformed, `405` a `messageId` received before, `422` not acceptable: not for us, a
    part not ACTIVE or listed twice, or a part already ACTIVE for this problem from the sender.
    Parts unknown locally are accepted.
    """
    await kit_call(request, x_api_key, service.receive)
    return Response(status_code=201)


@kit_router.post("/update", status_code=201, response_class=Response)
async def update(
    request: Request, service: ServiceDep, x_api_key: Annotated[str | None, Header()] = None
) -> Response:
    """A partner changes block statuses of parts, or the block notification's status → `201`.

    `400` malformed, `405` a `messageId` received before, `422` refused as a whole, naming every
    part without a block for this problem or with a change the partner may not make.
    """
    await kit_call(request, x_api_key, service.update)
    return Response(status_code=201)


# -- the app's own API -----------------------------------------------------------------------

router = APIRouter(
    prefix="/api/blocks", tags=["block notifications"], dependencies=[Depends(_available)]
)


def _raise(exc: NotificationError) -> None:
    if isinstance(exc, Rejected):
        detail = {"message": exc.message, "problems": exc.problems}
        raise HTTPException(status_code=exc.status_code, detail=detail) from exc
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def _out(view: BlockNotificationView) -> BlockNotificationOut:
    return BlockNotificationOut(
        **BlockNotificationOut.model_validate(view.notification).model_dump(
            exclude={"parts", "messages", "actions", "block_feedback_agreed"}
        ),
        parts=[
            BlockPartOut(
                id=p.row.id,
                catenax_id=p.row.catenax_id,
                block_status=p.row.block_status,
                known_locally=p.known_locally,
                local_part_id=p.part.global_asset_id if p.part is not None else None,
                allowed=view.allowed.get(p.row.id, []),
                data=p.row.data,
                sources=p.row.sources,
                local_only=p.row.local_only,
            )
            for p in view.parts
        ],
        messages=[BlockMessageOut.model_validate(m) for m in view.messages],
        actions=view.actions,
        block_feedback_agreed=view.block_feedback_agreed,
    )


@router.get("", response_model=BlockNotificationPage)
def list_block_notifications(
    service: ServiceDep,
    direction: Annotated[str | None, Query(pattern="^(inbound|outbound)$")] = None,
    open_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> BlockNotificationPage:
    """Received (`direction=inbound`) or sent (`outbound`) block notifications, most recently
    updated first (as `/api/notifications`), with `open_only` those not closed."""
    rows, total = service.list(direction, open_only, limit, offset)
    items = [
        BlockNotificationListItem(
            **BlockNotificationListItem.model_validate(row).model_dump(exclude={"parts"}),
            parts=counts,
        )
        for row, counts in rows
    ]
    return BlockNotificationPage(items=items, total=total, limit=limit, offset=offset)


@router.get("/summary", response_model=NotificationSummaryOut)
def block_summary(service: ServiceDep) -> NotificationSummaryOut:
    """Open block notifications per direction, and received ones not acknowledged yet (the same
    counts as `/api/notifications/summary`)."""
    return NotificationSummaryOut(**service.summary())


@router.post("/plan", response_model=BlockPlanOut)
def plan(body: BlockPlanRequest, service: ServiceDep) -> BlockPlanOut:
    """What a block notification about these parts of ours would be, before creating it: the
    customer that received them (from our data; choose with `customer` when there are several),
    what our data gives for each part, the fields the user must give, problem ID suggestions
    from the quality notifications the customer sent us, and what prevents it. Nothing is
    stored."""
    result = service.plan(body.parts, body.customer)
    return BlockPlanOut(
        parts=[PlannedPartOut.model_validate(p) for p in result.parts],
        customers=[CustomerOptionOut.model_validate(c) for c in result.customers],
        customer=result.customer,
        problems=result.problems,
        fields=[BlockFieldOut.model_validate(f) for f in FIELDS],
        item_units=sorted(ITEM_UNITS),
    )


@router.post("", response_model=BlockNotificationOut, status_code=201)
async def create(body: BlockCreate, service: ServiceDep) -> BlockNotificationOut:
    """Creates a block notification about parts of ours for the customer that received them
    (per our data), every part ACTIVE, and sends it when `send` is set. Values our data does not
    have come from `values` (for all parts) and `exceptions` (per part); nothing else is filled
    in. `422` lists every problem (`detail.problems`). A failed delivery keeps the draft, with
    the error in `last_error`."""
    if body.send and not service.can_send:
        raise HTTPException(status_code=503, detail="no EDC configured")
    try:
        row = service.create(
            body.parts,
            body.problem_id,
            body.problem_description,
            body.values.given(),
            {part: values.given() for part, values in body.exceptions.items()},
            customer=body.customer,
            expected_response_by=body.expected_response_by,
        )
    except NotificationError as exc:
        _raise(exc)
    if body.send:
        # A failed delivery leaves the draft, with the error in last_error.
        with contextlib.suppress(NotificationError):
            await run_in_threadpool(service.send, row.id)
    return _out(service.get(row.id))


@router.get("/{pk}", response_model=BlockNotificationOut)
def get_block_notification(pk: int, service: ServiceDep) -> BlockNotificationOut:
    """A block notification (sent or received) with its parts, where each sent value came
    from, and the messages exchanged."""
    try:
        return _out(service.get(pk))
    except NotificationError as exc:
        _raise(exc)


@router.post("/{pk}/send", response_model=BlockNotificationOut)
async def send(pk: int, service: ServiceDep) -> BlockNotificationOut:
    """Sends a draft through the EDC to the customer's `ReceiveBlockNotification` asset
    (Block Notification API 2.0.0). On failure it stays a draft with the error (`502`)."""
    try:
        await run_in_threadpool(service.send, pk)
    except NotificationError as exc:
        _raise(exc)
    return _out(service.get(pk))


@router.post("/{pk}/update", response_model=BlockNotificationOut)
async def update_parts(
    pk: int, body: BlockUpdateRequest, service: ServiceDep
) -> BlockNotificationOut:
    """Changes block statuses of parts and/or closes the block notification, and tells the
    partner through its `UpdateBlockNotification` asset (2.0.0).

    As the receiver: `PART_BLOCKED` or `CANCELED`; PART_BLOCKED is only sent to the partner if it
    agreed to that feedback (`block_feedback_agreed` on the partner), otherwise it is kept here
    (`local_only`). As the sender: `CANCELED`, and `close`. No status goes back, ACTIVE is never
    set, and repeats are refused: `422` lists every problem (`detail.problems`). Nothing changes
    unless the partner accepted the update (`502` with the error otherwise)."""
    try:
        await run_in_threadpool(service.change, pk, body.parts, body.close, body.reason)
    except NotificationError as exc:
        _raise(exc)
    return _out(service.get(pk))


@router.delete("/{pk}", status_code=204, response_class=Response)
def discard(pk: int, service: ServiceDep) -> Response:
    """Discards a draft that was never delivered."""
    try:
        service.discard(pk)
    except NotificationError as exc:
        _raise(exc)
    return Response(status_code=204)
