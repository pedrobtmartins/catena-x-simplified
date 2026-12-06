# What the app does

A functional description of catena-x-simplified: what it reads, what it shows, what it sends and
what it deliberately leaves to others. For the design and the decisions behind it, see
[architecture.md](architecture.md); for the terms, the [glossary](glossary.md); for every setting,
[backend/README.md](../backend/README.md#configuration).

## In one paragraph

The app answers the Traceability KIT's question *"a part is defective — which of my products
contain it, which customers must I warn, which supplier must investigate?"* for **one company**.
It reads the company's own parts from its Digital Twin Registry (DTR) into a local database,
links each part one level up and down (its components and the customers it went to), reads the
matching parts of its **direct** partners through the company's EDC, and exchanges **quality
alerts and investigations** — and, when switched on, **block notifications** — with those partners
following the KIT. It never walks the supply
chain beyond the direct partners: a deeper level is reached when the partner forwards the
notification, hop by hop, with its own copy of the app or any other KIT-compliant application.

## What it needs and what it does not do

The company must already be a Catena-X participant. The app **uses**, and does not install:

| The company already runs | The app uses it to |
|---|---|
| EDC connector (Tractus-X, Saturn) | negotiate with partners, read their data, receive and send notifications |
| Digital Twin Registry | find the company's own twins |
| Submodel server / data plane | read the aspect models of those twins |
| Identity (BPNL, wallet) | — (the EDC uses it; the app only needs the BPNL) |

It does **not**:

- publish the company's own part data (that is the Industry Core KIT's job, done before the app);
- read a partner's bill of materials or usage, or anything beyond the direct partners (no IRS);
- decide anything on its own: notifications are created, sent, answered and forwarded by a user.

## What it does, step by step

### 1. Loads the company's own parts

*UI: **Parts**, **Sync history** · API: `POST /api/sync`, `GET /api/sync/status`, `GET /api/sync/last`, `GET /api/sync/runs`*

- Reads every twin of the own DTR (AAS API v3, paged), or only a **selection** for a test
  (`CXS_SYNC_TWIN_IDS`, also pasteable as a CSV on the Setup page): the listed twins plus, through
  their bills of material, their own children.
- For each twin, reads the submodels it understands, in their value-only form:

  | Internal model | Accepted aspect models |
  |---|---|
  | Part (serialized) | SerialPart 3.0.0, 3.0.1, 4.0.0; industry_core SerialPart 4.0.0 |
  | Part (batch) | Batch 3.0.0, 3.0.1, 4.0.0; industry_core Batch 4.0.0 |
  | Part (just-in-sequence) | JustInSequencePart 3.0.0, 4.0.0; industry_core JustInSequencePart 4.0.0 |
  | Components | SingleLevelBomAsBuilt 3.0.0, 4.0.0; industry_core 4.0.0 |
  | Customers | SingleLevelUsageAsBuilt 3.0.0, 4.0.0; industry_core 4.0.0 |

  Versions are mixed freely; each is mapped to the same internal model, so a partner on
  SerialPart 3 and one on 4 look the same in the app. The aspect is told by the submodel's
  `semanticId`'s namespace (the payloads of the three part aspects have the same fields), also
  when its `#<Aspect>` fragment names something else, which is reported. A twin with several part
  submodels is read once: a unit before a batch, then the newest release, then JustInSequencePart
  before SerialPart; it is reported if they are of different aspects.
- Reads each submodel **directly** (optionally rewriting the public address to an internal one).
  When the data plane refuses a direct read because it wants a contract (HTTP 401/403), the app
  reads the company's own submodels **through its own EDC**, like a partner's: one negotiation per
  shared asset, then plain reads with the access token.
- Stores the parts and their one-level relations locally, removes parts that disappeared from the
  registry, and records every run: twins, parts, relations, unsupported submodels and each
  problem, with the submodel it concerns.
- Runs on demand (**Sync own twins**) or periodically (`CXS_SYNC_INTERVAL_SECONDS`), in the
  background: the API answers at once (HTTP 202), the top bar counts twins and parts as they are
  read (`GET /api/sync/status`), and `?wait=true` waits for the run, for scripts.
- **Checks the bills of material** it has read (`GET /api/data-checks`, on the **Data checks** page with a counter in
  the menu, filters and a report to copy, in Sync history and on the affected parts): a unit (serialized or just-in-sequence) is in one place at a time, so the app reports a part declared
  in an assembly and again in one of its sub-assemblies, or in two own parts that do not contain one
  another (unless it is a batch). Findings sharing the same assemblies are listed together, since they
  usually have one cause: a twin to correct where it is published.

