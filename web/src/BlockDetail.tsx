// One block notification: its status path, each part with its block status and the block
// information to find it, the actions allowed to whoever looks at it (the receiver answers per
// part: blocked or canceled; the sender cancels parts or closes it; a draft is sent or discarded)
// and the log of every message exchanged with the partner.
import { useEffect, useState } from "react";
import {
  api,
  ApiError,
  BLOCK_STATUS_LABEL,
  formatDateTime,
  type BlockData,
  type BlockMessage,
  type BlockNotificationDetail as Detail,
  type BlockPart,
  type BlockQuantity,
  type BlockStatus,
  type Health,
} from "./api";
import { CheckIcon, InfoIcon } from "./icons";
import { BlockStatusBadge, BlockTypeBadge, ErrorAlert, StatusBadge } from "./ui";

// The block notification's status path (the quality model without accept/decline).
const STEPS: { label: string; statuses: Detail["status"][] }[] = [
  { label: "Draft", statuses: ["CREATED", "SENT"] },
  { label: "Received", statuses: ["RECEIVED"] },
  { label: "Acknowledged", statuses: ["ACKNOWLEDGED"] },
  { label: "Closed", statuses: ["CLOSED"] },
];

function Progress({ n }: { n: Detail }) {
  const current = STEPS.findIndex((s) => s.statuses.includes(n.status));
  const acknowledged = n.messages.some((m) => m.notification_status === "ACKNOWLEDGED");
  return (
    <ol className="progress" aria-label="Status">
      {STEPS.map((step, i) => {
        // Closing can come before an acknowledgement: that step then stays grey.
        const done = i < current && (i !== 2 || acknowledged || n.status === "ACKNOWLEDGED");
        const state = i === current ? "current" : done ? "done" : "todo";
        const label = i === 0 ? (n.direction === "inbound" ? "Sent" : n.status === "CREATED" ? "Draft" : "Sent") : step.label;
        return (
          <li key={step.label} className={`step ${state}`} aria-current={i === current ? "step" : undefined}>
            <span className="step-dot">{state === "done" && <CheckIcon size={12} />}</span>
            <span>{label}</span>
          </li>
        );
      })}
    </ol>
  );
}

// -- the block information of a part ---------------------------------------------------------

const FIELD_LABEL: Record<string, string> = {
  manufacturingLocationId: "Delivered from (BPNA)",
  integrationLevel: "Integration level",
  customerPartId: "Customer part ID",
  localIdentifiers: "Local identifiers",
  sizeOfProductionLot: "Production lot",
  deliveryNoteNumber: "Delivery note",
  packageNumber: "Package",
  deliveryPlace: "Delivery place",
  deliveryDate: "Delivery date",
  numberOfPartsPerDeliveryNote: "Parts per delivery note",
  productionDate: "Production date",
  numberOfPartsPerPackage: "Parts per package",
  orderNumber: "Order number",
  xPosition: "X position",
  yPosition: "Y position",
  smallLoadCarrierLayer: "Small load carrier layer",
};

const SOURCE_LABEL: Record<string, string> = {
  "our data": "our data",
  "user, for all parts": "entered for all parts",
  "user, for this part": "entered for this part",
};

/** A date sent as midnight without a time zone is a date: shown as one. */
function when(value: string): string {
  return /T00:00:00$/.test(value) ? value.slice(0, 10) : formatDateTime(value);
}

function show(name: string, value: unknown): string {
  if (value === undefined || value === null || value === "") return "—";
  if (name === "localIdentifiers" && Array.isArray(value))
    return value.map((i: { key: string; value: string }) => `${i.key.replace(/^customKey:/, "")}: ${i.value}`).join(", ");
  if (typeof value === "object" && value && "quantityValue" in value) {
    const q = value as BlockQuantity;
    return `${q.quantityValue} ${q.itemUnit.replace(/^unit:/, "")}`;
  }
  if (name.endsWith("Date")) return when(String(value));
  return String(value);
}

/** The identifier a person knows the part by, from its local identifiers. */
function partLabel(data: BlockData): string | null {
  const ids = data.componentLevelContainment?.localIdentifiers ?? [];
  const by = (key: string) => ids.find((i) => i.key === key)?.value;
  return (
    by("partInstanceId") ??
    by("customKey:jisNumber") ??
    by("batchId") ??
    by("van") ??
    ids.find((i) => i.key !== "manufacturerId")?.value ??
    null
  );
}

