from __future__ import annotations

import unittest

from bridge.web import _PageTextParser, validate_public_url


class PublicUrlValidationTests(unittest.TestCase):
    def test_accepts_public_standard_http_ip(self):
        self.assertEqual(validate_public_url("https://1.1.1.1/dns-query"), "https://1.1.1.1/dns-query")

    def test_rejects_loopback_and_private_addresses(self):
        for url in ("http://127.0.0.1/", "http://10.1.2.3/", "http://192.168.1.20/", "http://[::1]/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_public_url(url)

    def test_rejects_localhost_credentials_and_non_http_schemes(self):
        for url in ("http://localhost/", "https://user:pass@example.com/", "file:///etc/passwd", "ftp://example.com/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_public_url(url)

    def test_rejects_non_standard_ports(self):
        with self.assertRaises(ValueError):
            validate_public_url("https://1.1.1.1:8443/")


class PageTextExtractionTests(unittest.TestCase):
    def test_extractor_keeps_title_and_article_text_but_skips_script_and_navigation(self):
        parser = _PageTextParser()
        parser.feed(
            "<html><head><title>Example report</title><script>secret()</script></head>"
            "<body><nav>Navigation menu</nav><article><h1>Research finding</h1>"
            "<p>The reported result is 42.</p><style>.hidden{}</style></article></body></html>"
        )
        self.assertEqual(" ".join(parser.title_parts), "Example report")
        extracted = " ".join(parser.parts)
        self.assertIn("Research finding", extracted)
        self.assertIn("The reported result is 42.", extracted)
        self.assertNotIn("secret()", extracted)
        self.assertNotIn("Navigation menu", extracted)


if __name__ == "__main__":
    unittest.main()
