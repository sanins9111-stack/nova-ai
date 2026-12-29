from __future__ import annotations

import threading
import time
import unittest

from core.permission_broker import PermissionBroker


class PermissionBrokerTests(unittest.TestCase):
    def _wait_for_request(self, broker: PermissionBroker):
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            pending = broker.list_pending()
            if pending:
                return pending[0]
            time.sleep(0.005)
        self.fail("Permission request was not published to the UI broker")

    def test_sensitive_operation_waits_for_explicit_approval(self):
        broker = PermissionBroker(timeout_seconds=1)
        result: dict[str, bool] = {}
        worker = threading.Thread(
            target=lambda: result.setdefault("approved", broker.confirm("files.write", "filesystem.write", "Write a file"))
        )
        worker.start()
        request = self._wait_for_request(broker)
        self.assertEqual(request["tool_id"], "files.write")
        self.assertEqual(request["permission"], "filesystem.write")
        self.assertTrue(broker.decide(request["id"], True))
        worker.join(timeout=1)
        self.assertFalse(worker.is_alive())
        self.assertTrue(result["approved"])
        self.assertEqual(broker.list_pending(), [])

    def test_denial_is_returned_to_permission_manager(self):
        broker = PermissionBroker(timeout_seconds=1)
        result: dict[str, bool] = {}
        worker = threading.Thread(
            target=lambda: result.setdefault("approved", broker.confirm("process.run", "process.execute", "Run a process"))
        )
        worker.start()
        request = self._wait_for_request(broker)
        self.assertTrue(broker.decide(request["id"], False))
        worker.join(timeout=1)
        self.assertFalse(worker.is_alive())
        self.assertFalse(result["approved"])

    def test_request_times_out_fail_closed_and_cannot_be_approved_later(self):
        broker = PermissionBroker(timeout_seconds=0.01)
        self.assertFalse(broker.confirm("tool", "filesystem.write", "test"))
        self.assertEqual(broker.list_pending(), [])
        self.assertFalse(broker.decide("expired-request", True))

    def test_duplicate_or_unknown_decision_is_rejected(self):
        broker = PermissionBroker(timeout_seconds=1)
        result: dict[str, bool] = {}
        worker = threading.Thread(
            target=lambda: result.setdefault("approved", broker.confirm("tool", "filesystem.read", "read"))
        )
        worker.start()
        request = self._wait_for_request(broker)
        self.assertTrue(broker.decide(request["id"], False))
        self.assertFalse(broker.decide(request["id"], True))
        worker.join(timeout=1)
        self.assertFalse(worker.is_alive())
        self.assertFalse(result["approved"])


if __name__ == "__main__":
    unittest.main()
