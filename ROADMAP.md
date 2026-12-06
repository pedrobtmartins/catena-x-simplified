# Roadmap

Phases 1 to 3 are done:
- **Phase 1:** core, registry sync and UI.
- **Phase 2:** partners and quality notifications.
- **Phase 3:** the umbrella lab and a local test against production EDCs.

What comes next is below. What the app does not include today is in [what the app does](docs/what-the-app-does.md#not-yet-included).

## Now

| Item | Why |
|---|---|
| EDC contracts kept across restarts | Today every restart, and every settings save, negotiates again with every partner. |
| Release 26.09 | EDC 0.13 moves connector discovery to `/v3`, and `industry_core` models become the default. |

## Next

| Item | Why |
|---|---|
| Block notifications through real EDCs | They are done and tested automatically and in the demo without EDCs, not yet in the umbrella lab. |
| Send a *blocked* answer kept locally once feedback is agreed | Today it stays in the app even after the partner agreed ([known limit](docs/whats-new.md#known-limits)). |
| Quality tasks and ZeroKmFailure | The rest of the Traceability KIT's quality use cases. |
| Check a notification's sender against the contract | Today the receiver trusts `senderBpn` in the payload. |
| Single sign-on | Administration with the company's identity provider instead of one local account. |
| Python 3.13 | The private CA test fails under the stricter X.509 checks, and CI only runs 3.12. |
| Web unit tests | `web/` has no tests yet; CI only builds it. |

## Later

- **A pilot with real partners:** quality alerts and investigations with partners outside the lab, through their production connectors. This waits until a partner is available; until then, notifications are tested in the umbrella lab.

This roadmap is a plan, not a promise. Ideas and questions are welcome as [issues](https://github.com/pedrobtmartins/catena-x-simplified/issues).
