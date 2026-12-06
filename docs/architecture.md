# Architecture — catena-x-simplified

> Status: phases 1–3 done (v0.1) · Baseline: **Eclipse Tractus-X 26.03** · KIT: **Traceability KIT 8.0.0**
>
> Terms: see the [glossary](glossary.md). What the app does, function by function:
> [what-the-app-does.md](what-the-app-does.md).

## 1. Goal

A **lightweight, interoperable** traceability application for Catena-X that meets the mandatory
requirements of the [Traceability KIT](https://github.com/eclipse-tractusx/eclipse-tractusx.github.io/tree/main/docs-kits/kits/traceability-kit)
without inheriting the complexity of Trace-X (`eclipse-tractusx/traceability-foss`), which has not been
maintained since release 25.06.

### 1.1 Scope (KIT functional requirements)

| KIT requirement                            | Mandatory | In this app             |
|--------------------------------------------|:---------:|-------------------------|
| Visualize Digital Twin data                | Yes       | Phase 1 (own twins) ✅, phase 2 (partner twins) |
| Data sharing via a CX-0018 connector       | Yes       | Phase 2 (EDC is a prerequisite) |
| Data sovereignty (access/usage policies)   | Yes       | Phase 2                 |
| Quality Alerts                             | Yes       | Phase 2                 |
| Quality Investigations                     | Yes       | Phase 2                 |
| Block Notifications                        | No        | Phase 4 ✅ (off by default; section 6.5) |

### 1.2 Out of scope

- Installing or operating EDC, DTR, submodel server, wallet or IAM — **these are prerequisites** (section 2).
- Publishing the participant's own part data (Industry Core KIT) — the participant is assumed to
  publish it already. There is only a *seeding* script for the demo environment.
- Recursive traversal of the full supply chain (the role of IRS in Trace-X) — see section 5.
- Running on a **Jupiter** connector. The own EDC is Saturn (DSP 2025-1, CX-0152); partners still
  on Jupiter (DSP 0.8, support ends with 2026) are reached through it (section 12).

## 2. Prerequisites (participant infrastructure)

The app assumes the company is already a Catena-X participant and provides, via configuration:

| Component                        | Used by the app for                                                |
|----------------------------------|--------------------------------------------------------------------|
| Tractus-X EDC (Management API)   | Catalog, negotiation, EDRs; registering the notification assets    |
| EDC data plane (public)          | Receiving notifications sent by partners                           |
| Digital Twin Registry (own)      | Reading the twins of the participant's own parts                   |
| Submodel server (own)            | Reading the aspect models of the participant's own parts           |
| Identity (BPNL, DID, wallet)     | Used by the EDC; the app only needs its own BPNL                   |
| Discovery (BPN/EDC discovery)    | Resolving a partner's DSP endpoint from its BPNL                   |

## 3. Target versions

**Baseline: Tractus-X release 26.03**, chosen because it has a complete, tested reference environment
(umbrella chart `26.03.00`, including a wallet stub) and because Traceability KIT 8.0.0 is declared
compatible with 26.03.

| Component                   | Version (26.03)        | Notes                                                     |
|-----------------------------|------------------------|-----------------------------------------------------------|
| Tractus-X EDC               | 0.12.0                 | DSP 2025-1, Saturn policies                               |
| Digital Twin Registry       | 0.11.0                 | AAS API v3                                                |
| Identity Hub                | 0.3.2                  | In dev: the umbrella's `ssi-dim-wallet-stub`              |
| Tractus-X SDK (Python)      | 0.8.x                  | EDC/DTR abstraction; see ADR-02                           |
| Traceability KIT            | 8.0.0                  |                                                           |
| Notification API            | 2.0.0 **and** 1.2.1    | 1.2.1 is mandatory in the KIT; see section 6.3            |
| Umbrella (dev/test)         | 26.03.00               |                                                           |

**Readiness for 26.09** (EDC 0.13.0, DTR 0.13.0, models under `io.catenax.industry_core.*`):

- never use Management API endpoints marked as *deprecated* (`/v2/edrs`, `v4alpha/*`, …);
- all EDC/DTR access goes through the SDK, behind our own interfaces;
- aspect model URNs live in one registry (`aspects/registry.py`), never in domain code.

## 4. Overview

```mermaid
flowchart LR
    subgraph Participant["Participant (e.g. Tier-1, BPNL...)"]
        UI["UI (React)"]
        subgraph App["catena-x-simplified (FastAPI)"]
            API["Internal REST API"]
            CORE["Traceability core<br/>(tree, affected parts, forwarding rules)"]
            NOTIF["Notifications<br/>(state machine, inbox/outbox)"]
            ADAPT["Aspect model adapters<br/>(v3 / v4 / industry_core v4 → internal model)"]
            DS["Dataspace client<br/>(Tractus-X SDK: catalog, negotiation, EDR cache)"]
            RECV["Receiving endpoints<br/>/qualitynotifications/receive · /update"]
            DB[("Postgres<br/>twin cache, notifications")]
        end
        EDC["EDC (prerequisite)"]
        DTR["DTR + submodel server<br/>(prerequisite)"]
    end
    PARTNER["Direct partners' EDCs<br/>(customers and suppliers)"]

    UI --> API --> CORE
    CORE --> ADAPT --> DS
    CORE --> NOTIF --> DS
    CORE --> DB
    NOTIF --> DB
    DS --> EDC
    DS --> DTR
    EDC <-->|DSP 2025-1| PARTNER
    EDC -->|data plane| RECV --> NOTIF
```

### 4.1 Modules

| Module          | Responsibility                                                              | Status  |
|-----------------|-----------------------------------------------------------------------------|---------|
| `dataspace`     | Single gateway to EDC/DTR/submodels. Uses the Tractus-X SDK. Contract and EDR cache. | DTR + own submodels ✅; partner consumption, notification sending and asset publishing via EDC ✅ (mock-tested); partner connector health checks ✅ |
| `aspects`       | Per-version aspect model adapters → internal model. Registry of `semanticId`s. | ✅ |
| `storage`       | Local cache of parts and one-level relations; recorded sync runs (SQLAlchemy). | ✅ |
| `traceability`  | Own-twin and partner sync, one-level tree, partner health runs. | ✅ |
| `notifications` | 1.2.1/2.0.0 payloads, state machine, send/receive, recipients and affected parts from the local tree, assisted forwarding. | ✅ (UI follows) |
| `block_notifications` | Block Notification API 2.0.0: payloads and validation, composing the block information from our data and the user's values, one rule set for who may change what, send/receive/update. | ✅ (with UI; off by default) |
| `api`           | REST API for the UI.                                                        | ✅ |
| `web`           | React UI (Tractus-X portal palette).                                        | parts, part detail with tree, sync history, partners, notifications (inbox/outbox, detail, composer, forwarding), partner health ✅ |

## 5. Performance principles (lessons from Trace-X)

Trace-X's weak point was its dependency on IRS: recursive traversal of the full supply chain, with
discovery, EDC negotiation and DTR lookups **at every hop**, in asynchronous jobs. In this app:

1. **Only one level across companies.** Each participant only knows (and only needs to know) its
   direct customers and suppliers. Propagation beyond that happens **through notifications, hop by
   hop**, as the KIT describes — each partner decides whether to forward.
2. **Negotiate once, reuse many times.** Contract agreements and EDRs are stored and reused while
   valid (per partner and per asset), instead of one negotiation per request.
3. **Local cache of partner twins**, with periodic/incremental sync and on-demand refresh;
   the UI always reads from the cache.
4. **Local SQL queries.** The participant's own tree (one-level BoM/usage) and the affected-parts
   calculation run against the local database, in milliseconds.
5. **No IRS.** As of 26.09, IRS is not even compatible with Saturn policies.

## 6. Data and protocols

### 6.1 Aspect models — "read tolerantly, publish the latest"

Many partners still publish **SerialPart 3.x**, which is still in *release* status in the official
models repository. The app accepts every version in use and normalizes them into an internal model.

| Internal model     | Accepted versions (`semanticId`)                                                               |
|--------------------|-----------------------------------------------------------------------------------------------|
| `Part` (serial)    | `io.catenax.serial_part:3.0.0`, `3.0.1`, `4.0.0`; `io.catenax.industry_core.serial_part:4.0.0` |
| `Part` (batch)     | `io.catenax.batch:3.0.0`, `3.0.1`, `4.0.0`; `io.catenax.industry_core.batch:4.0.0`             |
| `Part` (jis)       | `io.catenax.just_in_sequence_part:3.0.0`, `4.0.0`; `io.catenax.industry_core.just_in_sequence_part:4.0.0` |
| `BomRelation`      | `io.catenax.single_level_bom_as_built:3.0.0`, `4.0.0`; `io.catenax.industry_core.single_level_bom_as_built:4.0.0` |
| `UsageRelation`    | `io.catenax.single_level_usage_as_built:3.0.0`, `4.0.0`; `io.catenax.industry_core.single_level_usage_as_built:4.0.0` |

Main v3 → v4 differences (mapped in the adapters): `catenaXId` → `globalAssetId`,
`catenaXsiteId` → `siteId`, `classificationID` → `classificationId`, `date` → `productionDate`,
quantity 2.0.0 → 3.0.0. The concrete version is chosen from the submodel's `semanticId` in the DTR;
no code outside `aspects` is aware of versions.

The `semanticId` is also the only thing that tells the part aspects apart: SerialPart, Batch and
JustInSequencePart payloads of one generation have the same fields. Its `namespace:version` picks
the aspect, as it names the model and so the payload's schema. A `#<Aspect>` fragment naming
another element (`#serialPart`, or `#JustInSequencePart` under `serial_part`) is read by the
namespace all the same and reported to correct: dropping it would lose the part or the relations,
and with them a partner's data. Only then, the payload must have the model's main content
(`childItems`, `parentItems`, `partTypeInformation`), so that, say, a usage payload under the BoM
namespace is refused rather than read as an empty BoM that erases the twin's real one.

A twin should have one part submodel. With several, it is cached once, from (1) a unit
(JustInSequencePart, SerialPart) before a batch, since a unit read as a batch escapes the data
checks; then (2) the newest release (industry_core 4, io.catenax 4, 3.x), the one its publisher
most likely keeps current; then (3) JustInSequencePart before SerialPart at the same release; then
(4) the newest version of one aspect. Part submodels of different aspects on one twin are reported;
two versions of one aspect (normal while migrating) are not.

A just-in-sequence part is one unit, like a serialized part (the data checks treat both alike; only
a batch may be in several places). It is labelled by the combination of its `jisNumber`,
`parentOrderNumber` and `jisCallDate`, as the model says no one of them identifies it alone
(`aspects/identifiers.py`, the only place a part's label is computed).

Invalidated versions (SerialPart 1.x/2.x, BoM 1.x/2.x) are not supported.

### 6.2 Quality notifications

- **Quality Investigation**: customer → direct supplier (top-down).
- **Quality Alert**: supplier → direct customer (bottom-up).
- Header `io.catenax.shared.message_header` with `context`
  `Traceability-QualityNotification-Investigation:2.0.0` / `…-Alert:2.0.0`.
- Affected items referenced by `globalAssetId` (Catena-X ID, `urn:uuid:…`).

State machine (KIT):

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> SENT: send (sender side only)
    SENT --> RECEIVED: delivered
    RECEIVED --> ACKNOWLEDGED: receiver confirms
    ACKNOWLEDGED --> ACCEPTED
    ACKNOWLEDGED --> DECLINED
    ACCEPTED --> CLOSED: sender closes
    DECLINED --> CLOSED: sender closes
    SENT --> CLOSED: sender aborts
    RECEIVED --> CLOSED: sender aborts
    ACKNOWLEDGED --> CLOSED: sender aborts
    CLOSED --> [*]
```

`CLOSED` can only be set by the initiator: to close normally after `ACCEPTED`/`DECLINED`,
or to abort a notification that is no longer relevant.

### 6.3 Notification API versions

KIT 8.0.0 declares **1.2.1 mandatory** and **2.0.0 optional**. 2.0.0 is essentially a superset
(it adds `relatedQualityTaskId`, attachments and `populationFilterList`; `listOfAffectedItems` is no
longer required). Therefore:

- **Receiving**: a single parser (the 2.0.0 superset) accepts both versions; we publish **two
  assets per endpoint**, one with `cx-common:version` `1.2.1` and one with `2.0.0`.
- **Sending**: following the KIT, we pick the asset with the highest compatible version from the
  partner's catalog (`2.0.0` → `1.2.1`) and serialize in that version. If there is no compatible
  version, no negotiation takes place.
- Asset `dct:type`s: `ReceiveQualityInvestigationNotification`,
  `UpdateQualityInvestigationNotification`, `ReceiveQualityAlertNotification`,
  `UpdateQualityAlertNotification` (and `ReceiveBlockNotification`, `UpdateBlockNotification` with
  block notifications on, section 6.5).

### 6.4 Policies

- **Saturn** policies only (CX-0152, ODRL context `https://w3id.org/dspace/2025/1/odrl-profile.jsonld`).
- Notification assets: access policy *active membership* by default (configurable, e.g. a
  `BusinessPartnerNumber` list of known direct partners); usage policy
  `FrameworkAgreement = DataExchangeGovernance:1.0` + `UsagePurpose = cx.core.qualityNotifications:1`
  as the KIT requires.
- Before negotiating, the app validates the offered usage policies against configurable company
  rules; if no offer is compliant, it does not negotiate (KIT requirement).

### 6.5 Block notifications (Block Notification API 2.0.0)

Optional in the KIT and off by default (`CXS_BLOCK_NOTIFICATIONS`): without it nothing is
published, partners get `404`, and the UI shows nothing of them. Only 2.0.0 is spoken; 1.0.0 is
not compatible, so block offers have their own version list (`api_versions.py`) and a 1.0.0
offer is never negotiated. Stored apart from quality notifications (their own tables), so the
quality inbox, its actions and its API are untouched.

- **Identity**: the API has no notification ID. A block is identified per part by *(partner,
  `problemId`, Catena-X ID)*, with at most one ACTIVE block per key (a partial unique index); the
  first message's `messageId` stands for the notification. An update finds its parts by that key;
  `relatedMessageId` only narrows the search. A repeated `messageId` is answered `405`, as the API
  defines; an exact repeat with a new `messageId` (a retry) is accepted without storing twice.
- **Problem ID**: always the customer's reference of the problem, entered by the user (suggested
  from the customer's investigations), compared exactly, never generated.
- **What is sent**: each part's block information is composed from our data (Catena-X ID, customer
  part ID, local identifiers, production date) and the user's values (once for all parts, with
  exceptions per part); our data wins over a value for all parts, a contradicting exception is
  refused, a missing required value is refused with a sentence. Two conversions only: a date
  without a time is sent as that day at 00:00:00 without a time zone, and a local identifier key
  the API does not know becomes `customKey:<key>`. The customer comes from our usage relations.
