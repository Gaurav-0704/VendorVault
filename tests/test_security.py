"""Security regression tests for app.py.

Covers three holes found in review:
  1. /login pre-filled the real password for everyone.
  2. static_folder='.' served the project root (source, .env, SQLite DB).
  3. The session secret fell back to a hardcoded string in production.

app.py reads its config at import time, so each test re-imports it with the
environment it needs.
"""

import importlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

_ENV_VARS = ('DEMO_MODE', 'APP_SECRET_KEY', 'APP_USERNAME', 'APP_PASSWORD', 'APP_ENV',
             'RAILWAY_ENVIRONMENT_NAME', 'RAILWAY_ENVIRONMENT', 'RAILWAY_PROJECT_ID')
_USER, _PASSWORD = 'owner', 'S3cret-test-pw'


@pytest.fixture
def load_app(monkeypatch, tmp_path):
    """Returns a function that imports a fresh app.py with the given env vars."""
    for var in _ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv('DB_DIR', str(tmp_path))
    monkeypatch.setenv('APP_USERNAME', _USER)
    monkeypatch.setenv('APP_PASSWORD', _PASSWORD)

    def _load(**env):
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        # db.connection fixes its path at import, so re-import it too
        for mod in ('app', 'db.connection'):
            sys.modules.pop(mod, None)
        import db.connection
        monkeypatch.setattr(db.connection, 'DB_PATH', str(tmp_path / 'vendorvault.db'))
        module = importlib.import_module('app')
        module.app.config['TESTING'] = True
        return module

    yield _load
    sys.modules.pop('app', None)


def _logged_in_client(module):
    client = module.app.test_client()
    r = client.post('/login', data={'username': _USER, 'password': _PASSWORD})
    assert r.status_code == 302
    return client


# --- 1. Login page must not leak the password --------------------------------

def test_login_page_hides_credentials_by_default(load_app):
    module = load_app(APP_SECRET_KEY='k')
    body = module.app.test_client().get('/login').get_data(as_text=True)
    assert _PASSWORD not in body
    assert 'Demo login' not in body
    assert 'value=""' in body  # fields are empty, not pre-filled


def test_failed_login_does_not_leak_password(load_app):
    module = load_app(APP_SECRET_KEY='k')
    r = module.app.test_client().post('/login', data={'username': _USER, 'password': 'wrong'})
    assert r.status_code == 401
    assert _PASSWORD not in r.get_data(as_text=True)


def test_demo_mode_shows_and_prefills_demo_credentials(load_app):
    module = load_app(APP_SECRET_KEY='k', DEMO_MODE='true')
    body = module.app.test_client().get('/login').get_data(as_text=True)
    assert 'Demo login' in body
    assert f'value="{_PASSWORD}"' in body


def test_demo_credentials_are_html_escaped(load_app):
    module = load_app(APP_SECRET_KEY='k', DEMO_MODE='1', APP_PASSWORD='"><script>x</script>')
    body = module.app.test_client().get('/login').get_data(as_text=True)
    assert '<script>x</script>' not in body


def test_login_still_works(load_app):
    module = load_app(APP_SECRET_KEY='k')
    client = _logged_in_client(module)
    assert client.get('/api/settings').status_code == 200


# --- 2. Project root must not be served as static files ----------------------

@pytest.mark.parametrize('path', [
    '/./app.py', '/./.env.example', '/./vendorvault.db', '/./data/vendorvault.db',
    '/./README.md', '/app.py', '/vendorvault.db',
])
def test_project_files_are_not_served(load_app, path):
    module = load_app(APP_SECRET_KEY='k')
    client = _logged_in_client(module)
    assert client.get(path).status_code in (302, 404)


def test_frontend_and_icons_still_load(load_app):
    module = load_app(APP_SECRET_KEY='k')
    client = _logged_in_client(module)
    r = client.get('/')
    assert r.status_code == 200 and b'VendorVault' in r.data
    assert client.get('/static/icons/icon-192.png').status_code == 200


def test_static_files_do_not_need_login(load_app):
    module = load_app(APP_SECRET_KEY='k')
    assert module.app.test_client().get('/static/icons/icon-192.png').status_code == 200


# --- 3. Session secret -------------------------------------------------------

@pytest.mark.parametrize('marker', [
    {'RAILWAY_ENVIRONMENT_NAME': 'production'},
    {'RAILWAY_PROJECT_ID': 'abc'},
    {'APP_ENV': 'production'},
])
def test_missing_secret_fails_fast_in_production(load_app, marker):
    with pytest.raises(RuntimeError, match='APP_SECRET_KEY'):
        load_app(**marker)


def test_secret_from_env_is_used_in_production(load_app):
    module = load_app(APP_SECRET_KEY='a-real-secret', RAILWAY_ENVIRONMENT_NAME='production')
    assert module.app.secret_key == 'a-real-secret'


def test_local_dev_without_secret_gets_random_key(load_app):
    first = load_app().app.secret_key
    second = load_app().app.secret_key
    assert first != 'dev-secret-change-me-in-production'
    assert len(first) >= 32 and first != second


# --- Demo reset only exists in DEMO_MODE --------------------------------------

def test_demo_reset_disabled_outside_demo_mode(load_app):
    module = load_app(APP_SECRET_KEY='k')
    client = _logged_in_client(module)
    assert client.post('/api/demo/reset').status_code == 404