### 2. Shows the parts, their structure and where they are used

*UI: **Parts**, part detail · API: `GET /api/parts`, `/api/parts/{id}`, `/api/parts/{id}/tree`, `/api/parts/{id}/structure`, `/api/parts/{id}/where-used`, `/api/stats`*

- A searchable list of own parts (by Catena-X ID, part number or name; serialized, batch or
  just-in-sequence; aspect model v3 or v4), with counts of own parts, links to suppliers and links
  to customers. A part is shown with the identifier of its unit or lot; a just-in-sequence part's
  is its JIS call (`jisNumber / parentOrderNumber / jisCallDate`).
- Per part: its attributes, the submodels they came from, and its **structure**: everything under
  it, as a diagram or a table. Own parts open level by level all the way down, since the company
  knows its own BoMs; another company's part stays a leaf (one level across companies, as the KIT
  intends), grouped per supplier. A part declared in two places is marked.
- **Where used**: every path from a part up to the products that contain it, which is the question
  behind a quality alert, with a shortcut to the alert or the investigation.
- Answers come from the local database, not from the network, so they are immediate.

### 3. Knows the direct partners

*UI: **Partners**, **Setup** · API: `/api/partners…`*

- The direct partners are **derived from the data**: every BPNL named as a supplier in the bills
  of material or as a customer in the usage relations.
- Each partner needs the address of its connector (DSP endpoint). It comes from the deployment's
  settings, is entered by hand, or is looked up by BPNL in the dataspace's **discovery** services
  (Discovery Finder or EDC Discovery), from which the user picks one.
- Partner **names** come from the BPDM Pool, directly or through an EDC where the operating
  company offers it that way (the Cofinity-X Business Partner Explorer).
- **Partner sync** (`POST /api/partners/sync`): for every partner, negotiates access to its DTR,
  looks up the counterpart twins of the own relations by Catena-X ID and reads their SerialPart,
  Batch or JustInSequencePart. It reads nothing else: no partner bill of materials, no partner
  usage.
  A lookup the partner's registry fails is reported for that twin and the sync goes on; it stops
  for that partner only when its registry cannot be reached, or after five lookups failed in a row.
  Several partners are read at once, and a few twins of each (`CXS_PARTNER_SYNC_PARALLEL_*`);
  reads that fail in a passing way (connection, timeout, HTTP 429/502/503/504) are tried again
  after a pause, an access token is reused until shortly before it expires, and the parts read are
  saved in batches, so a sync that breaks off keeps what it has read.
  **Sync all partners** and the periodic sync skip the twins read in the last 24 hours
  (`CXS_PARTNER_SYNC_MAX_AGE_HOURS`); a partner's own sync button, a selection and **Read them
  again** read every twin (`?full=true`). The periodic sync also leaves alone, for a while, a
  partner whose syncs failed three times in a row (`CXS_PARTNER_SYNC_BACKOFF_AFTER`): 15 minutes,
  doubled after each further failure, at most a day; a sync started by hand still tries it.
  Every run is kept, with its totals and per partner how it went, under **Sync history**
  (`GET /api/partners/sync/runs`).
  The sync runs in the background: the API answers at once (HTTP 202) and the run is followed on
  `GET /api/partners/sync/progress`, so a proxy's timeout cannot cut it off (`?wait=true` waits,
  for scripts). While it runs, the
  Partners page shows where it is — partner by partner, twin by twin, with the time left —
  whoever started it (a click, the periodic sync, another tab); when it ends, the run's metrics:
  twins cached, not found and failed, cached parts removed, time and pace, per partner with its
  first issue.
- **Only some partner parts**: in a part's structure, selecting an own part offers to read just
  the supplier parts under it (every own level down), and selecting a supplier part offers to read
  that one. The same partner sync runs for those twins only (`POST /api/partners/sync` with
  `{"twins": [...]}`); the rest of the cache and the partners' last-sync summary stay as they are.

### 4. Checks the partners' connectors

*UI: **Partners** (connector health) · API: `/api/partners/checks`, `/api/partners/{bpnl}/checks`*

Before relying on a partner, the app can check its connector with the same path it uses for
real work, at three cumulative levels:

1. **Discovery**: the partner's connector is found and answers with its DSP address and protocol.
2. **Catalog**: it offers a DTR and the notification assets this partner needs (with a warning for
   an incompatible Notification API version); with block notifications on, also its block
   notification assets in 2.0.0, reported on their own, as they are optional in the KIT.