- **Who may change what** (`block_notifications/states.py`), the same for our updates and
  partners': ACTIVE only in the first message; `PART_BLOCKED` only by the receiver; `CANCELED` by
  either side; both final; only the sender closes; closing changes no part. Partners' repeats are
  accepted, ours refused. An update applies completely or not at all (`422` naming every part).
- **Feedback**: `PART_BLOCKED` is sent only to a partner with `block_feedback_agreed` (the KIT's
  prior agreement); otherwise it is kept locally (`local_only`), and the partner's updates are
  judged against the status *it* knows (ACTIVE).
- **Receiving**: parts unknown locally are accepted (parts to block are often still in stock).
  Timestamps and the header's `context` are read tolerantly, as the API's own examples break its
  patterns; everything else the schema requires is required. Every payload in the tests is
  validated against the official specification (`backend/tests/fixtures/openapi`).

## 7. Main flows

### 7.1 Alert propagated hop by hop

```mermaid
sequenceDiagram
    participant T2 as Tier-2 (app)
    participant T1 as Tier-1 (app)
    participant OEM as OEM (app)
    Note over T2: Defective batch of cells
    T2->>T2: affected parts = batch items delivered to Tier-1 (local usage)
    T2->>T1: Alert (listOfAffectedItems = cells) via EDC
    T1->>T1: RECEIVED → ACKNOWLEDGED
    T1->>T1: local BoM: which modules contain these cells?
    T1->>OEM: new Alert (affected modules), linked locally to the Tier-2 alert
    OEM->>OEM: local BoM: which vehicles contain these modules?
    OEM-->>T1: update ACCEPTED
    T1-->>T2: update ACCEPTED
```

