from __future__ import annotations

import unittest
from unittest.mock import patch

from core.ollama_client import OllamaClient


class OllamaMetadataTimeoutTests(unittest.TestCase):
    def test_model_discovery_and_size_queries_do_not_use_generation_timeout(self):
        client = OllamaClient("http://127.0.0.1:11434", timeout_seconds=240)
        models = [{"name": "coder-q4", "size": 1024}]
        with patch.object(client, "_request", return_value={"models": models}) as request:
            self.assertEqual(client.list_models(), ["coder-q4"])
            request.assert_called_once_with("GET", "/api/tags", timeout_seconds=4.0)
            request.reset_mock()
            self.assertEqual(client.get_model_size("coder-q4"), 1024)
            request.assert_called_once_with("GET", "/api/tags", timeout_seconds=4.0)


if __name__ == "__main__":
    unittest.main()
