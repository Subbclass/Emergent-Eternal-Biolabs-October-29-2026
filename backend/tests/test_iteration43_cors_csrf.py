"""Iteration 43: CORS widening + CSRF cookie guard regression.

Verifies:
  * Ambient session cookie still works for legitimate callers (no Origin, same-origin, first-party).
  * CSRF guard: cookie is IGNORED when a sibling shared-platform Origin is presented.
  * Bearer tokens are unaffected by Origin (cross-origin works via Bearer).
  * CORS preflight echoes allowed origins (explicit + regex) and denies unknown ones.
"""
import os
import requests
from typing import Optional

PUBLIC_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://checkout-fix-50.preview.emergentagent.com").rstrip("/")
LOCAL_URL = "http://localhost:8001"
PUBLIC_HOST = PUBLIC_URL.split("://", 1)[-1]
BUYER_COOKIE = {"session_token": "buyer_test_session_token_001"}
BUYER_BEARER = {"Authorization": "Bearer buyer_test_session_token_001"}


# ---------- cookie auth: legitimate callers ----------
class TestCookieAuthLegitimate:
    def test_me_cookie_no_origin(self) -> None:
        r = requests.get(f"{PUBLIC_URL}/api/auth/me", cookies=BUYER_COOKIE, timeout=15)
        assert r.status_code == 200, r.text
        assert r.json().get("email") == "buyer.tester@example.com"

    def test_me_cookie_same_origin(self) -> None:
        r = requests.get(f"{PUBLIC_URL}/api/auth/me", cookies=BUYER_COOKIE,
                         headers={"Origin": PUBLIC_URL}, timeout=15)
        assert r.status_code == 200, r.text
        assert r.json().get("email") == "buyer.tester@example.com"

    def test_me_cookie_first_party_ca(self) -> None:
        r = requests.get(f"{PUBLIC_URL}/api/auth/me", cookies=BUYER_COOKIE,
                         headers={"Origin": "https://eternalbiolabs.ca"}, timeout=15)
        assert r.status_code == 200, r.text

    def test_me_cookie_first_party_www(self) -> None:
        r = requests.get(f"{PUBLIC_URL}/api/auth/me", cookies=BUYER_COOKIE,
                         headers={"Origin": "https://www.eternalbiolabs.ca"}, timeout=15)
        assert r.status_code == 200, r.text

    def test_cart_put_cookie_same_origin(self) -> None:
        r = requests.put(f"{PUBLIC_URL}/api/cart", json={"items": []},
                         cookies=BUYER_COOKIE,
                         headers={"Origin": PUBLIC_URL, "Content-Type": "application/json"},
                         timeout=15)
        assert r.status_code == 200, r.text


# ---------- CSRF cookie guard ----------
class TestCsrfCookieGuard:
    def test_cookie_rejected_from_arbitrary_third_party_origin(self) -> None:
        # Default-deny: an unrelated site must not be able to ride the session cookie (SEC-001).
        r = requests.get(f"{PUBLIC_URL}/api/auth/me", cookies=BUYER_COOKIE,
                         headers={"Origin": "https://evil.example"}, timeout=15)
        assert r.status_code == 401, r.text

    def test_cookie_rejected_from_sibling_emergent_host(self) -> None:
        # Sibling on emergent.host (not our host, not first-party) — cookie must be ignored.
        r = requests.get(f"{PUBLIC_URL}/api/auth/me", cookies=BUYER_COOKIE,
                         headers={"Origin": "https://other-app.emergent.host"}, timeout=15)
        assert r.status_code == 401, r.text

    def test_bearer_unaffected_by_sibling_origin(self) -> None:
        r = requests.get(f"{PUBLIC_URL}/api/auth/me",
                         headers={**BUYER_BEARER, "Origin": "https://other-app.emergent.host"},
                         timeout=15)
        assert r.status_code == 200, r.text
        assert r.json().get("email") == "buyer.tester@example.com"

    def test_localhost_sibling_preview_rejected(self) -> None:
        # Edge proxy would rewrite *.preview.emergentagent.com — test directly against localhost.
        r = requests.get(f"{LOCAL_URL}/api/auth/me", cookies=BUYER_COOKIE,
                         headers={"Host": PUBLIC_HOST,
                                  "Origin": "https://someone-else.preview.emergentagent.com"},
                         timeout=15)
        assert r.status_code == 401, r.text

    def test_localhost_same_origin_preview_accepted(self) -> None:
        r = requests.get(f"{LOCAL_URL}/api/auth/me", cookies=BUYER_COOKIE,
                         headers={"Host": PUBLIC_HOST,
                                  "Origin": f"https://{PUBLIC_HOST}"},
                         timeout=15)
        assert r.status_code == 200, r.text


# ---------- CORS preflight ----------
def _preflight(origin: str, url: Optional[str] = None) -> requests.Response:
    return requests.options(
        (url or PUBLIC_URL) + "/api/orders",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        }, timeout=15,
    )


class TestCorsPreflight:
    def test_preflight_first_party_ca(self) -> None:
        r = _preflight("https://eternalbiolabs.ca")
        assert r.status_code == 200
        assert r.headers.get("access-control-allow-origin") == "https://eternalbiolabs.ca"
        assert r.headers.get("access-control-allow-credentials") == "true"

    def test_preflight_biolabs_preview_emergent_host(self) -> None:
        r = _preflight("https://biolabs-preview.emergent.host")
        assert r.status_code == 200
        assert r.headers.get("access-control-allow-origin") == "https://biolabs-preview.emergent.host"

    def test_preflight_new_emergent_host_via_regex(self) -> None:
        r = _preflight("https://newname.emergent.host")
        assert r.status_code == 200
        assert r.headers.get("access-control-allow-origin") == "https://newname.emergent.host"

    def test_preflight_checkout_preview_agent_via_localhost(self) -> None:
        # Cloudflare edge returns 400 for a preflight whose Origin equals the request Host
        # (a "same-origin preflight" that browsers never actually issue). Verify the app
        # itself accepts it by hitting the backend directly with a spoofed Host header.
        r = requests.options(
            f"{LOCAL_URL}/api/orders",
            headers={
                "Host": PUBLIC_HOST,
                "Origin": f"https://{PUBLIC_HOST}",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            }, timeout=15)
        assert r.status_code == 200
        assert r.headers.get("access-control-allow-origin") == f"https://{PUBLIC_HOST}"
        assert r.headers.get("access-control-allow-credentials") == "true"

    def test_preflight_evil_origin_denied(self) -> None:
        r = _preflight("https://evil.example.com")
        assert "access-control-allow-origin" not in {k.lower() for k in r.headers.keys()}