3. **Full**: negotiates the DTR and reads one shell descriptor through the access token. This
   creates contracts in both connectors, so it asks for confirmation.

Checks run one at a time and are stored per partner. Every step shows how long it took. A step
that fails or warns also shows what your own connector actually reported (the body of its
management API's answer, which the Tractus-X SDK reduces to a status code), why a negotiation or
transfer was ended (the connector's `errorDetail`), the failed calls with their answers, and a
likely cause: the partner's connector not answering, an address that does not resolve, TLS,
identity or credentials, a policy mismatch, or the app's own credentials for your connector.
Credentials are removed before anything is stored. A failed check can be copied as a report to
send to the partner, with those details.

### 5. Exchanges quality notifications

*UI: **Notifications** (inbox, outbox, detail, composer) · API: `/api/notifications…` · KIT endpoints: `/api/qualitynotifications/receive`, `/update`*

- **Alert** (to customers, downstream): the user picks affected own parts; the app proposes the
  recipients from the local usage relations: the direct customers that received those parts.
- **Investigation** (to suppliers, upstream): the user picks suspect components; the app proposes
  the direct suppliers from the local bills of material.
- **Sending**: the app finds the partner's notification asset in its catalog, picks the highest
  version both sides support (Notification API **2.0.0**, else **1.2.1**), checks the offered usage
  policy against the company's accepted ones, negotiates and delivers. A failed delivery stays a
  draft with the error, to be retried.
- **Receiving**: at startup the app publishes **eight assets** in the company's EDC (receive and
  update × alert and investigation × 1.2.1 and 2.0.0) with the KIT's policies; partners' messages
  arrive through the EDC's data plane, protected by an API key. Affected items unknown locally are
  still accepted and shown as unknown: a stale cache must not drop a quality notification.
- **Status**, following the KIT state model: *created → sent → received → acknowledged →
  accepted / declined → closed*. A change is applied locally only once the partner has accepted the
  update; only the sender closes.
- **Forwarding** (the next hop): for a received alert, the app finds the own parts that contain the
  affected components and proposes an alert to *their* customers; for a received investigation,
  the components of the affected parts and an investigation to *their* suppliers. The user reviews
  and sends; the new notification is linked to the one it came from, so each hop shows its
  previous and next hop.
- Every message sent or received is kept in the notification's log.

### 6. Exchanges block notifications (optional, off by default)

*UI: **Notifications** (next to alerts and investigations), **Send block notification** on an own
part, block notification detail, **Partners** (feedback agreement) · API: `/api/blocks…` · KIT
endpoints: `/api/blocknotifications/receive`, `/update` · setting: `CXS_BLOCK_NOTIFICATIONS`*

A block notification asks a customer to block or sort out parts the company delivered, part by
part (Block Notification API **2.0.0**; 1.0.0 is not compatible and never used).

- **Sending**: the user starts from an own part and can add more. The customer is the one the
  company's data says received them (usage relations), never a typed BPNL; when the parts went to
  several customers, the user picks one of those. Each part's block information is made of
  **the company's data** (Catena-X ID, customer part ID, local identifiers, production date) and
  **what the user fills in** (where the parts were delivered from as a BPNA, lot size, delivery
  note, package, delivery place and date, quantities, and optional fields), once for all parts with
  exceptions per part; the form marks which is which. Nothing else is filled in: a missing value is
  refused with a sentence saying which value is missing for which parts. The **problem ID** is the
  customer's reference of the problem: the user enters it, with the investigations that customer
  sent as suggestions. A draft can be sent or discarded; an expected response date must be after
  the sending time.
- **Receiving**: partners' block notifications are accepted even for parts unknown locally (parts
  to block are often still in stock); the detail shows what is needed to find them physically
  (customer part ID, local identifiers, delivery note, package, position).
- **Per part**, the receiver answers *blocked* or *canceled*; the sender can cancel parts and
  close the notification. No block status goes back; to block a part again the sender sends a new
  block notification. Closing does not cancel anything: parts still to block stay blocked.
- **Blocked** is only told to the sender if the two companies agreed on that feedback beforehand,
  as the KIT requires (the partner's *block feedback agreed*, off by default, set on the Partners
  page or on the notification). Otherwise it is kept in the app and shown as *kept here, not
  sent*. *Canceled* is always sent.
- The same rules decide who may change what when the company sends an update and when a partner
  sends one; an update applies completely or not at all. Every message is kept in the
  notification's log.