function BlockInformation({ part }: { part: BlockPart }) {
  const groups = [
    part.data.componentLevelContainment ?? {},
    part.data.periodAndVolumeLevelContainment ?? {},
    part.data.locationInTheContainer ?? {},
  ];
  const rows = groups.flatMap((g) => Object.entries(g));
  return (
    <details className="block-info">
      <summary>All block information</summary>
      <dl className="attrs">
        {rows.map(([name, value]) => (
          <div key={name} className="contents">
            <dt>{FIELD_LABEL[name] ?? name}</dt>
            <dd>
              {show(name, value)}
              {part.sources?.[name] && (
                <span className={`source-tag ${part.sources[name] === "our data" ? "from-data" : "from-user"}`}>
                  {SOURCE_LABEL[part.sources[name]] ?? part.sources[name]}
                </span>
              )}
            </dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

// -- actions ---------------------------------------------------------------------------------

function NotificationActions({
  n,
  health,
  onChange,
}: {
  n: Detail;
  health: Health | null;
  onChange: () => void;
}) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const offline = !health?.can_send_notifications;
  const inbound = n.direction === "inbound";

  const run = async (action: "send" | "discard" | "close") => {
    setBusy(action);
    setError(null);
    try {
      if (action === "send") await api.sendBlock(n.id);
      else if (action === "close") await api.updateBlock(n.id, { close: true, reason: reason.trim() || null });
      else {
        await api.discardBlock(n.id);
        window.location.hash = "#/notifications?box=outbound";
        return;
      }
      setReason("");
    } catch (e) {
      setError(e instanceof ApiError ? [e.message, ...e.problems].join("\n") : String(e));
    } finally {
      setBusy(null);
      onChange(); // reload: a failed send records its error
    }
  };

  if (n.actions.length === 0) {
    return (
      <p className="muted">
        {n.status === "CLOSED"
          ? "Closed. Parts still to block stay blocked until they are canceled."
          : inbound
            ? "Answer per part below; the sender closes the notification."
            : "Waiting for the customer's answers per part."}
      </p>
    );
  }

  const closing = n.actions.includes("close");
  return (
    <div className="action-box">
      {closing && (
        <div className="field wide">
          <label htmlFor="close-reason">Closing note (optional)</label>
          <textarea
            id="close-reason"
            className="textarea"
            maxLength={1000}
            rows={2}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="Why it is closed"
          />
        </div>
      )}
      <ErrorAlert error={error} />
      <div className="actions">
        {n.actions.includes("send") && (
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy !== null || offline}
            title={offline ? "No EDC configured" : undefined}
            onClick={() => run("send")}
          >
            {busy === "send" ? "…" : "Send"}
          </button>
        )}
        {n.actions.includes("discard") && (
          <button type="button" className="btn btn-secondary" disabled={busy !== null} onClick={() => run("discard")}>
            {busy === "discard" ? "…" : "Discard draft"}
          </button>
        )}
        {closing && (
          <button
            type="button"
            className="btn btn-secondary"
            disabled={busy !== null || offline}
            title={offline ? "No EDC configured" : undefined}
            onClick={() => run("close")}
          >
            {busy === "close" ? "…" : "Close"}
          </button>
        )}
      </div>
      {closing && (
        <span className="sub">
          Closing does not cancel any part: parts still to block stay blocked at the customer until you cancel them.
        </span>
      )}
    </div>
  );
}

function Feedback({ n, onChange }: { n: Detail; onChange: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toggle = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.setBlockFeedback(n.partner_bpnl, !n.block_feedback_agreed);
      onChange();
    } catch (e) {
      setError(e instanceof ApiError && e.status === 401 ? "Needs an admin: sign in first." : String(e instanceof Error ? e.message : e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className={`alert ${n.block_feedback_agreed ? "alert-ok" : "alert-info"}`} role="note">
      <InfoIcon />
      <div className="feedback-note">
        {n.block_feedback_agreed ? (
          <span>
            <span className="mono">{n.partner_bpnl}</span> agreed to be told when parts are blocked: <em>Blocked</em> is sent to
            them.
          </span>
        ) : (
          <span>
            <em>Blocked</em> is kept here and not sent to <span className="mono">{n.partner_bpnl}</span>: the KIT requires both
            partners to agree on this feedback first. <em>Canceled</em> is always sent.
          </span>
        )}
        <button type="button" className="link-btn" disabled={busy} onClick={toggle}>
          {n.block_feedback_agreed ? "We no longer agree" : "We agreed with this partner"}
        </button>
        {error && <span className="error-text">{error}</span>}
      </div>
    </div>
  );
}

function Parts({ n, health, onChange }: { n: Detail; health: Health | null; onChange: () => void }) {
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState<BlockStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const inbound = n.direction === "inbound";
  const offline = !health?.can_send_notifications;
  const chosen = n.parts.filter((p) => selected.has(p.id));
  const changeable = n.parts.filter((p) => p.allowed.length > 0);
  const can = (status: BlockStatus) => chosen.length > 0 && chosen.every((p) => p.allowed.includes(status));
  // Without the feedback agreement, "Blocked" alone is kept here: nothing is sent.
  const needsEdc = (status: BlockStatus) => !(status === "PART_BLOCKED" && inbound && !n.block_feedback_agreed);

  const toggle = (id: number) => {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setSelected(next);
  };

  const apply = async (status: BlockStatus) => {
    setBusy(status);
    setError(null);
    try {
      await api.updateBlock(n.id, {
        parts: Object.fromEntries(chosen.map((p) => [p.catenax_id, status])),
        reason: reason.trim() || null,
      });
      setSelected(new Set());
      setReason("");
    } catch (e) {
      setError(e instanceof ApiError ? [e.message, ...e.problems].join("\n") : String(e));
    } finally {
      setBusy(null);
      onChange();
    }
  };

  const actions: { status: BlockStatus; label: string; primary: boolean }[] = inbound
    ? [
        { status: "PART_BLOCKED", label: "Mark as blocked", primary: true },
        { status: "CANCELED", label: "Cancel block", primary: false },
      ]
    : [{ status: "CANCELED", label: "Cancel block", primary: false }];

  return (
    <section className="card" aria-labelledby="parts-title">
      <div className="card-head">
        <h2 id="parts-title">
          Parts <span className="muted">({n.parts.length})</span>
        </h2>
        <span className="sub">
          {inbound
            ? "Block or sort out these parts; answer per part: blocked, or canceled if a part needs no block."
            : "The customer answers per part; you can cancel a part's block if it needs none."}
        </span>
      </div>

      {inbound && changeable.length > 0 && <Feedback n={n} onChange={onChange} />}

      <div className="table-box block-table">
        <table className="block-parts">
          <thead>
            <tr>
              {changeable.length > 0 && (
                <th scope="col" className="select-col">
                  <span className="sr-only">Select</span>
                </th>
              )}
              <th scope="col">Part</th>
              <th scope="col">Customer part</th>
              <th scope="col">Delivery</th>
              <th scope="col">Package</th>
              <th scope="col">Block status</th>
            </tr>
          </thead>
          <tbody>
            {n.parts.map((p) => {
              const component = p.data.componentLevelContainment ?? {};
              const period = p.data.periodAndVolumeLevelContainment ?? {};
              const location = p.data.locationInTheContainer;
              const label = partLabel(p.data);
              return (
                <tr key={p.id}>
                  {changeable.length > 0 && (
                    <td className="select-col">
                      {p.allowed.length > 0 && (
                        <input
                          type="checkbox"
                          aria-label={`Select ${label ?? p.catenax_id}`}
                          checked={selected.has(p.id)}
                          onChange={() => toggle(p.id)}
                        />
                      )}
                    </td>
                  )}
                  <td>
                    {p.local_part_id ? (
                      <a className="part-link" href={`#/parts/${encodeURIComponent(p.local_part_id)}`}>
                        <strong>{label ?? "Part"}</strong>
                        <span className="cell-id">{p.catenax_id}</span>
                      </a>
                    ) : (
                      <div className="part-link">
                        <strong>{label ?? "Part"}</strong>
                        <span className="cell-id">{p.catenax_id}</span>
                        {inbound && <span className="sub">Not in your data: find it by the values here</span>}
                      </div>
                    )}
                    <BlockInformation part={p} />
                  </td>
                  <td className="cell-mono">{show("customerPartId", component.customerPartId)}</td>
                  <td>
                    <span className="cell-mono">{show("deliveryNoteNumber", period.deliveryNoteNumber)}</span>
                    <span className="sub block">
                      {show("deliveryDate", period.deliveryDate)} · place {show("deliveryPlace", period.deliveryPlace)}
                    </span>
                  </td>
                  <td>
                    <span className="cell-mono">{show("packageNumber", period.packageNumber)}</span>
                    {location && (
                      <span className="sub block">
                        {[location.xPosition && `x ${location.xPosition}`, location.yPosition && `y ${location.yPosition}`]
                          .filter(Boolean)
                          .join(" · ")}
                      </span>
                    )}
                  </td>
                  <td>
                    <BlockStatusBadge status={p.block_status} />
                    {p.local_only && <span className="sub block">Kept here, not sent</span>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {changeable.length > 0 && (
        <div className="action-box">
          <div className="field wide">
            <label htmlFor="part-reason">
              Reason (optional, sent with the {inbound ? "answer" : "cancellation"})
            </label>
            <textarea
              id="part-reason"
              className="textarea"
              maxLength={1000}
              rows={2}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder={inbound ? "Sorted out at the line, or why no block is needed" : "Why the block is canceled"}
            />
          </div>
          <ErrorAlert error={error} />
          <div className="actions">
            {actions.map(({ status, label, primary }) => (
              <button
                key={status}
                type="button"
                className={`btn ${primary ? "btn-primary" : "btn-secondary"}`}
                disabled={busy !== null || !can(status) || (offline && needsEdc(status))}
                title={
                  offline && needsEdc(status)
                    ? "No EDC configured"
                    : !can(status)
                      ? `Select parts that can be set to ${BLOCK_STATUS_LABEL[status].toLowerCase()}`
                      : undefined
                }
                onClick={() => apply(status)}
              >
                {busy === status ? "…" : `${label}${chosen.length > 0 ? ` (${chosen.length})` : ""}`}
              </button>
            ))}
          </div>
          <span className="sub">
            {chosen.length === 0 ? `Select the parts ${inbound ? "to answer for" : "to cancel"}. ` : ""}
            Sent to {n.partner_bpnl} as an update; applied here once they accept it. No block status goes back.
          </span>
        </div>
      )}
    </section>
  );
}

// -- messages --------------------------------------------------------------------------------

function describe(m: BlockMessage): string {
  if (m.operation === "receive") return "block notification";
  const parts = m.payload.content?.blockInformations ?? [];
  const counts = new Map<BlockStatus, number>();
  for (const p of parts) counts.set(p.blockStatus, (counts.get(p.blockStatus) ?? 0) + 1);
  const changes = [...counts].map(
    ([status, count]) => `${count} ${count === 1 ? "part" : "parts"} ${BLOCK_STATUS_LABEL[status].toLowerCase()}`,
  );
  if (m.notification_status === "CLOSED" && changes.length === 0) return "closed";
  if (changes.length === 0) return (m.notification_status ?? "update").toLowerCase();
  return changes.join(", ") + (m.notification_status === "CLOSED" ? " (closed)" : "");
}

export function BlockDetail({ id, health }: { id: number; health: Health | null }) {
  const [n, setN] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    api.blockNotification(id).then(
      (detail) => {
        setN(detail);
        setError(null);
      },
      (e: Error) => setError(e.message),
    );
  }, [id, version]);

  const reload = () => setVersion((v) => v + 1);
  const inbound = n?.direction === "inbound";
  const what = !n ? String(id) : inbound ? "Received block notification" : n.status === "CREATED" ? "Draft block notification" : "Sent block notification";

  return (
    <>
      <nav className="breadcrumb" aria-label="Breadcrumb">
        <a href={`#/notifications${inbound || !n ? "" : "?box=outbound"}`}>Notifications</a>
        <span aria-hidden="true">/</span>
        <span>{what}</span>
      </nav>

      <ErrorAlert error={error} />

      {n && (
        <>
          <div className="detail-head">
            <div className="detail-title">
              <div className="badges">
                <BlockTypeBadge />
                <StatusBadge status={n.status} />
              </div>
              <h1 className="notification-title">
                Block notification {inbound ? "from" : "to"} <span className="mono">{n.partner_bpnl}</span>
              </h1>
              {n.problem_description && <p className="description">{n.problem_description}</p>}
              <span className="sub">
                Problem <span className="mono">{n.problem_id}</span> · created {formatDateTime(n.created_at)}
                {n.expected_response_by && ` · response expected by ${formatDateTime(n.expected_response_by)}`}
                {n.api_version && ` · Block Notification API ${n.api_version}`}
              </span>
            </div>
          </div>

          {n.last_error && (
            <div className="alert alert-error" role="alert">
              Last delivery failed: {n.last_error}
            </div>
          )}

          <section className="card" aria-labelledby="status-title">
            <div className="card-head">
              <h2 id="status-title">Status</h2>
              <span className="sub">
                {inbound
                  ? "Your answers per part acknowledge it; the sender closes it."
                  : "The customer acknowledges it with its answers per part; you close it."}
              </span>
            </div>
            <Progress n={n} />
            <NotificationActions n={n} health={health} onChange={reload} />
          </section>

          <Parts n={n} health={health} onChange={reload} />

          <section className="card" aria-labelledby="log-title">
            <h2 id="log-title">Messages</h2>
            {n.messages.length === 0 ? (
              <p className="muted card-gap">
                <InfoIcon /> Not sent yet.
              </p>
            ) : (
              <ol className="timeline">
                {n.messages.map((m) => (
                  <li className="run" key={`${m.message_id}-${m.at}`}>
                    <div className="run-rail">
                      <span className={`dot ${m.direction === "inbound" ? "in" : "out"}`} />
                      <span className="run-line" />
                    </div>
                    <div className="run-body">
                      <strong className="semibold">
                        {m.direction === "inbound" ? `From ${n.partner_bpnl}` : `To ${n.partner_bpnl}`} · {describe(m)}
                      </strong>
                      <span className="sub">{formatDateTime(m.at)}</span>
                      {m.text && m.operation === "update" && <p className="quote">{m.text}</p>}
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </section>
        </>
      )}
    </>
  );
}
