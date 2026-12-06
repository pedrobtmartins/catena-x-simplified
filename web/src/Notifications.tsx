// Inbox and outbox of quality notifications and, when they are switched on, block notifications,
// with open/all filters and the counts that need attention.
import { useEffect, useState } from "react";
import {
  api,
  formatDateTime,
  type BlockNotificationItem,
  type Notification,
  type NotificationQuery,
  type NotificationSummary,
} from "./api";
import {
  BlockTypeBadge,
  ChipGroup,
  EmptyState,
  ErrorAlert,
  SeverityBadge,
  Skeleton,
  SkeletonRows,
  StatusBadge,
  TypeBadge,
} from "./ui";

const PAGE_SIZE = 50;
const CHUNK = 500; // the most either list endpoint returns at once

type Box = "inbound" | "outbound";
type Row = { kind: "quality"; n: Notification } | { kind: "block"; n: BlockNotificationItem };

/** The first `count` items of a list (sorted by last update), read in chunks. */
async function first<T>(
  count: number,
  read: (q: NotificationQuery) => Promise<{ items: T[]; total: number }>,
  q: Omit<NotificationQuery, "limit" | "offset">,
): Promise<{ items: T[]; total: number }> {
  const items: T[] = [];
  let total = 0;
  do {
    const page = await read({ ...q, limit: Math.min(CHUNK, count - items.length), offset: items.length });
    items.push(...page.items);
    total = page.total;
    if (page.items.length === 0) break;
  } while (items.length < Math.min(count, total));
  return { items, total };
}

/** One page of both lists together, most recently updated first (each list is sorted so). */
async function mailbox(q: NotificationQuery): Promise<{ items: Row[]; total: number }> {
  const filter = { direction: q.direction, openOnly: q.openOnly };
  const count = q.offset + q.limit;
  const [quality, blocks] = await Promise.all([
    first(count, api.notifications, filter),
    first(count, api.blockNotifications, filter),
  ]);
  const rows: Row[] = [
    ...quality.items.map((n): Row => ({ kind: "quality", n })),
    ...blocks.items.map((n): Row => ({ kind: "block", n })),
  ];
  // As times, not strings: the backend writes fractions of a second only when there are some.
  rows.sort((a, b) => Date.parse(b.n.updated_at) - Date.parse(a.n.updated_at));
  return { items: rows.slice(q.offset, count), total: quality.total + blocks.total };
}

function sum(a: NotificationSummary, b: NotificationSummary): NotificationSummary {
  return {
    inbound_new: a.inbound_new + b.inbound_new,
    inbound_open: a.inbound_open + b.inbound_open,
    outbound_open: a.outbound_open + b.outbound_open,
  };
}

