// The backend API: types that mirror backend/src/catenax_simplified/api/schemas.py, the `api`
// client (one function per endpoint; errors become `ApiError` with the backend's detail) and small
// formatting helpers shared by the pages.

export interface Classification {
  standard: string;
  id: string;
  description: string | null;
}

/** serial: a serialized unit; batch: a lot; jis: a just-in-sequence unit. */
export type PartKind = "serial" | "batch" | "jis";

export interface Part {
  global_asset_id: string;
  kind: PartKind;
  semantic_id: string;
  manufacturer_id: string | null;
  is_own: boolean;
  manufacturer_part_id: string | null;
  customer_part_id: string | null;
  name_at_manufacturer: string | null;
  name_at_customer: string | null;
  local_identifiers: Record<string, string>;
  production_date: string | null;
  country: string | null;
  site_ids: string[];
  classifications: Classification[];
  synced_at: string;
  // The identifier a person knows the unit or lot by (backend: aspects/identifiers.py).
  serial: string | null;
}

export interface PartListItem extends Part {
  parents_count: number;
  children_count: number;
}

export interface PartPage {
  items: PartListItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface TreeNode {
  global_asset_id: string;
  part: Part | null;
  business_partner: string | null;
  quantity: number | null;
  unit: string | null;
  is_only_potential_parent: boolean;
  declared_in: string[];
}

export interface PartTree {
  part: Part;
  parents: TreeNode[];
  children: TreeNode[];
}

export interface SyncIssue {
  global_asset_id: string;
  semantic_id: string | null;
  message: string;
}

export interface SyncReport {
  id: number | null;
  started_at: string;
  finished_at: string | null;
  twins: number;
  parts: number;
  relation_sets: number;
  unsupported_submodels: number;
  removed_parts: number;
  complete: boolean;
  issues: SyncIssue[];
}

/** How each kind of part is named for a person: as a badge, as a type, and what its `serial` is. */
export const KIND_LABELS: Record<PartKind, { badge: string; type: string; identifier: string }> = {
  serial: { badge: "Serialized", type: "Serialized part", identifier: "Serial" },
  batch: { badge: "Batch", type: "Batch", identifier: "Batch" },
  jis: { badge: "Just-in-sequence", type: "Just-in-sequence part", identifier: "JIS call" },
};

/** The labels of a part's kind; an unknown or missing kind is shown as a serialized part. */
export function kindLabels(kind: string | null | undefined) {
  return KIND_LABELS[(kind ?? "serial") as PartKind] ?? KIND_LABELS.serial;
}

export interface PolicyEntry {
  description: string;
  policy: Record<string, unknown>;
}

export interface Policies {
  deployment: PolicyEntry[];
  added: PolicyEntry[];
  editable: boolean;
  accept_any: boolean;
}

export interface OfferedPolicy extends PolicyEntry {
  asset_id: string;
  accepted: boolean;
}

export interface StructurePart {
  global_asset_id: string;
  cached: boolean;
  own: boolean;
  kind: string | null;
  name: string | null;
  serial: string | null;
  part_number: string | null;
  manufacturer_id: string | null;
  manufacturer_name: string | null;
  // The company's own number for it (customerPartId), as the maker published it.
  customer_part_number: string | null;
  production_date: string | null;
  country: string | null;
  synced_at: string | null;
}

export interface StructureLink {
  parent: string;
  child: string;
  business_partner: string | null;
  quantity: number | null;
  unit: string | null;
  declared_in: string[];
}

export interface PartStructure {
  root: string;
  parts: StructurePart[];
  links: StructureLink[];
  truncated: boolean;
}

export interface WhereUsed {
  part: string;
  parts: StructurePart[];
  paths: string[][];
  truncated: boolean;
}

export interface PartRef {
  global_asset_id: string;
  name: string | null;
  serial: string | null;
}

export interface DataFinding {
  kind: "two_levels" | "two_assemblies";
  part: PartRef;
  business_partner: string | null;
  partner_name: string | null;
  // two_levels: the assembly, then its sub-assembly
  parents: PartRef[];
}

export interface DataChecks {
  total: number;
  findings: DataFinding[];
}

export interface Stats {
  own_parts: number;
  own_parts_by_kind: Record<string, number>;
  own_parts_by_semantic_id: Record<string, number>;
  supplier_links: number;
  suppliers: number;
  customer_links: number;
  customers: number;
}

export interface NotificationAssets {
  state: "not_configured" | "publishing" | "published" | "failed";
  message: string | null;
  at: string | null;
  asset_ids: string[];
}

export interface Health {
  status: string;
  own_bpnl: string;
  dtr_configured: boolean;
  edc_configured: boolean;
  can_send_notifications: boolean;
  can_check_partners: boolean;
  dev_direct: boolean;
  notification_assets: NotificationAssets;
  can_discover_connectors: boolean;
  can_look_up_names: boolean;
  /** Where partner names come from: "BPDM Pool" or "Business Partner Explorer". */
  names_source: string | null;
  dtr_auth: "oauth" | "none";
  edc_auth: ("oauth" | "api_key")[];
  central_idp_url: string | null;
  dtr_url: string | null;
  sync_interval_seconds: number;
  sync_subset: number;
  supported_aspects: string[];
  // Block notifications are switched on (CXS_BLOCK_NOTIFICATIONS); the UI shows them only then.
  block_notifications?: boolean;
}

export interface Partner {
  bpnl: string;
  name: string | null;
  roles: ("supplier" | "customer")[];
  linked_twins: number;
  cached_parts: number;
  connector_address: string | null;
  connector_source: "api" | "settings" | null;
  last_sync_at: string | null;
  last_status: "ok" | "partial" | "failed" | "no_connector" | null;
  last_message: string | null;
  twins_found: number;
  twins_missing: number;
  // Syncs that failed in a row; the periodic sync tries such a partner less often.
  consecutive_failures: number;
  last_check: PartnerCheck | null;
  // It agreed to be told when we blocked parts of its block notifications.
  block_feedback_agreed?: boolean;
}

export interface ConnectionCheck {
  key: "dtr" | "edc" | "central_idp" | "discovery" | "bpdm" | "bp_explorer";
  name: string;
  status: "ok" | "failed" | "skipped" | "not_configured";
  detail: string;
}

export interface Me {
  login_enabled: boolean;
  admin: string | null;
  config_editable: boolean;
}

export type ConfigGroup = "registry" | "connector" | "notifications" | "services" | "names";

export interface ConfigField {
  key: string;
  variable: string;
  group: ConfigGroup;
  label: string;
  hint: string;
  secret: boolean;
  url: boolean;
  twin_ids: boolean;
  source: "deploy" | "app" | null;
  locked: boolean;
  value: string | null;
  is_set: boolean;
  unreadable: boolean;
  updated_at: string | null;
  updated_by: string | null;
}

export type CheckLevel = "discovery" | "catalog" | "full";
// "skipped": nothing failed, but the dataspace part was not checked (development mode, no EDC).
export type CheckStatus = "healthy" | "degraded" | "skipped" | "failed";

// A call to the own EDC's management API that failed during a check, with its answer.
export interface CheckCall {
  method: string;
  url: string;
  status: number;
  elapsed_ms: number;
  request: string;
  response: string;
}

export interface PartnerCheckStep {
  key: string;
  name: string;
  status: "ok" | "warn" | "failed" | "skipped";
  detail: string;
  // How long the step took; for a failure or warning also what the own EDC said (reason), a
  // likely cause and the failed calls. Checks stored before have none.
  info?: {
    duration_ms?: number;
    reason?: string;
    cause?: string;
    calls?: CheckCall[];
    calls_total?: number;
  } | null;
}

export interface PartnerCheck {
  id: number;
  bpnl: string;
  level: CheckLevel;
  // The connector: discovery, registry offer and EDR access only.
  status: CheckStatus;
  // The quality notification offers, a separate use case.
  notifications: "ready" | "incomplete" | "unchecked";
  connector_address: string | null;
  started_at: string;
  finished_at: string;
  steps: PartnerCheckStep[];
}

export interface PartnerSyncResult {
  bpnl: string;
  roles: string[];
  linked_twins: number;
  twins_found: number;
  twins_missing: number;
  // Not read again: read less than the maximum age ago (a sync that is not full).
  twins_fresh: number;
  removed_parts: number;
  // Twins found whose part submodel (SerialPart, Batch, JustInSequencePart) was read and cached.
  parts_cached: number;
  duration_seconds: number;
  status: string;
  issues: string[];
}

// "backoff": left alone by the periodic sync after failing several times in a row.
export type PartnerSyncState = "pending" | "running" | "ok" | "partial" | "failed" | "no_connector" | "backoff";

export interface PartnerSyncProgressPartner {
  bpnl: string;
  state: PartnerSyncState;
  linked_twins: number;
  twins_done: number;
  twins_cached: number;
  twins_missing: number;
  // Failed lookups and twins whose submodel could not be read.
  twins_failed: number;
  twins_fresh: number;
  removed_parts: number;
  // One twin being read now (several are, at once).
  current_twin?: string | null;
  duration_seconds: number | null;
  // The partner's first issue, once done.
  message: string | null;
}

// Where the running partner sync is, or how the last one ended (running false).
export interface PartnerSyncProgress {
  run_id: number;
  running: boolean;
  selection: boolean;
  trigger: "manual" | "periodic" | "selection";
  // Every twin read; else those read recently were skipped (twins_fresh).
  full: boolean;
  started_at: string;
  finished_at: string | null;
  elapsed_seconds: number;
  // Why the run broke off, if it did.
  error: string | null;
  partners_total: number;
  partners_running: number;
  partners_done: number;
  linked_twins: number;
  twins_done: number;
  twins_cached: number;
  twins_missing: number;
  twins_failed: number;
  twins_fresh: number;
  removed_parts: number;
  partners: PartnerSyncProgressPartner[];
  // The run's report, once it is done.
  report: PartnerSyncReport | null;
}

// A past partner sync run, from the history.
export interface PartnerSyncRun {
  id: number;
  started_at: string;
  finished_at: string | null;
  elapsed_seconds: number;
  trigger: "manual" | "periodic" | "selection";
  full: boolean;
  partners_total: number;
  linked_twins: number;
  twins_cached: number;
  twins_fresh: number;
  twins_missing: number;
  twins_failed: number;
  removed_parts: number;
  error: string | null;
  partners: PartnerSyncProgressPartner[];
}

// The own-twin sync going on, or the last one since the app started.
export interface SyncStatus {
  running: boolean;
  started_at: string | null;
  finished_at: string | null;
  twins: number;
  parts: number;
  issues: number;
  complete: boolean;
}

export interface PartnerSyncReport {
  started_at: string;
  finished_at: string | null;
  partners: PartnerSyncResult[];
  // The twins asked for that no own part is linked to (a selection only).
  not_linked: string[];
}

export type NotificationType = "alert" | "investigation";
export type Severity = "MINOR" | "MAJOR" | "CRITICAL" | "LIFE-THREATENING";
export type Status = "CREATED" | "SENT" | "RECEIVED" | "ACKNOWLEDGED" | "ACCEPTED" | "DECLINED" | "CLOSED";
export const SEVERITIES: Severity[] = ["MINOR", "MAJOR", "CRITICAL", "LIFE-THREATENING"];

export interface Notification {
  id: number;
  notification_id: string;
  type: NotificationType;
  direction: "inbound" | "outbound";
  partner_bpnl: string;
  status: Status;
  severity: Severity;
  description: string | null;
  affected_items: string[];
  expected_response_by: string | null;
  related_message_id: string | null;
  forwarded_from_id: number | null;
  api_version: string | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface NotificationPage {
  items: Notification[];
  total: number;
  limit: number;
  offset: number;
}

export interface NotificationMessage {
  direction: "inbound" | "outbound";
  operation: "receive" | "update";
  message_id: string;
  status: Status | null;
  information: string | null;
  at: string;
}

export interface NotificationDetail extends Notification {
  items: { global_asset_id: string; part: Part | null }[];
  messages: NotificationMessage[];
  forwarded_from: Notification | null;
  forwarded_to: Notification[];
  actions: string[]; // "send" and/or target statuses
}

export interface NotificationSummary {
  inbound_open: number;
  inbound_new: number;
  outbound_open: number;
}

export interface Plan {
  type: NotificationType;
  recipients: Record<string, string[]>;
  unmatched: string[];
}

export interface ForwardPlan extends Plan {
  source_id: number;
  own_parts: string[];
}

export interface NotificationCreate {
  type: NotificationType;
  affected_items: string[];
  severity: Severity;
  description: string;
  expected_response_by?: string | null;
  forwarded_from?: number | null;
  send: boolean;
}

export interface NotificationQuery {
  direction?: "inbound" | "outbound";
  openOnly?: boolean;
  limit: number;
  offset: number;
}

// -- block notifications (Block Notification API 2.0.0) ------------------------------------

/** A notification's status: the quality model without ACCEPTED and DECLINED. */
export type BlockNotificationStatus = "CREATED" | "SENT" | "RECEIVED" | "ACKNOWLEDGED" | "CLOSED";
/** A part's block status. */
export type BlockStatus = "ACTIVE" | "PART_BLOCKED" | "CANCELED";

export interface BlockNotificationItem {
  id: number;
  message_id: string;
  direction: "inbound" | "outbound";
  partner_bpnl: string;
  problem_id: string;
  status: BlockNotificationStatus;
  problem_description: string | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
  // How many of its parts have each block status.
  parts: Partial<Record<BlockStatus, number>>;
}

export interface BlockNotificationPage {
  items: BlockNotificationItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface BlockQuantity {
  quantityValue: number;
  itemUnit: string;
}

/** One part's entry of blockInformations, as sent or received. */
export interface BlockData {
  catenaXId: string;
  blockStatus: BlockStatus;
  componentLevelContainment?: {
    manufacturingLocationId?: string;
    integrationLevel?: string;
    customerPartId?: string;
    localIdentifiers?: { key: string; value: string }[];
  };
  periodAndVolumeLevelContainment?: Record<string, string | BlockQuantity | undefined>;
  locationInTheContainer?: Record<string, string | undefined>;
}

export interface BlockPart {
  id: number;
  catenax_id: string;
  block_status: BlockStatus;
  known_locally: boolean;
  local_part_id: string | null;
  // The block statuses we may set on it now.
  allowed: BlockStatus[];
  data: BlockData;
  // Sent ones: where each value came from ("our data", "user, for all parts", "user, for this part").
  sources: Record<string, string> | null;
  // PART_BLOCKED set here and not told to the partner.
  local_only: boolean;
}

export interface BlockMessage {
  direction: "inbound" | "outbound";
  operation: "receive" | "update";
  message_id: string;
  notification_status: BlockNotificationStatus | null;
  text: string | null;
  at: string;
  payload: { content?: { blockInformations?: { catenaXId: string; blockStatus: BlockStatus }[] } };
}

export interface BlockNotificationDetail extends Omit<BlockNotificationItem, "parts"> {
  sent_at: string | null;
  expected_response_by: string | null;
  api_version: string | null;
  parts: BlockPart[];
  messages: BlockMessage[];
  // What we may do with it now: send, discard (a draft), close.
  actions: ("send" | "discard" | "close")[];
  block_feedback_agreed: boolean;
}

export interface BlockField {
  name: string;
  group: string;
  label: string;
  kind: "text" | "bpna" | "quantity" | "timestamp";
  required: boolean;
  from_data: boolean;
}

export interface ProblemSuggestion {
  problem_id: string;
  type: string;
  status: Status;
  description: string | null;
  created_at: string;
  concerns: string[];
}

export interface PlannedPart {
  global_asset_id: string;
  label: string;
  customers: string[];
  from_data: Record<string, unknown>;
  needs: string[];
  problem: string | null;
}

export interface BlockPlan {
  parts: PlannedPart[];
  customers: { bpnl: string; name: string | null; parts: string[]; suggestions: ProblemSuggestion[] }[];
  customer: string | null;
  problems: string[];
  fields: BlockField[];
  item_units: string[];
}

/** Values of the fields our data does not have, by the API's field names. */
export type BlockValues = Record<string, string | BlockQuantity>;

export interface BlockCreate {
  parts: string[];
  customer: string | null;
  problem_id: string;
  problem_description: string;
  expected_response_by: string | null;
  values: BlockValues;
  exceptions: Record<string, BlockValues>;
  send: boolean;
}

/** A failed API call: the HTTP status and the backend's `detail` (or the status text). */
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    // Every reason a request was refused, when the backend lists them (block notifications).
    public problems: string[] = [],
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  if (!response.ok) {
    let detail = response.statusText;
    try {
      detail = (await response.json()).detail ?? detail;
    } catch {
      // keep the status text
    }
    const listed = detail as unknown as { message?: unknown; problems?: unknown };
    if (listed && typeof listed === "object" && typeof listed.message === "string" && Array.isArray(listed.problems)) {
      throw new ApiError(response.status, listed.message, listed.problems.map(String));
    }
    throw new ApiError(response.status, typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return response.json() as Promise<T>;
}

export interface PartQuery {
  search?: string;
  kind?: PartKind;
  aspectMajor?: number;
  limit: number;
  offset: number;
}

/** Waits for the partner sync that `started` began; resolves with its report. */
export async function waitForPartnerSync(
  started: PartnerSyncProgress,
  onProgress?: (p: PartnerSyncProgress) => void,
): Promise<PartnerSyncReport> {
  let progress = started;
  while (progress.running) {
    await new Promise((resolve) => setTimeout(resolve, 700));
    const now = await api.partnerSyncProgress();
    if (now && now.run_id === started.run_id) progress = now;
    else throw new ApiError(500, "lost track of the partner sync");
    onProgress?.(progress);
  }
  if (!progress.report) throw new ApiError(500, progress.error ?? "the partner sync broke off");
  return progress.report;
}

/** One function per backend endpoint the UI uses. */
export const api = {
  health: () => request<Health>("/api/health"),
  stats: () => request<Stats>("/api/stats"),
  dataChecks: (part?: string) =>
    request<DataChecks>(`/api/data-checks${part ? `?part=${encodeURIComponent(part)}` : ""}`),
  parts: (q: PartQuery) => {
    // The parts page lists own parts; partner parts appear in the tree of the part they belong to.
    const query = new URLSearchParams({ limit: String(q.limit), offset: String(q.offset), own_only: "true" });
    if (q.search) query.set("search", q.search);
    if (q.kind) query.set("kind", q.kind);
    if (q.aspectMajor) query.set("aspect_major", String(q.aspectMajor));
    return request<PartPage>(`/api/parts?${query}`);
  },
  tree: (id: string) => request<PartTree>(`/api/parts/${encodeURIComponent(id)}/tree`),
  structure: (id: string) => request<PartStructure>(`/api/parts/${encodeURIComponent(id)}/structure`),
  whereUsed: (id: string) => request<WhereUsed>(`/api/parts/${encodeURIComponent(id)}/where-used`),
  // Starts the own-twin sync in the background; follow it with syncStatus, then lastSync.
  sync: () => request<SyncStatus>("/api/sync", { method: "POST" }),
  syncStatus: () => request<SyncStatus>("/api/sync/status"),
  lastSync: () => request<SyncReport>("/api/sync/last"),
  syncRuns: (limit = 20) => request<{ items: SyncReport[] }>(`/api/sync/runs?limit=${limit}`),

  partners: () => request<Partner[]>("/api/partners"),
  updatePartner: (
    bpnl: string,
    update: { name?: string | null; connector_address?: string | null; block_feedback_agreed?: boolean },
  ) =>
    request<Partner>(`/api/partners/${encodeURIComponent(bpnl)}`, json("PUT", update)),
  removePartner: async (bpnl: string) => {
    const response = await fetch(`/api/partners/${encodeURIComponent(bpnl)}`, { method: "DELETE" });
    if (!response.ok) throw new ApiError(response.status, response.statusText);
  },
  me: () => request<Me>("/api/auth/me"),
  login: (username: string, password: string) => request<Me>("/api/auth/login", json("POST", { username, password })),
  logout: () => request<Me>("/api/auth/logout", { method: "POST" }),
  config: () => request<ConfigField[]>("/api/setup/config"),
  saveConfig: (values: Record<string, string | null>) =>
    request<{ fields: ConfigField[]; checks: ConnectionCheck[] }>("/api/setup/config", json("PUT", { values })),
  policies: () => request<Policies>("/api/setup/policies"),
  savePolicies: (added: Record<string, unknown>[]) => request<Policies>("/api/setup/policies", json("PUT", { added })),
  offeredPolicies: (body: { bpnl: string; connector_address?: string; asset_id?: string }) =>
    request<OfferedPolicy[]>("/api/setup/policies/offers", json("POST", body)),
  testConnections: () => request<ConnectionCheck[]>("/api/setup/connection-tests", { method: "POST" }),
  legalEntity: (bpnl: string) =>
    request<{ bpnl: string; legal_name: string | null }>(`/api/partners/${encodeURIComponent(bpnl)}/legal-entity`),
  fillPartnerNames: () =>
    request<{ bpnl: string; status: "named" | "not_found" | "failed"; name: string | null; message: string | null }[]>(
      "/api/partners/names",
      { method: "POST" },
    ),
  discoverConnectors: (bpnl: string) =>
    request<{ bpnl: string; endpoints: string[] }>(`/api/partners/${encodeURIComponent(bpnl)}/discovery`),
  // Starts a partner sync in the background; follow it with partnerSyncProgress.
  // full: read every twin (default: for one partner yes, for all no — recently read ones are skipped).
  syncPartners: (bpnl?: string, full?: boolean) => {
    const query = new URLSearchParams();
    if (bpnl) query.set("bpnl", bpnl);
    if (full !== undefined) query.set("full", String(full));
    const qs = query.toString();
    return request<PartnerSyncProgress>(`/api/partners/sync${qs ? `?${qs}` : ""}`, { method: "POST" });
  },
  partnerSyncRuns: (limit = 20) => request<{ items: PartnerSyncRun[] }>(`/api/partners/sync/runs?limit=${limit}`),
  partnerSyncProgress: () => request<PartnerSyncProgress | null>("/api/partners/sync/progress"),
  // Reads only these partner twins, in the background; the rest of the cache stays as it is.
  syncPartnerTwins: (twins: string[]) =>
    request<PartnerSyncProgress>("/api/partners/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ twins }),
    }),
  partnerChecks: (bpnl?: string, limit = 10) =>
    request<{ items: PartnerCheck[] }>(
      `/api/partners/checks?limit=${limit}${bpnl ? `&bpnl=${encodeURIComponent(bpnl)}` : ""}`,
    ),
  checkPartner: (bpnl: string, level: CheckLevel) =>
    request<PartnerCheck>(
      `/api/partners/${encodeURIComponent(bpnl)}/checks`,
      json("POST", { level, confirm_state_change: level === "full" }),
    ),
  checkPartners: (level: CheckLevel, onlyUnhealthy = true) =>
    request<{ items: PartnerCheck[] }>(
      "/api/partners/checks",
      json("POST", { level, only_unhealthy: onlyUnhealthy, confirm_state_change: level === "full" }),
    ),

  notifications: (q: NotificationQuery) => {
    const query = new URLSearchParams({ limit: String(q.limit), offset: String(q.offset) });
    if (q.direction) query.set("direction", q.direction);
    if (q.openOnly) query.set("open_only", "true");
    return request<NotificationPage>(`/api/notifications?${query}`);
  },
  notificationSummary: () => request<NotificationSummary>("/api/notifications/summary"),
  notification: (id: number) => request<NotificationDetail>(`/api/notifications/${id}`),
  plan: (type: NotificationType, affected_items: string[]) =>
    request<Plan>("/api/notifications/plan", json("POST", { type, affected_items })),
  forwardPlan: (id: number) => request<ForwardPlan>(`/api/notifications/${id}/forward-plan`),
  createNotifications: (body: NotificationCreate) =>
    request<Notification[]>("/api/notifications", json("POST", body)),
  sendNotification: (id: number) => request<Notification>(`/api/notifications/${id}/send`, { method: "POST" }),
  changeStatus: (id: number, status: Status, information?: string) =>
    request<Notification>(`/api/notifications/${id}/status`, json("POST", { status, information: information || null })),

  blockNotifications: (q: NotificationQuery) => {
    const query = new URLSearchParams({ limit: String(q.limit), offset: String(q.offset) });
    if (q.direction) query.set("direction", q.direction);
    if (q.openOnly) query.set("open_only", "true");
    return request<BlockNotificationPage>(`/api/blocks?${query}`);
  },
  blockSummary: () => request<NotificationSummary>("/api/blocks/summary"),
  blockNotification: (id: number) => request<BlockNotificationDetail>(`/api/blocks/${id}`),
  blockPlan: (parts: string[], customer?: string | null) =>
    request<BlockPlan>("/api/blocks/plan", json("POST", { parts, customer: customer || null })),
  createBlock: (body: BlockCreate) => request<BlockNotificationDetail>("/api/blocks", json("POST", body)),
  sendBlock: (id: number) => request<BlockNotificationDetail>(`/api/blocks/${id}/send`, { method: "POST" }),
  updateBlock: (id: number, body: { parts?: Record<string, BlockStatus>; close?: boolean; reason?: string | null }) =>
    request<BlockNotificationDetail>(`/api/blocks/${id}/update`, json("POST", body)),
  discardBlock: async (id: number) => {
    const response = await fetch(`/api/blocks/${id}`, { method: "DELETE" });
    if (!response.ok) throw new ApiError(response.status, response.statusText);
  },
  setBlockFeedback: (bpnl: string, agreed: boolean) =>
    request<Partner>(`/api/partners/${encodeURIComponent(bpnl)}`, json("PUT", { block_feedback_agreed: agreed })),
};

function json(method: string, body: unknown): RequestInit {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

export const TYPE_LABEL: Record<NotificationType, string> = { alert: "Quality alert", investigation: "Investigation" };

export const BLOCK_STATUS_LABEL: Record<BlockStatus, string> = {
  ACTIVE: "To block",
  PART_BLOCKED: "Blocked",
  CANCELED: "Canceled",
};

export const STATUS_LABEL: Record<Status, string> = {
  CREATED: "Draft",
  SENT: "Sending",
  RECEIVED: "Received",
  ACKNOWLEDGED: "Acknowledged",
  ACCEPTED: "Accepted",
  DECLINED: "Declined",
  CLOSED: "Closed",
};

/** "LIFE-THREATENING" → "Life-threatening" */
export function severityLabel(severity: Severity): string {
  return severity === "LIFE-THREATENING" ? "Life-threatening" : severity[0] + severity.slice(1).toLowerCase();
}

/** "urn:samm:io.catenax.serial_part:3.0.0#SerialPart" → { name: "SerialPart", version: "3.0.0", major: 3 } */
export function parseSemanticId(semanticId: string): { name: string; version: string; major: number | null } {
  const match = /:(\d+)\.(\d+)\.(\d+)(?:#(\w+))?$/.exec(semanticId);
  if (!match) return { name: semanticId, version: "", major: null };
  const name = match[4] ?? semanticId.split(":").slice(-2, -1)[0] ?? semanticId;
  return { name, version: `${match[1]}.${match[2]}.${match[3]}`, major: Number(match[1]) };
}

/** A Business Partner Number of a legal entity. */
export const BPNL_PATTERN = /^BPNL[0-9A-Za-z]{12}$/;

/** Local time of day, e.g. "14:18". */
export function formatTime(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/** Local date and time, in the browser's locale. */
export function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "medium" });
}

/** "urn:uuid:aaaaaaaa-aaaa-4bbb-8ccc-000000000002" → "urn:uuid:aaaaaaaa-…-000000000002" */
export function shortId(id: string): string {
  const match = /^(urn:uuid:[0-9a-fA-F]{8})-.*-([0-9a-fA-F]{12})$/.exec(id);
  return match ? `${match[1]}-…-${match[2]}` : id;
}

/** Every local identifier of a part with its key, e.g. "jisNumber: J-1, jisCallDate: 2026-04-14". */
export function localIdentifiers(part: Part): string {
  return Object.entries(part.local_identifiers)
    .map(([key, value]) => `${key}: ${value}`)
    .join(", ");
}

/** A run is an error when its listing did not finish, a warning when some twins had issues. */
export function syncState(report: SyncReport): "ok" | "warn" | "error" {
  if (!report.complete) return "error";
  return report.issues.length > 0 ? "warn" : "ok";
}
