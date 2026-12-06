"""Reconnect policy for a tunnel that silently stopped passing traffic.

The CLI status can keep saying "connected" while the core is already in its
recovery loop.  This module is deliberately network-agnostic: it turns the two
failure signals (a tunnel-log health event and a disconnected status) into one
reconnect decision with a grace period and a retry backoff.

A manual disconnect disarms the policy; a successful connection arms it again.
"""
from __future__ import annotations

GRACE_SECONDS = 15.0
RETRY_DELAYS = (30.0, 60.0, 120.0, 300.0)
# A tunnel that survives this long after a reconnect is treated as fixed;
# the retry backoff then starts from the first delay again.
STABLE_SECONDS = 300.0


class ReconnectWatchdog:
    """Decide *when* to reconnect; the caller performs the actual connect."""

    def __init__(self, grace_seconds: float = GRACE_SECONDS,
                 retry_delays: tuple[float, ...] = RETRY_DELAYS,
                 stable_seconds: float = STABLE_SECONDS) -> None:
        self._grace = max(0.0, float(grace_seconds))
        self._delays = tuple(float(delay) for delay in retry_delays) or (30.0,)
        self._stable = max(0.0, float(stable_seconds))
        self._armed = False
        self._failure_since: float | None = None
        self._disconnected_since: float | None = None
        self._retry_at = 0.0
        self._attempts = 0
        self._success_at: float | None = None
        self._pending_retry = False

    @property
    def armed(self) -> bool:
        return self._armed

    @property
    def attempts(self) -> int:
        return self._attempts

    def connected(self) -> None:
        """Arm the policy and clear every pending failure/retry.

        The backoff counter survives: a reconnect that is followed by another
        failure soon after must keep escalating.  ``reset`` starts it over.
        """
        self._armed = True
        self._failure_since = None
        self._disconnected_since = None
        self._retry_at = 0.0
        self._success_at = None
        self._pending_retry = False

    def reset(self) -> None:
        """Arm after a manual connection; the retry backoff starts over."""
        self.connected()
        self._attempts = 0

    def disarm(self) -> None:
        """Stop reconnecting until the next successful manual connection."""
        self._armed = False
        self._failure_since = None
        self._disconnected_since = None
        self._retry_at = 0.0
        self._attempts = 0
        self._success_at = None
        self._pending_retry = False

    def disconnected(self, now: float) -> None:
        """Start the grace period for a status-level disconnect."""
        if self._armed and self._disconnected_since is None:
            self._disconnected_since = now

    def other(self) -> None:
        """A non-disconnected status (connecting/unknown) clears that grace."""
        self._disconnected_since = None

    def note_health_failure(self, now: float) -> None:
        if self._armed and self._failure_since is None:
            self._failure_since = now

    def note_health_recovered(self, now: float) -> None:
        """The CLI proved the tunnel is up again; cancel any pending retry.

        After our own reconnect the CLI logs the same ``CONNECTED`` line, so a
        recovery must not erase the retry spacing: only a long stable period
        does that.
        """
        self._failure_since = None
        self._disconnected_since = None
        self._pending_retry = False
        if self._attempts:
            if self._success_at is None:
                self._success_at = now
            return
        self._retry_at = 0.0

    def should_attempt(self, now: float, busy: bool) -> bool:
        if (self._success_at is not None
                and now - self._success_at >= self._stable):
            # The tunnel stayed up long enough: the next failure is a new
            # incident and must not inherit an inflated retry delay.
            self._attempts = 0
            self._success_at = None
            self._retry_at = 0.0
        if not self._armed or busy:
            return False
        if self._pending_retry:
            return now >= self._retry_at
        if now < self._retry_at:
            return False
        if (self._failure_since is not None
                and now - self._failure_since >= self._grace):
            return True
        if (self._disconnected_since is not None
                and now - self._disconnected_since >= self._grace):
            return True
        return False

    def _delay(self) -> float:
        index = min(max(self._attempts - 1, 0), len(self._delays) - 1)
        return self._delays[index]

    def attempt_started(self, now: float) -> None:
        self._attempts += 1
        self._pending_retry = False
        self._retry_at = now + self._delay()
        self._success_at = None
        self._failure_since = None
        self._disconnected_since = None

    def attempt_failed(self, now: float) -> None:
        self._pending_retry = True
        self._retry_at = now + self._delay()
        self._failure_since = None
        self._disconnected_since = None

    def attempt_succeeded(self, now: float) -> None:
        """The reconnect worked; keep spacing retries in case it flaps."""
        self._armed = True
        self._failure_since = None
        self._disconnected_since = None
        self._pending_retry = False
        self._success_at = now
        self._retry_at = now + self._delay()