export function Notifications({ dataVersion, blocks = false }: { dataVersion: number; blocks?: boolean }) {
  const [box, setBox] = useState<Box>(() => (window.location.hash.endsWith("?box=outbound") ? "outbound" : "inbound"));
  const [openOnly, setOpenOnly] = useState(true);
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<{ items: Row[]; total: number } | null>(null);
  // undefined while loading, null if it could not be read.
  const [summary, setSummary] = useState<NotificationSummary | null | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const quality = api.notificationSummary();
    (blocks ? Promise.all([quality, api.blockSummary()]).then(([q, b]) => sum(q, b)) : quality).then(
      setSummary,
      () => setSummary(null),
    );
  }, [dataVersion, blocks]);

  useEffect(() => {
    const query = { direction: box, openOnly, limit: PAGE_SIZE, offset };
    const load = blocks
      ? mailbox(query)
      : api.notifications(query).then((p) => ({ items: p.items.map((n): Row => ({ kind: "quality", n })), total: p.total }));
    load.then(
      (p) => {
        setPage(p);
        setError(null);
      },
      (e: Error) => setError(e.message),
    );
  }, [box, openOnly, offset, dataVersion, blocks]);

  return (
    <>
      <div className="page-head">
        <h1>Notifications</h1>
        <p>
          Quality alerts go to direct customers, investigations to direct suppliers. Each hop is its own notification;
          received ones can be forwarded to the next hop.
          {blocks && " Block notifications ask a customer to block or sort out parts you delivered, part by part."}
        </p>
      </div>

      <div className="stats">
        <div className="stat">
          <span className="overline">Inbox · new</span>
          <span className="stat-value">{summary === undefined ? <Skeleton width={36} height={28} /> : (summary?.inbound_new ?? "—")}</span>
          <span className="stat-note">Received, not yet acknowledged</span>
        </div>
        <div className="stat">
          <span className="overline">Inbox · open</span>
          <span className="stat-value">{summary === undefined ? <Skeleton width={36} height={28} /> : (summary?.inbound_open ?? "—")}</span>
          <span className="stat-note">Received from partners, not closed</span>
        </div>
        <div className="stat">
          <span className="overline">Outbox · open</span>
          <span className="stat-value">{summary === undefined ? <Skeleton width={36} height={28} /> : (summary?.outbound_open ?? "—")}</span>
          <span className="stat-note">Drafts and sent, not closed</span>
        </div>
      </div>

      <div className="filters">
        <ChipGroup<Box>
          label="Mailbox"
          value={box}
          onChange={(v) => {
            setBox(v);
            setOffset(0);
          }}
          options={[
            { label: "Inbox", value: "inbound" },
            { label: "Outbox", value: "outbound" },
          ]}
        />
        <ChipGroup<boolean>
          label="Status"
          value={openOnly}
          onChange={(v) => {
            setOpenOnly(v);
            setOffset(0);
          }}
          options={[
            { label: "Open", value: true },
            { label: "All", value: false },
          ]}
        />
      </div>

      <ErrorAlert error={error} />

      <div className="table-box">
        <table>
          <thead>
            <tr>
              <th scope="col">Notification</th>
              <th scope="col">{box === "inbound" ? "From" : "To"}</th>
              <th scope="col">Severity</th>
              <th scope="col">Status</th>
              <th scope="col">Affected</th>
              <th scope="col">Updated</th>
            </tr>
          </thead>
          <tbody>
            {page?.items.map((row) =>
              row.kind === "block" ? (
                <BlockRow key={`block-${row.n.id}`} n={row.n} />
              ) : (
              <tr key={row.n.id}>
                <td>
                  <a className="part-link" href={`#/notifications/${row.n.id}`}>
                    <strong className="clamp">{row.n.description || "No description"}</strong>
                    <span className="sub">
                      <TypeBadge type={row.n.type} />
                      {row.n.forwarded_from_id && <span className="tag-note">forwarded</span>}
                      {row.n.last_error && <span className="error-text tag-note">delivery failed</span>}
                    </span>
                  </a>
                </td>
                <td className="cell-mono">{row.n.partner_bpnl}</td>
                <td>
                  <SeverityBadge severity={row.n.severity} />
                </td>
                <td>
                  <StatusBadge status={row.n.status} />
                </td>
                <td>
                  {row.n.affected_items.length} {row.n.affected_items.length === 1 ? "part" : "parts"}
                </td>
                <td className="nowrap">{formatDateTime(row.n.updated_at)}</td>
              </tr>
              ),
            )}
            {!page && !error && <SkeletonRows rows={4} cols={6} />}
            {page && page.items.length === 0 &&
              (box === "inbound" ? (
                <EmptyState cols={6} title={`No ${openOnly ? "open " : ""}notifications received`}>
                  <p>
                    Quality alerts from your suppliers and investigations from your customers arrive here, through your
                    connector. Each one can be answered and forwarded to the next hop.
                    {blocks && " Block notifications from your suppliers arrive here too."}
                  </p>
                </EmptyState>
              ) : (
                <EmptyState cols={6} title={`No ${openOnly ? "open " : ""}notifications sent`}>
                  <p>
                    A notification starts from a part: open one in <a href="#/">Parts</a> and choose{" "}
                    <strong>Send quality alert</strong> for its customers or <strong>Start investigation</strong> for its
                    suppliers.
                    {blocks && (
                      <>
                        {" "}
                        <strong>Send block notification</strong> asks its customer to block it.
                      </>
                    )}
                  </p>
                </EmptyState>
              ))}
          </tbody>
        </table>
      </div>

      {page && page.total > PAGE_SIZE && (
        <div className="pager">
          <span className="muted">
            {offset + 1}–{Math.min(offset + PAGE_SIZE, page.total)} of {page.total}
          </span>
          <button
            type="button"
            className="btn btn-secondary"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
          >
            Previous
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            disabled={offset + PAGE_SIZE >= page.total}
            onClick={() => setOffset(offset + PAGE_SIZE)}
          >
            Next
          </button>
        </div>
      )}
    </>
  );
}

/** A block notification's row: its problem, the partner, the parts by block status. */
function BlockRow({ n }: { n: BlockNotificationItem }) {
  const count = Object.values(n.parts).reduce((a, b) => a + (b ?? 0), 0);
  const active = n.parts.ACTIVE ?? 0;
  return (
    <tr>
      <td>
        <a className="part-link" href={`#/blocks/${n.id}`}>
          <strong className="clamp">{n.problem_description || "No description"}</strong>
          <span className="sub">
            <BlockTypeBadge />
            <span className="tag-note">problem {n.problem_id}</span>
            {n.last_error && <span className="error-text tag-note">delivery failed</span>}
          </span>
        </a>
      </td>
      <td className="cell-mono">{n.partner_bpnl}</td>
      <td>
        <span className="muted" title="Block notifications have no severity">
          —
        </span>
      </td>
      <td>
        <StatusBadge status={n.status} />
      </td>
      <td>
        {count} {count === 1 ? "part" : "parts"}
        {active > 0 && active < count && <span className="sub"> · {active} to block</span>}
      </td>
      <td className="nowrap">{formatDateTime(n.updated_at)}</td>
    </tr>
  );
}
