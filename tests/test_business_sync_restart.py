"""Current-data restart contract; synthetic data and no operating server access."""
import base64
import json
from pathlib import Path
import sqlite3
import sys
from contextlib import nullcontext, contextmanager
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_business_reset import business, service
from database import repo, crypto
import database.business_reset as reset
from lan_sync.store import AuthError, ValidationError


def prepare(business):
    conn, store, bridge, phone, path = business
    service()(conn, confirmation='초기화', confirmed=True, request_id='a'*32,
              backup_directory=path/'backups')
    current = repo.create_customer(conn, {'name': 'CURRENT-SYNTHETIC', 'memo': 'keep current'})
    repo.create_policy(conn, current['id'], {'insurer': 'Synthetic current'})
    return current


def restart(business, **extra):
    conn, _, _, _, path = business
    return reset.restart_business_sync(conn, confirmation='다시 연결', confirmed=True,
        request_id='b'*32, expected_reset_id='a'*32, backup_directory=path/'backups', **extra)


def digest_all(conn):
    return {t[0]: sorted(repr(tuple(r)) for r in conn.execute(f'SELECT * FROM "{t[0]}"'))
            for t in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def test_current_data_preserved_old_authority_retired_fresh_pair_and_retry(business):
    conn, store, bridge, phone, path = business
    old_context = store.authenticate(phone.token)
    current = prepare(business)
    retained = reset._retained_digest(conn)
    result = restart(business)
    assert result['sync_paused'] is False and result['requires_new_pairing'] is True
    assert result['kept_counts']['customers'] == 1 and result['kept_counts']['policies'] == 1
    assert reset._retained_digest(conn) == retained
    assert not reset.sync_is_held(conn)
    with pytest.raises(AuthError): store.authenticate(phone.token)
    with pytest.raises(AuthError): store.pull(old_context, 0)
    with pytest.raises(ValidationError): store.create_recovery_code(phone.device_id, 'c'*32)
    saved = (path/'backups'/result['safety_copy']).read_text()
    assert saved.startswith('enc:v1:') and 'CURRENT-SYNTHETIC' not in saved
    raw = base64.b64decode(crypto.get_cipher().decrypt(saved))
    memory = sqlite3.connect(':memory:')
    memory.deserialize(raw[:18] + b'\x01\x01' + raw[20:])
    assert memory.execute('SELECT COUNT(*) FROM customers').fetchone()[0] == 1
    assert memory.execute('SELECT value FROM app_settings WHERE key=?', (reset.HOLD_KEY,)).fetchone()[0] == 'a'*32
    memory.close()
    fresh_code = store.create_pairing_code('fixture')
    fresh = store.pair_device(fresh_code.code, 'fresh-phone', '192.0.2.2')
    bridge.refresh()
    changes = store.pull(store.authenticate(fresh.token), 0).items
    customers = [c for c in changes if c['entity_type'] == 'customer']
    assert len(customers) == 1 and customers[0]['entity_id'] == current['id'] and not customers[0]['deleted']
    before_retry = digest_all(conn)
    assert restart(business)['replayed'] is True
    assert digest_all(conn) == before_retry
    assert store.authenticate(fresh.token).device_id == fresh.device_id


@pytest.mark.parametrize('phase', ['backup_verified', *reset.RETIRED_SYNC_TABLES, 'before_commit'])
def test_every_interruption_rolls_back_data_authority_and_hold(business, phase):
    prepare(business)
    conn = business[0]
    before = digest_all(conn)
    def fail(current):
        if current == phase: raise RuntimeError('synthetic interruption')
    with pytest.raises(RuntimeError, match='synthetic interruption'):
        restart(business, fault_hook=fail)
    assert digest_all(conn) == before


def test_corrupt_safety_copy_is_rejected_before_mutation(business, monkeypatch):
    prepare(business)
    before = digest_all(business[0])
    original = reset._encrypted_safety_copy
    def corrupt(conn, directory, request_id, **kwargs):
        name = original(conn, directory, request_id, **kwargs)
        (directory/name).write_text('invalid-ciphertext')
        return name
    monkeypatch.setattr(reset, '_encrypted_safety_copy', corrupt)
    with pytest.raises(Exception): restart(business)
    assert digest_all(business[0]) == before


def test_old_restart_cannot_unlock_a_later_reset(business):
    prepare(business)
    restart(business)
    conn, _, _, _, path = business
    service()(conn, confirmation='초기화', confirmed=True, request_id='d'*32, backup_directory=path/'backups')
    before = digest_all(conn)
    with pytest.raises(ValueError): restart(business)
    assert digest_all(conn) == before and reset.sync_is_held(conn)


def test_hold_blocks_code_issue_and_consumption_for_pairing_and_recovery(business):
    conn, store, _, phone, _ = business
    unused = store.create_pairing_code('before-reset')
    store.revoke_device(phone.device_id)
    recovery = store.create_recovery_code(phone.device_id, 'c'*32)
    prepare(business)
    before_codes = [tuple(r) for r in conn.execute('SELECT * FROM sync_pairing_codes')]
    with pytest.raises(ValidationError, match='business_reset_sync_hold'): store.create_pairing_code('held')
    with pytest.raises(ValidationError, match='business_reset_sync_hold'): store.pair_device(unused.code, 'held', '192.0.2.3')
    with pytest.raises(ValidationError, match='business_reset_sync_hold'): store.create_recovery_code(phone.device_id, 'c'*32)
    with pytest.raises(ValidationError, match='business_reset_sync_hold'):
        store.recover_device(recovery.code, 'x'*40, phone.device_id, 'c'*32, 'c'*32, '192.0.2.4')
    assert [tuple(r) for r in conn.execute('SELECT * FROM sync_pairing_codes')] == before_codes
    assert conn.execute('SELECT used_at FROM sync_recovery_codes').fetchone()[0] is None


def test_restart_api_requires_auth_confirmation_activity_and_stopped_listener(business, monkeypatch):
    from fastapi import FastAPI
    from mobile_account_test_helpers import TestClient
    import database.reset_router as api
    from database.reset_activity import BusinessResetActivityMiddleware, REQUESTS
    prepare(business)
    app = FastAPI(); app.state.api_secret='synthetic-secret'; app.state.api_secret_header='X-Insurance-AI-Secret'
    app.include_router(api.router); app.add_middleware(BusinessResetActivityMiddleware)
    client = TestClient(app); client.headers.pop('X-Insurance-AI-Secret', None)
    body = {'confirmation':'다시 연결','confirmed':True,'request_id':'b'*32,'expected_reset_id':'a'*32}
    path = '/business/reset/restart-sync'
    assert client.post(path,json=body).status_code == 401
    headers = {'X-Insurance-AI-Secret':'synthetic-secret'}
    with REQUESTS.work(): assert client.post(path,json=body,headers=headers).status_code == 409
    @contextmanager
    def occupied():
        raise OSError('synthetic listener remains')
        yield
    monkeypatch.setattr(api,'mobile_port_guard',occupied)
    assert client.post(path,json=body,headers=headers).status_code == 409
    assert reset.sync_is_held(business[0])
    monkeypatch.setattr(api,'mobile_port_guard',nullcontext)
    for wrong in ({'confirmation':'재연결'}, {'confirmed':False}, {'expected_reset_id':'c'*32}):
        assert client.post(path,json={**body,**wrong},headers=headers).status_code == 422
    response = client.post(path,json=body,headers=headers)
    assert response.status_code == 200, response.text
    status = client.get('/business/reset/status',headers=headers).json()
    assert status['sync_paused'] is False and status['business_counts']['customers'] == 1
    assert status['last_sync_restart_safety_copy']