Each hop is an independent notification between direct partners. The app links it to the previous
hop locally (`forwarded_from`); `relatedMessageId` is only set when the recipient knows the
referenced notification (same partner), as the message header model prescribes. No node needs to
see the full chain.

### 7.2 Investigation

Symmetric: the OEM investigates a module with Tier-1, which identifies the cells in its BoM and opens
an investigation with Tier-2.

### 7.3 Identifiers and delivery

- `notificationId` identifies the notification and is shared by both sides for its whole life;
  every message (send or update) gets a new `header.messageId`.
- Updates reference the notification by `notificationId`; for implementations that reference it by
  its first message instead, an update whose `relatedMessageId` matches that message is accepted
  too.
- Sending: `CREATED → SENT`, then `RECEIVED` when the partner answers with success (HTTP 201). A
  failed delivery returns the draft to `CREATED` with the error, so it can be retried.
- Status changes (acknowledge, accept, decline, close) are applied locally only once the partner
  accepted the update. Partners may skip intermediate states, but never move a notification
  backwards or change a final decision.
- Received notifications with affected items unknown locally are accepted (and shown as unknown)
  rather than rejected with `422`: a stale cache must not drop a quality notification.

## 8. Development and test environment

- **Unit tests**: no infrastructure; EDC/DTR are mocked behind the `dataspace` module interfaces.
  The aspect adapters are tested against the official example payloads of
  `eclipse-tractusx/sldt-semantic-models`; the SDK-based DTR client against mocked AAS v3 HTTP
  responses.
