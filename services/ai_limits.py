# Gaurav Singh Thakur — MIT License
#
# Spend guard for the AI endpoints. The public demo shares one login, so
# without this any visitor could loop /api/ai/digest and run up the bill on
# whatever Anthropic key is saved in Settings.
#
# Two caps, both in memory:
#   - per client, per rolling hour  (AI_MAX_CALLS_PER_CLIENT_HOUR, default 10)
#   - whole app, per calendar day   (AI_MAX_CALLS_PER_DAY,         default 100)
# A value of 0 or less turns that cap off.
#
# Limits: counters live in this process, so they reset on restart and aren't
# shared across workers. That's fine for the single-process deploy this app
# uses. The client key comes from X-Forwarded-For, which a client can spoof;
# the daily cap is the real ceiling on spend because it doesn't depend on it.

import os
import threading
import time
from collections import defaultdict, deque
from datetime import date


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


class AILimiter:
    def __init__(self, per_client_hour=None, per_day=None, clock=time.time, today=date.today):
        self.per_client_hour = (per_client_hour if per_client_hour is not None
                                else _env_int('AI_MAX_CALLS_PER_CLIENT_HOUR', 10))
        self.per_day = per_day if per_day is not None else _env_int('AI_MAX_CALLS_PER_DAY', 100)
        self._clock = clock
        self._today = today
        self._lock = threading.Lock()
        self._client_calls = defaultdict(deque)
        self._day = None
        self._day_count = 0

    def check(self, client_key):
        """Records one call and returns None if allowed, or a short reason string
        if a cap is hit. A refused call is not counted."""
        now = self._clock()
        with self._lock:
            today = self._today()
            if today != self._day:
                self._day, self._day_count = today, 0
            if self.per_day > 0 and self._day_count >= self.per_day:
                return 'daily AI limit reached for this app'

            calls = self._client_calls[client_key]
            while calls and now - calls[0] >= 3600:
                calls.popleft()
            if self.per_client_hour > 0 and len(calls) >= self.per_client_hour:
                return 'hourly AI limit reached, try again later'

            calls.append(now)
            self._day_count += 1
            return None


def client_key(request):
    """Best-effort client id: first X-Forwarded-For hop (Railway's proxy sets it),
    else the socket address."""
    fwd = request.headers.get('X-Forwarded-For', '')
    first = fwd.split(',')[0].strip()
    return first or request.remote_addr or 'unknown'


limiter = AILimiter()
