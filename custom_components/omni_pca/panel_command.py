"""Send a command to the panel from an entity or service call.

The client raises library exceptions that Home Assistant does not know
about. A ``RequestTimeoutError`` (the panel sent no reply) or a dropped
connection would reach Home Assistant as a bare ``TimeoutError`` or
``OSError``. That aborts the calling script or automation, and
``continue_on_error`` cannot catch it, because it only covers
``HomeAssistantError``. Seen on a real Omni IIe: the panel occasionally
leaves one unit command unanswered while it is busy with the one before.

``run_panel_command`` turns every failure into a ``HomeAssistantError``.
For commands that are safe to send twice (unit levels, zone bypass,
thermostat setpoints) it also retries once after a timeout.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from homeassistant.exceptions import HomeAssistantError

from omni_pca.commands import CommandFailedError

_LOGGER = logging.getLogger(__name__)

# Pause before the retry, so the panel can finish whatever kept it from
# answering the first time.
RETRY_DELAY_S = 0.5


async def run_panel_command(
    send: Callable[[], Awaitable[object]],
    what: str = "command",
    *,
    retry: bool = True,
) -> None:
    """Await ``send()``, mapping library errors to ``HomeAssistantError``.

    ``retry`` resends once after a timeout. Pass ``retry=False`` for
    commands that must not run twice if the first one did reach the
    panel and only its reply was lost (buttons/macros, security
    commands, raw commands).
    """
    attempts = 2 if retry else 1
    for attempt in range(1, attempts + 1):
        try:
            await send()
        except CommandFailedError as err:
            raise HomeAssistantError(f"Panel rejected {what}: {err}") from err
        # TimeoutError is a subclass of OSError, so it must come first.
        except TimeoutError as err:
            if attempt < attempts:
                _LOGGER.warning(
                    "No reply from the panel for %s; retrying once", what
                )
                await asyncio.sleep(RETRY_DELAY_S)
                continue
            suffix = " after one retry" if retry else ""
            raise HomeAssistantError(
                f"No reply from the panel for {what}{suffix}"
            ) from err
        except OSError as err:
            raise HomeAssistantError(
                f"Panel connection error during {what}: {err}"
            ) from err
        else:
            return