- **Local development**: `backend/devtools/mock_participant.py` serves a small DTR + submodel
  server (battery modules: SerialPart 3.0.0, and JustInSequencePart in its three versions for the
  modules delivered in sequence to the OEM), enough to run the API and UI without a dataspace. It
  is not a conformance test. Its JIS payloads are the official examples with other values, checked
  against the official schemas in the tests.
- **Three-company demo**: `backend/devtools/demo_network.py` runs Tier-2 (SerialPart/Usage 3.0.0),
  Tier-1 and the OEM, each with its own app, database and mock registry. In this development mode
  (`CXS_DEV_DIRECT`) partner twins are read straight from the partners' registries and
  notifications are posted straight to the partners' apps — the whole hop-by-hop flow, without
  EDCs, contracts or policies. It is flagged in the UI and the logs and never meant for a dataspace.
- **Integration/E2E**: umbrella chart `26.03.00` (local Kubernetes, e.g. kind/minikube), which already
  ships three participants with EDC + DTR + submodel server (`tx-data-provider`, `dataconsumerOne`,
  `dataconsumerTwo`) and the wallet stub. Mapping to the demo scenario:

| Umbrella participant  | Role in the scenario | Aspect models published (seeding) |
|-----------------------|----------------------|-----------------------------------|
| `dataconsumerTwo`     | Tier-2 (cells)       | **v3** ("lagging" partner)        |
| `tx-data-provider`    | Tier-1 (modules)     | v4                                |
| `dataconsumerOne`     | OEM (vehicles)       | v4                                |

