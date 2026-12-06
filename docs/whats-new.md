# What's new: block notifications

For companies already running the app. This release adds the Traceability KIT's **block
notifications** (Block Notification API 2.0.0): asking a customer to block or sort out parts you
delivered, and answering such requests from your suppliers, part by part. They are optional in the
KIT and **off by default**. What the app does with them is described in
[what the app does](what-the-app-does.md#6-exchanges-block-notifications-optional-off-by-default).

## When you upgrade

- **The database is migrated at startup**, as with every release: three migrations (0005 to 0007)
  add the tables `block_notifications`, `block_parts` and `block_messages`, and the column
  `partners.block_feedback_agreed` (false for every partner). Nothing existing is changed or
  removed. Back up the database first, as before any upgrade.
- **Nothing else changes while block notifications are off**: every page looks and works as before
  (the existing pages were compared with the previous version, screenshot by screenshot), quality
  alerts and investigations are unchanged, and no asset is added to your EDC.
- **The API only gains**: `block_notifications` in `GET /api/health`, `block_feedback_agreed` on
  partners, `block_notifications` on partner checks, and the new endpoints `/api/blocks…` (`503`
  while off) and `/api/blocknotifications/*` (`404` while off). Scripts that read the API keep
  working unless they compare whole objects.

## Switching block notifications on

1. **Set `CXS_BLOCK_NOTIFICATIONS=true`** for the app (environment, `deploy/.env` with Docker
   Compose, `config` in the Helm values) and restart. It is not a setting of the Setup page.
2. **Your EDC gets two more assets** at startup, next to the eight for quality notifications:
   `ReceiveBlockNotification` and `UpdateBlockNotification` in version 2.0.0, with the same access
   and usage policies (`<prefix>-receive-block-2.0.0`, `<prefix>-update-block-2.0.0`, the prefix being
   `CXS_NOTIFICATION_ASSET_PREFIX`).
3. **Keep the new endpoints private**: if your ingress or proxy keeps `/api/qualitynotifications/*`
   away from the internet, do the same for `/api/blocknotifications/*`. They are protected by the
   same `CXS_NOTIFICATION_API_KEY`.
4. **Agree on feedback with your partners first.** The KIT allows telling a supplier that you
   blocked its parts only if both companies agreed to it beforehand. Record the agreement per
   partner on the **Partners** page (*Edit* → *Block feedback agreed*), or on a received block
   notification. Until then, *blocked* answers stay in the app; *canceled* is always sent.
5. **Partner checks** at the catalog level now also report a partner's block notification assets,
   on their own: a partner without them is not shown as unhealthy.

Switching them off again hides them in the app and stops publishing their assets, but **does not
delete the two assets from your EDC**: delete them (and their contract definitions) there, or
partners that still find them get `404`. Block notifications already exchanged stay in the
database and reappear when you switch them on again.

## Using them

- **Sending** starts from one of your parts (*Send block notification*); the customer is the one
  your data says received the parts. The form shows which values come from your data and which
  you fill in; nothing else is added. The **problem ID** is the customer's reference of the
  problem — ask for it if the customer has not sent you an investigation that the app can suggest.
- **Received** block notifications appear in the inbox next to alerts and investigations, and are
  counted in the menu. Parts you do not know are accepted: find them with the delivery note,
  package and identifiers shown.
- **No status goes back**: *blocked* and *canceled* are final; to block a part again, the supplier
  sends a new block notification. **Closing does not cancel anything**: parts still to block stay
  blocked until they are canceled.

## Known limits

- A *blocked* answer kept in the app because no feedback was agreed is **not sent later**, when the
  agreement is recorded afterwards.
- The receiver has no separate *acknowledge*: its first answer acknowledges the notification.
- Block notifications are not forwarded to the next hop, unlike quality notifications.
- They have been tested with automated tests and in the three-company demo without EDCs, **not yet
  through real EDCs** (neither in the umbrella lab nor with a partner).
