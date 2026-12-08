"""Shared HTTP session: proxy, corporate certificates, and secrets kept out of error messages."""

import os
import re

import requests

_SECRET = re.compile(r'(?i)((?:api[_-]?key|key|token|access_token|auth)=)[^&\s\'")]+')
_SYSTEM_CERTS_DONE = False


def redact(text):
    """'...&api_key=54d6...' -> '...&api_key=***' (keys must never reach the screen or a log)."""
    return _SECRET.sub(r'\1***', str(text))


def use_system_certificates():
    """Trust the Windows / macOS certificate store, which already holds the NIQ root certificate that the
    VPN uses to inspect HTTPS. Verification stays on. Off with USE_SYSTEM_CERTS=false; no-op without truststore."""
    global _SYSTEM_CERTS_DONE
    if _SYSTEM_CERTS_DONE or os.getenv('USE_SYSTEM_CERTS', 'true').strip().lower() in ('0', 'false', 'no'):
        return _SYSTEM_CERTS_DONE
    if os.getenv('REQUESTS_CA_BUNDLE'):
        return False  # an explicit CA bundle wins
    try:
        import truststore

        truststore.inject_into_ssl()
        _SYSTEM_CERTS_DONE = True
    except Exception:
        pass
    return _SYSTEM_CERTS_DONE


class SafeSession(requests.Session):
    """A requests session whose exceptions never carry an API key in their message."""

    def request(self, method, url, *args, **kwargs):
        try:
            return super().request(method, url, *args, **kwargs)
        except requests.RequestException as e:
            raise type(e)(redact(e)) from None


def build_session():
    use_system_certificates()
    s = SafeSession()
    proxies = {}
    if os.getenv('HTTP_PROXY'):
        proxies['http'] = os.getenv('HTTP_PROXY')
    if os.getenv('HTTPS_PROXY'):
        proxies['https'] = os.getenv('HTTPS_PROXY')
    if proxies:
        s.proxies.update(proxies)
    ca = os.getenv('REQUESTS_CA_BUNDLE')
    if ca:
        s.verify = ca
    s.headers.update({'User-Agent': 'NIQ-Secondary-Validation/0.8'})
    return s
