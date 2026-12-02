"""One client that connects and never finishes its TLS handshake must not
freeze the dashboard for everyone else (re:Invent floor, 2026-12-02).

  python3 tests/test_tls_server.py"""
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, ROOT)
import tls_server  # noqa: E402

tmp = tempfile.mkdtemp()
CERT, KEY = os.path.join(tmp, 'cert.pem'), os.path.join(tmp, 'key.pem')
subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                '-subj', '/CN=localhost', '-keyout', KEY, '-out', CERT],
               check=True, capture_output=True)


def app(environ, start_response):
    start_response('200 OK', [('Content-Type', 'text/plain')])
    return [environ['wsgi.url_scheme'].encode()]


def start():
    srv = tls_server.make_tls_server('127.0.0.1', 0, app, CERT, KEY)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def get(port, timeout=5):
    ctx = ssl._create_unverified_context()
    with urllib.request.urlopen('https://127.0.0.1:%d/' % port, timeout=timeout, context=ctx) as r:
        return r.status, r.read()


def test_serves_https_and_tells_the_app_so():
    srv = start()
    try:
        assert get(srv.port) == (200, b'https')
    finally:
        srv.shutdown()


def test_stalled_handshake_does_not_block_other_clients():
    srv = start()
    stalled = socket.create_connection(('127.0.0.1', srv.port))  # says nothing
    try:
        time.sleep(0.3)
        try:
            assert get(srv.port) == (200, b'https')
        except OSError as e:
            raise AssertionError('server frozen by a stalled client: %s' % e)
    finally:
        stalled.close()
        srv.shutdown()


def test_stalled_handshake_is_dropped_after_the_timeout():
    old, tls_server.HANDSHAKE_TIMEOUT_S = tls_server.HANDSHAKE_TIMEOUT_S, 0.5
    srv = start()
    stalled = socket.create_connection(('127.0.0.1', srv.port))
    try:
        stalled.settimeout(5)
        try:
            data = stalled.recv(1)
        except ConnectionResetError:
            data = b''
        except socket.timeout:
            raise AssertionError('server kept the stalled connection open')
        assert data == b''
    finally:
        tls_server.HANDSHAKE_TIMEOUT_S = old
        stalled.close()
        srv.shutdown()


if __name__ == '__main__':
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith('test_'):
            try:
                fn()
                print('  PASS ', name)
            except AssertionError as e:
                failed += 1
                print('  FAIL ', name, '-', e)
    print('%d failed' % failed)
    sys.exit(1 if failed else 0)
