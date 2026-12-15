"""CSRF tests: a page on another site must not be able to make a signed-in
browser change data here."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

HOST = 'localhost'  # Flask's test client sends Host: localhost


@pytest.fixture
def app_module(monkeypatch, tmp_path):
    for var in ('DEMO_MODE', 'APP_ENV', 'RAILWAY_ENVIRONMENT_NAME',
                'RAILWAY_ENVIRONMENT', 'RAILWAY_PROJECT_ID'):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv('APP_SECRET_KEY', 'k')
    monkeypatch.setenv('APP_PASSWORD', 'pw')
    monkeypatch.setenv('APP_USERNAME', 'owner')
    import db.connection
    monkeypatch.setattr(db.connection, 'DB_PATH', str(tmp_path / 'test.db'))
    sys.modules.pop('app', None)
    import app
    from db.schema import init_db
    init_db()
    yield app
    sys.modules.pop('app', None)


@pytest.fixture
def client(app_module):
    c = app_module.app.test_client()
    assert c.post('/login', data={'username': 'owner', 'password': 'pw'},
                  headers={'Origin': f'http://{HOST}'}).status_code == 302
    return c


def _put_settings(client, headers):
    return client.put('/api/settings', json={'business_name': 'Hacked'}, headers=headers)


def test_cross_site_origin_is_blocked(client):
    r = _put_settings(client, {'Origin': 'https://evil.example'})
    assert r.status_code == 403
    assert client.get('/api/settings').get_json()['business_name'] != 'Hacked'


def test_null_origin_is_blocked(client):
    # sandboxed iframes and some redirects send Origin: null
    assert _put_settings(client, {'Origin': 'null'}).status_code == 403


def test_cross_site_referer_is_blocked_when_no_origin(client):
    assert _put_settings(client, {'Referer': 'https://evil.example/page'}).status_code == 403


def test_lookalike_host_is_blocked(client):
    assert _put_settings(client, {'Origin': f'http://{HOST}.evil.example'}).status_code == 403


def test_same_origin_is_allowed(client):
    assert _put_settings(client, {'Origin': f'http://{HOST}'}).status_code == 200
    assert client.get('/api/settings').get_json()['business_name'] == 'Hacked'


def test_same_origin_referer_is_allowed(client):
    assert _put_settings(client, {'Referer': f'http://{HOST}/'}).status_code == 200


def test_forwarded_host_behind_proxy_is_allowed(client):
    r = _put_settings(client, {'Origin': 'https://vendorvault.up.railway.app',
                               'X-Forwarded-Host': 'vendorvault.up.railway.app'})
    assert r.status_code == 200


def test_non_browser_clients_without_origin_still_work(client):
    # curl / the smoke test send neither header; they still need the cookie
    assert _put_settings(client, {}).status_code == 200


def test_cross_site_login_is_blocked(app_module):
    r = app_module.app.test_client().post(
        '/login', data={'username': 'owner', 'password': 'pw'},
        headers={'Origin': 'https://evil.example'})
    assert r.status_code == 403


def test_get_requests_are_not_checked(client):
    assert client.get('/api/settings', headers={'Origin': 'https://evil.example'}).status_code == 200


def test_session_cookie_flags(app_module):
    cfg = app_module.app.config
    assert cfg['SESSION_COOKIE_SAMESITE'] == 'Lax'
    assert cfg['SESSION_COOKIE_HTTPONLY'] is True
