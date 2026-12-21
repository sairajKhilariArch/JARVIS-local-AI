"""Shutdown concurrency tests with a real blocking HTTPS server.

The server below accepts the TCP connection, reads the request, then blocks
inside the handler until the test releases it. This is a real blocked request
in the real HTTP library (``requests`` through ``SaarthiClient``), not a fake
client object.

Measured behaviour of the HTTP library
--------------------------------------
``requests.Session.close()`` returns the session's adapters to an empty state
and clears the connection pool. It does **not** close a connection that a
worker thread is currently blocked on: that socket is checked out of the pool
and is still owned by the blocked ``recv`` inside ``http.client``. So
``stop()`` cannot interrupt an in-flight request, and it reports ``False``
until the read timeout, the server response, or a TCP reset ends the call.

Concurrency protection used by the worker
-----------------------------------------
* ``stop()`` sets ``_stop`` and wakes the worker before it closes the client,
  so the worker never starts a new request after shutdown begins.
* ``close()`` is called by the caller's thread only. The worker never calls
  ``close()`` itself while it is inside a request.
* ``stop()`` uses ``join(timeout)``, so it cannot block forever and it can be
  called again safely. A second call closes the already closed client, joins
  the same thread, and returns the same answer.
* The worker thread owns the client for the whole request. The shared mutable
  state between the two threads is the stop flag and the client's reference
  to the session.
"""

import json
import queue
import shutil
import ssl
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app.saarthi.client import SaarthiClient
from app.saarthi.config import SaarthiConfig
from app.saarthi.store import RunMonitorStore
from app.saarthi.worker import SaarthiConnectionWorker
from tests.test_saarthi import (
    CAPABILITIES_PATH,
    HEALTH_PATH,
    TEST_TOKEN,
    capabilities_payload,
    health_payload,
)


class BlockingServerTests(unittest.TestCase):
    """Real HTTPS server whose health handler blocks until released."""

    def setUp(self):
        if shutil.which("openssl") is None:
            self.skipTest("openssl is not available to generate a test certificate")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cert = self.root / "server-cert.pem"
        self.key = self.root / "server-key.pem"
        self._generate_cert(self.cert, self.key)

    def _generate_cert(self, cert, key):
        completed = subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "ec",
                "-pkeyopt",
                "ec_paramgen_curve:prime256v1",
                "-nodes",
                "-keyout",
                str(key),
                "-out",
                str(cert),
                "-days",
                "2",
                "-subj",
                "/CN=127.0.0.1",
                "-addext",
                "subjectAltName=IP:127.0.0.1",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if completed.returncode != 0:
            self.fail(f"openssl failed: {completed.stderr}")

    def start_blocking_server(self):
        gate = threading.Event()
        entered = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.headers.get("Authorization") != f"Bearer {TEST_TOKEN}":
                    body = b'{"error":{"code":"unauthorized","message":"no"}}'
                    self.send_response(401)
                elif self.path == HEALTH_PATH:
                    entered.set()
                    gate.wait(timeout=20.0)
                    body = json.dumps(health_payload()).encode("utf-8")
                    self.send_response(200)
                elif self.path == CAPABILITIES_PATH:
                    body = json.dumps(
                        capabilities_payload(agent_runs=True)
                    ).encode("utf-8")
                    self.send_response(200)
                else:
                    body = b""
                    self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certfile=str(self.cert), keyfile=str(self.key))
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1], gate, entered

    def make_config(self, port):
        return SaarthiConfig(
            enabled=True,
            base_url=f"https://127.0.0.1:{port}",
            host_token=TEST_TOKEN,
            ca_cert_path=self.cert,
            connection_timeout=2.0,
            read_timeout=30.0,
            poll_interval=1.0,
        )

    def test_stop_during_real_blocked_request_does_not_deadlock(self):
        port, gate, entered = self.start_blocking_server()
        config = self.make_config(port)
        worker = SaarthiConnectionWorker(
            config,
            events=queue.Queue(),
            client=SaarthiClient(config),
            run_store=RunMonitorStore(path=self.root / "runs.json"),
        )
        self.addCleanup(lambda: worker.stop(timeout=5.0))
        self.assertTrue(worker.start())
        self.assertTrue(entered.wait(timeout=10.0), "the request never blocked")

        # The request is blocked in recv. Stop must return, not hang.
        self.assertFalse(
            worker.stop(timeout=0.3),
            "stop() reported a clean shutdown while a request was blocked",
        )
        # Repeated calls stay safe and keep reporting the truth.
        self.assertFalse(worker.stop(timeout=0.2))

        # Release the server. The blocked read now completes.
        gate.set()
        thread = worker._thread
        self.assertTrue(worker.stop(timeout=5.0))
        self.assertFalse(thread.is_alive())
        self.assertFalse(worker.running)
        # No events arrive after shutdown, and the queues stay empty.
        self.assertEqual(worker.critical_events.qsize(), 0)
        self.assertEqual(worker.events.qsize(), 0)
        self.assertTrue(worker.stop(timeout=5.0))

    def test_new_worker_starts_after_blocked_stop(self):
        port, gate, entered = self.start_blocking_server()
        config = self.make_config(port)
        first = SaarthiConnectionWorker(
            config,
            events=queue.Queue(),
            client=SaarthiClient(config),
            run_store=RunMonitorStore(path=self.root / "runs1.json"),
        )
        self.assertTrue(first.start())
        self.assertTrue(entered.wait(timeout=10.0))
        self.assertFalse(first.stop(timeout=0.2))
        gate.set()
        self.assertTrue(first.stop(timeout=5.0))

        second = SaarthiConnectionWorker(
            config,
            events=queue.Queue(),
            client=SaarthiClient(config),
            run_store=RunMonitorStore(path=self.root / "runs2.json"),
        )
        self.addCleanup(lambda: second.stop(timeout=5.0))
        self.assertTrue(second.start())
        self.assertTrue(second.running)
        self.assertTrue(second.stop(timeout=5.0))
        self.assertFalse(second.running)


if __name__ == "__main__":
    unittest.main()
