"""
Aegis Protocol — Security Tests: SSRF Defense & XSS Sanitization
================================================================
Validates:
- Strict SSRF defense blocking loopback, private ranges, and cloud metadata
- Disallowed protocols (file, ftp, gopher)
- HTML escaping against XSS payloads
"""

import pytest
from backend.services.url_validator import is_safe_url, validate_url_safe


@pytest.mark.security
@pytest.mark.parametrize("dangerous_url", [
    "http://127.0.0.1:8000/api/claims",
    "http://localhost:3000/",
    "http://169.254.169.254/latest/meta-data/",
    "http://10.0.0.1/admin",
    "http://192.168.1.1/router",
    "http://172.16.0.1/secret",
    "file:///etc/passwd",
    "gopher://evil.com/",
    "ftp://internal.server/data",
    "http://0.0.0.0/"
])
def test_ssrf_prevention(dangerous_url):
    is_safe, reason = is_safe_url(dangerous_url)
    assert is_safe is False, f"URL should be blocked as unsafe: {dangerous_url} (reason: {reason})"


@pytest.mark.security
def test_public_safe_urls_allowed(monkeypatch):
    import socket
    
    # Ensure offline test independence by mocking DNS resolution to a known safe public IP
    def mock_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
    
    monkeypatch.setattr(socket, "getaddrinfo", mock_getaddrinfo)

    safe_urls = [
        "https://www.reuters.com/news/archive",
        "https://en.wikipedia.org/wiki/Misinformation",
        "https://apnews.com/article/fact-check"
    ]
    for u in safe_urls:
        is_safe, reason = is_safe_url(u)
        assert is_safe is True, f"Public URL should be allowed: {u} (reason: {reason})"


@pytest.mark.security
def test_html_xss_escaping_logic():
    """Exercise the real frontend window.escapeHtml implementation from frontend/aegis-nav.js."""
    import json
    import pathlib
    import re
    import shutil
    import subprocess

    nav_js = (pathlib.Path(__file__).resolve().parents[2] / "frontend" / "aegis-nav.js").read_text(encoding="utf-8")
    match = re.search(r"window\.escapeHtml\s*=\s*function\([^)]*\)\s*\{[\s\S]*?\n  \};", nav_js)
    assert match is not None, "window.escapeHtml definition missing from frontend/aegis-nav.js"

    payload = '<script>alert("XSS")</script>'
    attr_payload = '"><img src=x onerror=alert(1)>\''

    node_bin = shutil.which("node")
    assert node_bin is not None, "Node runtime required to execute real frontend escapeHtml contract"
    runner = (
        "const window = {};\n"
        + match.group(0)
        + "\nconsole.log(JSON.stringify({"
        + f"a: window.escapeHtml({json.dumps(payload)}),"
        + f"b: window.escapeHtml({json.dumps(attr_payload)}),"
        + "c: window.escapeHtml(null)"
        + "}));"
    )
    proc = subprocess.run([node_bin, "-e", runner], capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert "<script>" not in out["a"]
    assert "&lt;script&gt;" in out["a"]
    assert "&quot;XSS&quot;" in out["a"]
    assert "<img" not in out["b"]
    assert "&gt;" in out["b"]
    assert "&#039;" in out["b"] or "&#39;" in out["b"]
    assert out["c"] == ""


@pytest.mark.security
def test_static_file_path_traversal_prevention():
    from starlette.testclient import TestClient
    from backend.main import app

    client = TestClient(app)
    traversal_paths = [
        "/../backend/main.py",
        "/../../etc/passwd",
        "/..%2f..%2fetc%2fpasswd",
        "/..\\..\\windows\\system32",
    ]
    for p in traversal_paths:
        res = client.get(p)
        assert res.status_code in (400, 404), f"Path traversal should be rejected: {p}"
