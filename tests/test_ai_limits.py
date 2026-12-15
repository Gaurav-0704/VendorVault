"""Tests for the AI spend guard (services/ai_limits.py) and its wiring into
the /api/ai/* endpoints. No real model calls are made."""

import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from services.ai_limits import AILimiter


class FakeClock:
    def __init__(self):
        self.t = 1_000_000.0
        self.day = date(2026, 12, 12)

    def time(self):
        return self.t

    def today(self):
        return self.day


def _limiter(per_client_hour, per_day):
    clock = FakeClock()
    return AILimiter(per_client_hour, per_day, clock=clock.time, today=clock.today), clock


def test_per_client_hourly_cap():
    lim, _ = _limiter(per_client_hour=3, per_day=100)
    assert [lim.check('a') for _ in range(3)] == [None, None, None]
    assert 'hourly' in lim.check('a')
    assert lim.check('b') is None  # other clients unaffected


def test_hourly_window_rolls():
    lim, clock = _limiter(per_client_hour=2, per_day=100)
    lim.check('a')
    clock.t += 1800
    lim.check('a')
    assert lim.check('a') is not None
    clock.t += 1801  # first call is now over an hour old
    assert lim.check('a') is None


def test_daily_cap_is_global_and_resets_next_day():
    lim, clock = _limiter(per_client_hour=100, per_day=3)
    for client in ('a', 'b', 'c'):
        assert lim.check(client) is None
    assert 'daily' in lim.check('d')
    clock.day = date(2026, 12, 13)
    assert lim.check('d') is None


def test_refused_calls_are_not_counted():
    lim, clock = _limiter(per_client_hour=1, per_day=2)
    lim.check('a')
    for _ in range(5):
        assert lim.check('a') is not None
    assert lim.check('b') is None  # day budget still had room for one more


def test_zero_disables_a_cap():
    lim, _ = _limiter(per_client_hour=0, per_day=0)
    assert all(lim.check('a') is None for _ in range(500))


# --- Endpoint wiring ---------------------------------------------------------

@pytest.fixture
def client(monkeypatch, tmp_path):
    for var in ('DEMO_MODE', 'APP_ENV', 'RAILWAY_ENVIRONMENT_NAME',
                'RAILWAY_ENVIRONMENT', 'RAILWAY_PROJECT_ID'):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv('APP_SECRET_KEY', 'k')
    monkeypatch.setenv('APP_PASSWORD', 'pw')
    monkeypatch.setenv('APP_USERNAME', 'owner')
    import db.connection
    monkeypatch.setattr(db.connection, 'DB_PATH', str(tmp_path / 'test.db'))
    sys.modules.pop('app', None)
    import app as app_module
    from db.schema import init_db
    init_db()

    from services import ai
    import routes.ai as ai_routes
    monkeypatch.setattr(ai, 'is_enabled', lambda: True)
    monkeypatch.setattr(ai, 'reorder_suggestions', lambda *a, **k: 'buy rice')
    monkeypatch.setattr(ai, 'confirmation_message', lambda *a, **k: 'ok')
    lim, _ = _limiter(per_client_hour=2, per_day=100)
    monkeypatch.setattr(ai_routes, 'limiter', lim)

    c = app_module.app.test_client()
    assert c.post('/login', data={'username': 'owner', 'password': 'pw'}).status_code == 302
    yield c
    sys.modules.pop('app', None)


def test_endpoint_returns_429_over_the_cap(client):
    assert client.get('/api/ai/reorder').status_code == 200
    assert client.post('/api/ai/confirm', json={}).status_code == 200
    r = client.get('/api/ai/reorder')
    assert r.status_code == 429
    assert r.get_json()['error'] == 'rate_limited'


def test_clients_are_keyed_by_forwarded_ip(client):
    for _ in range(2):
        client.get('/api/ai/reorder', headers={'X-Forwarded-For': '1.1.1.1'})
    assert client.get('/api/ai/reorder', headers={'X-Forwarded-For': '1.1.1.1'}).status_code == 429
    assert client.get('/api/ai/reorder', headers={'X-Forwarded-For': '2.2.2.2'}).status_code == 200


def test_confirmation_prompt_input_is_capped():
    """confirmation_message builds its prompt from the request body; it must
    not pass an unbounded payload to the model."""
    from services import ai
    captured = {}
    original = ai._run
    ai._run = lambda model, system, prompt, max_tokens=700: captured.setdefault('p', prompt)
    try:
        ai.confirmation_message({
            'customer': 'x' * 10_000,
            'lines': [{'quantity': 1, 'item': 'y' * 10_000}] * 500,
        })
    finally:
        ai._run = original
    assert len(captured['p']) < 2_500