Having one node on v3 ensures the mixed-version scenario is tested from day one.

## 9. Stack

| Layer      | Choice                                    |
|------------|-------------------------------------------|
| Backend    | Python 3.12+, FastAPI, SQLAlchemy, Tractus-X SDK |
| Database   | PostgreSQL 15+                            |
| Frontend   | React + TypeScript (Vite)                 |
| Deployment | Container image, Docker Compose, Helm chart ✅                |
| CI         | GitHub Actions: lint, format, tests, UI build |

## 10. Phases

1. **Core** ✅ — `aspects` adapters (v3, v4, industry_core v4), own DTR read via the SDK with
   pagination, value-only submodel reads with href rewriting, local cache, own-twin sync (manual
   and periodic, with per-submodel issue reporting, stale-part removal and a recorded sync
   history), one-level tree, REST API, web UI (parts, part detail with tree, sync history), mock
   participant, CI.
2. **Partners and notifications** ✅ — in three pull requests:
   1. *Partner consumption* ✅ — direct partners derived from own BoM/usage relations; connector
      address from settings or the API; DTR negotiation (`dct:type` DigitalTwinRegistry), lookup by
      Catena-X ID, per-asset negotiation from the descriptor's `subprotocolBody`, SerialPart/Batch
      cached as partner parts; usage-policy allow-list; EDR reuse through the SDK connection manager.
   2. *Notifications* ✅ — 8 EDC assets (receive/update × alert/investigation × 1.2.1/2.0.0) with
      KIT policies, published at startup; one parser for both versions; sending picks the highest
      compatible version in the partner's catalog; KIT state model; recipients and affected parts
      from the local tree; assisted forwarding; message log; REST API.
   3. *UI* ✅ — partners (connector editing, partner sync), notification inbox/outbox, notification
      detail with the state path and actions, composer for alerts and investigations with
      recipients from the local tree, next-hop forwarding.
   4. *Partner health* ✅ — preparation for phase 3: checks a partner's connector with the same
      SDK path the app uses, at three cumulative levels — *discovery* (counter-party address),
      *catalog* (DTR offer and the notification offers for the partner's roles, with a warning on
      an incompatible version) and *full* (negotiates the DTR and reads one shell descriptor
      through the EDR). The full level creates negotiation and transfer state in both connectors,
      so it requires explicit confirmation. Checks run one at a time, are stored per partner
      (`partner_checks`) with their steps, and error details are scrubbed of credentials. In dev
      direct mode the partner's app and DTR are probed instead, and the result is reported as
      *skipped* rather than healthy, since nothing went through an EDC.
