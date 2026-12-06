"""The versions of the Traceability KIT's notification APIs we speak, and how an offered version
is matched against them.

This module imports nothing from the app, so both the domain packages (``notifications``,
``block_notifications``) and the ``dataspace`` layer can use it without importing each other.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

# Notification API (quality alerts and investigations), preferred first.
NOTIFICATION_API_VERSIONS = ("2.0.0", "1.2.1")
# Block Notification API: only 2.0.0; the KIT says 1.0.0 is no longer compatible.
BLOCK_NOTIFICATION_API_VERSIONS = ("2.0.0",)


def api_version_of(
    offered: str | None, supported: Sequence[str] = NOTIFICATION_API_VERSIONS
) -> str | None:
    """Map an offered ``cx-common:version`` (``2``, ``2.0``, ``1.2.1`` …) to the API version we
    serialize, by major version; ``None`` if we do not speak it.

    ``supported`` is the list of one API: the Notification API's by default. Other APIs pass
    their own (the Block Notification API speaks only 2.0.0, and its 1.0.0 is not compatible),
    so that an offer is never matched against another API's versions.
    """
    match = re.match(r"^\s*v?(\d+)", offered or "")
    if not match:
        return None
    major = int(match.group(1))
    return next((v for v in supported if int(v.split(".")[0]) == major), None)