### 7. Is set up in the browser

*UI: **Setup** · API: `/api/setup/config`, `/api/setup/policies`, `/api/setup/connection-tests`, `/api/auth/…`*

- A guided checklist: the company (BPNL), its DTR, loading the parts, its EDC, receiving
  notifications, the partners' connectors and the dataspace services. The DTR, the EDC, the
  discovery and the BPDM can each be tested from there (**connection tests**).
- An administrator (one local account) signs in to enter or change the connection settings.
  Settings fixed by the deployment win and are shown locked; secrets entered in the UI are stored
  encrypted. A change takes effect without a restart.
- **Accepted usage policies**: the deployment's are shown locked; an admin adds more, which the app
  accepts next to them. To find the policy a connector really offers, the app reads that
  connector's catalog for an asset (only the catalog, nothing is negotiated) and shows each offered
  policy with whether it is accepted, so it can be accepted as offered.

## How it behaves in the dataspace

- **Connectors**: Tractus-X EDC 0.12 (release 26.03), DSP 2025-1 with Saturn policies; partners
  still on Jupiter are reached over DSP 0.8 through the same EDC.
- **Policies**: the app only accepts the usage policies the company lists
  (`CXS_ACCEPTED_POLICIES`, plus those added on the Setup page); if no offer matches, it does not negotiate and says which policies
  were offered. Policies spelled the Jupiter or the Saturn way are compared by meaning.
- **Reuse**: a negotiation happens once per partner, asset and policy set; the access token of an
  asset is reused for a minute, so reading many submodels of one shared asset is a series of
  plain reads. A token the partner refuses (it can expire while it is being reused) is renewed
  through the company's EDC, for the same transfer, and the call repeated once. Tokens live in
  memory: after a restart, the app negotiates again.
- **All dataspace access** goes through the official Tractus-X SDK behind the app's own
  interfaces.

## Deployment and modes

- **One container** (backend and UI), with PostgreSQL; Docker Compose or the Helm chart in
  [`deploy/`](../deploy/compose.yaml). The database schema is migrated at startup.
- The company's own root CA can be mounted and is then trusted for the EDC, DTR and identity
  provider ([Private CA certificates](../backend/README.md#private-ca-certificates)).
- **Development mode** (`CXS_DEV_DIRECT`): partners are reached without EDCs, for local demos
  only (the three-company demo in the [README](../README.md#three-company-demo-no-edcs)). The UI
  says so on every page.

## What has been verified

- **Automated tests** (over 600) on every change, including every official example payload of the
  supported aspect models, a quality alert passed through three companies, each with its own
  database, and a block notification between two companies (each with its own database) that is
  sent, blocked, canceled and closed, every payload validated against the KIT's official
  Block Notification API specification.
- **Block notifications** were also exercised in a browser on the three-company demo
  (development mode, without EDCs): creating, sending, answering per part, cancelling and
  closing.
- **Tractus-X umbrella lab** (26.03, local Kubernetes), three companies each with its own EDC,
  DTR, submodel server and app: every app syncs its own twins and reads its direct partners'
  twins through the EDCs, the full connector check is healthy for every partner, and a quality
  alert travels Tier-2 → Tier-1 → OEM with the acceptance coming back on both hops
  ([deploy/umbrella](../deploy/umbrella/README.md#status)).
- **A one-off local test against a production EDC and DTR** (October 2026): a local instance of the
  app synced a selection of 200 vehicles (303 twins with their children) from a production
  registry, reading every submodel through the company's own EDC, with no problems, in
  7.5 minutes. This was a test, not a production deployment.

Not verified yet: notifications with a real partner outside the lab — that is the pilot — and block
notifications through real EDCs (neither in the umbrella lab nor with a partner).

## Not (yet) included

- The KIT's quality tasks / ZeroKmFailure (phase 4).
- Block notifications, known limits:
  - a *blocked* answer kept in the app because no feedback was agreed is not sent later, when the
    agreement is set afterwards;
  - the receiver has no separate *acknowledge*; its first answer acknowledges the notification;
  - block notifications are not forwarded to the next hop, unlike quality notifications;
  - not yet tested through real EDCs.
- Release 26.09 (EDC 0.13, `industry_core` models as the default); reading `industry_core` v4
  is already supported.
- Contracts and tokens kept across restarts; single sign-on with the company's identity
  provider; checking a notification's sender against the contract's BPNL.

Each of these has an issue in the [roadmap](../ROADMAP.md).