3. **Real connectors** ✅ — the three umbrella participants seeded and running the app
   ([deploy/umbrella](../deploy/umbrella/README.md#status)): partner reads through the EDCs, full
   partner checks and an alert Tier-2 → Tier-1 → OEM and back; a one-off local test against a
   production EDC and DTR (own submodels read through the own EDC when the data plane wants an EDR;
   endpoint and token reused per shared asset); Jupiter partners over DSP 0.8; settings entered in
   the UI; private CA certificates.
4. **Extensions** — Block Notifications 2.0.0 ✅ (sending, receiving, updates both ways, UI,
   partner checks of the block assets; tested automatically and in the demo, not yet through real
   EDCs), qualityTask/ZeroKmFailure, migration to 26.09.

## 11. Decisions (summary ADRs)

- **ADR-01 — Catena-X infrastructure is a prerequisite.** The app does not install EDC/DTR/wallet; it consumes them.
- **ADR-02 — Python + Tractus-X SDK.** The official SDK covers catalog, negotiation, EDRs (Jupiter and
  Saturn) and DTR, and tracks the community's versions; this avoids reimplementing and maintaining that layer.
- **ADR-03 — 26.03 baseline, ready for 26.09.** Complete reference environment; migration limited to
  configuration and the `dataspace` module.
- **ADR-04 — No IRS; hop-by-hop propagation.** See section 5.
- **ADR-05 — Saturn first.** Jupiter ends at the end of 2026; partners still on it are reached over DSP 0.8 through the own Saturn EDC.
- **ADR-06 — Tolerant aspect models (v3 + v4).** Most partners are still on SerialPart 3.
- **ADR-07 — Notification API 1.2.1 + 2.0.0.** 1.2.1 is mandatory in the KIT; 2.0.0 is a superset.
- **ADR-08 — Block notifications apart and off by default.** Optional in the KIT and with their own
  model (no notification ID, a status per part), they have their own tables, endpoints and UI,
  behind `CXS_BLOCK_NOTIFICATIONS`; nothing in quality notifications changes (section 6.5).

## 12. Risks and open questions

- **Wallet**: Tractus-X releases do not include a complete FOSS identity wallet; in production this
  depends on the participant's identity solution (out of scope). In dev the wallet stub is used.
- **Partners on Jupiter until the end of 2026**: reached over DSP 0.8 through the own (Saturn) EDC;
  connector discovery falls back to `dataspace-protocol-http` with the BPNL as counter-party ID.
  Their catalogs spell policies the Jupiter way (`cx-policy:` operands, `odrl:eq`), so accepted
  policies are compared by meaning and the equivalent offer is handed to the SDK, which compares
  literally. Jupiter partners often offer different constraints (e.g. the DTR without
  `Membership`); those still need their own accepted policy.
- **Tractus-X SDK and EDC 0.12.0**: partner consumption uses the SDK's Saturn consumer
  (`/v3/catalog`, `/v3/contractnegotiations`, `/v3/edrs`, `/v4alpha/connectordiscovery`). It is
  tested against a mocked SDK and mocked data planes, and has run against real EDCs on the
  umbrella lab and, once, against a production EDC. EDC 0.13 (26.09) moves connector discovery to
  `/v3`.
- **Block notifications through real EDCs**: tested automatically (two apps, each with its own
  database) and in the three-company demo without EDCs, not yet in the umbrella lab. A
  `PART_BLOCKED` kept locally (no feedback agreed) is not sent when the agreement comes later.
- **Notification sender identity**: the receiving endpoints trust `senderBpn` in the payload. They
  must only be reachable through our EDC's data plane (which enforces the contract) and are
  protected by `CXS_NOTIFICATION_API_KEY`; matching the BPNL of the contract agreement is a later
  hardening step.
- **Connector addresses**: partners' DSP endpoints come from `CXS_PARTNER_CONNECTORS` or the API;
  the Setup page can look them up in the dataspace's discovery services (Discovery Finder → EDC
  Discovery, or the EDC Discovery directly when only its address is published) by BPNL, and the
  user picks one. Partner names come from the BPDM Pool. Both use a
  technical user of the central IdP (`CXS_CENTRAL_IDP_*`), separate from the DTR's credentials.
- **Partner names through an EDC**: where the operating company offers the golden record only
  through its connector (Cofinity-X: the Business Partner Explorer, `CXS_BP_EXPLORER_*`), our EDC
  negotiates for the explorer's asset like for a partner's registry (`BpExplorer` in
  `dataspace/business_partners.py`): the asset is found in its catalog (or set as
  `CXS_BP_EXPLORER_ASSET_ID`), the EDR is reused for a minute, and a BPNL is resolved with the
  Pool's `/v6/members` search (`POST {endpoint}/legal-entities/search`, `{"bpnLs": [bpnl]}`; the
  asset points at the versioned path already). It wins over a directly reached BPDM Pool. Its
  connection test reads the catalog only; the first name lookup negotiates.
- **Settings entered in the UI**: an admin (one local account, `CXS_ADMIN_PASSWORD_HASH`) can enter
  the connection settings on the Setup page. The deployment's settings win and are locked; the
  stored ones fill the gaps, secrets encrypted with a key derived from `CXS_SECRET_KEY`. A change
  rebuilds the adapters in place (the runners keep their locks), so no restart is needed. Only
  administration needs the login; single sign-on with the company's IdP is a later option.
- **EDR cache**: negotiated contracts are reused per process (SDK in-memory connection manager),
  and the endpoint and token of an asset for `token_ttl_seconds` (60 s) in the partner client, so
  many submodels of one shared asset cost one negotiation; a restart re-negotiates. A persistent connection manager is a later option.
- **Schema migrations**: Alembic migrations are applied at startup. Databases created before
  migrations existed are adopted (missing tables created, then stamped as current).
- **Partner IDs**: Catena-X IDs are compared verbatim (only a missing `urn:uuid:` prefix is
  added); case differences between publishers would not match.
