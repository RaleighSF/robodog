"""HTTPS serving for the dashboard.

Werkzeug wraps the *listening* socket in TLS, so every new connection's
handshake runs inside the single accept loop with no timeout. One client that
opens a connection and then goes quiet (a tablet dropping off Wi-Fi, a port
scan on a show network) freezes the dashboard for everyone until the container
is restarted. That took the booth dashboard down twice on 2026-12-02.

Here the handshake is deferred to the per-request worker thread and given a
deadline, so a stalled client costs one idle thread for a few seconds.
"""
import logging
import ssl

from werkzeug.serving import ThreadedWSGIServer, load_ssl_context

logger = logging.getLogger(__name__)

HANDSHAKE_TIMEOUT_S = 10


class _DeferredHandshakeServer(ThreadedWSGIServer):
    def __init__(self, host, port, app, cert, key):
        super().__init__(host, port, app)
        ctx = load_ssl_context(cert, key)
        # Accepted sockets inherit do_handshake_on_connect=False, so accept()
        # returns immediately and the accept loop can never block on a client.
        self.socket = ctx.wrap_socket(self.socket, server_side=True,
                                      do_handshake_on_connect=False)
        self.ssl_context = ctx  # Werkzeug reads this to report wsgi.url_scheme=https

    def finish_request(self, request, client_address):
        # Runs in the worker thread. On failure, returning is enough: the
        # threading mix-in closes the socket in shutdown_request().
        try:
            request.settimeout(HANDSHAKE_TIMEOUT_S)
            request.do_handshake()
            request.settimeout(None)
        except (OSError, ssl.SSLError) as e:
            logger.info("[TLS] dropped %s: handshake failed (%s)", client_address[0], e)
            return
        super().finish_request(request, client_address)


def make_tls_server(host, port, app, cert, key):
    return _DeferredHandshakeServer(host, port, app, cert, key)


def serve(host, port, app, cert, key):
    srv = make_tls_server(host, port, app, cert, key)
    srv.log_startup()
    srv.serve_forever()
