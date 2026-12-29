"""
Circle sign-in: the Cognito SRP arithmetic, and which backend the provider uses.

Every credential, token and salt here is made up. Nothing touches the network.

Run with: pytest tests/test_circle_signin.py -v
"""

import base64
import hashlib
import hmac
import io
import threading
import time
import urllib.error

import pytest

from providers.registry import instantiate_provider
from providers.smarthome import CircleProvider
from providers.smarthome import cognito
from providers.smarthome.cognito import CognitoError, CognitoSrp

USER = "parent@example.com"
PASSWORD = "correct horse"
USER_ID = "sub-1234"


# =============================================================================
# SRP arithmetic against known vectors
# =============================================================================

def _secret(seed: str) -> int:
    return int(hashlib.sha512(seed.encode()).hexdigest(), 16)


def test_group_is_the_rfc_3526_3072_bit_prime():
    """2^3072 - 2^3008 - 1 + 2^64 * (floor(2^2942 * pi) + 1690314), by its digest."""
    digest = hashlib.sha256(format(cognito._N, "x").encode()).hexdigest()
    assert digest == "30a45e27c3a0a6f934cd558e88e937625082b19bd435f74f04d7500e5032d88e"
    assert cognito._N.bit_length() == 3072


def test_multiplier_k_matches_the_published_cognito_value():
    assert format(cognito._k_value(), "x") == "538282c4354742d7cbbde2359fcf67f9f5b3a6b08791e5011b43b8a5b66d9ee6"


# Computed by a separate implementation: Node's BigInt for the arithmetic, its
# built-in modp15 group for N and crypto.hkdfSync for the key. It also worked
# out the shared secret from the pool's side and checked that both sides agree.
# Between them the three cover A, B, u and the salt with and without the
# leading 00 byte that Cognito's hex padding adds.
@pytest.mark.parametrize("n, salt, a_sha, b_sha, signature", [
    (1, "7b1c9e02d4f5a6381122334455667788",
     "ad9629d0e322b49dafd653b117ef919d08e1e6c1f7f56c7362383c9afc55bf5c",
     "f8a29966304df0fefc2470df76159a109052f8f822792dd4067ab85ac5552b01",
     "V3a6aSY78Xmc28/Mzy6YB6/GRdxb8IOA48F/Ezw0xGw="),
    (2, "deadbeefcafe0123456789abcdef0011",
     "a59eeb93bbb72a3a17c9b1346c13c33994bbc8dd35a088cac7c9f70f19aa60e1",
     "e4e6081b89a79c9eddba101260073c7047f20c3ac53c72490b17b58d93a8cc5e",
     "dedZbWtofCtwGeZxUuS4wwOYvYIcU3BfVQYItTbOq7I="),
    (3, "abc12",
     "6f54fc853cc703e31116abb5997c98782246495105852ffc338b6a8f2674261f",
     "beb9c7b5ef5524ff4537d6125b8d74bcda96dbe5d09fad1e0c3d8d84d56e1323",
     "Mk3M8LAgDB9CqXfkAXylp67Od1+qFiRX5aY6NfBNUpo="),
])
def test_password_signature_matches_known_vectors(n, salt, a_sha, b_sha, signature):
    pool = FakePool(pool_name="ExamplePool", salt=salt, b=_secret(f"b{n}"))
    srp = CognitoSrp("us-west-2_ExamplePool", "client", rand=lambda: _secret(f"a{n}"))
    a, A = srp._ephemeral()
    assert cognito._hex_hash(cognito._pad_hex(A)) == a_sha
    assert cognito._hex_hash(cognito._pad_hex(pool.B)) == b_sha

    assert srp.password_signature(
        password=PASSWORD, user_id=USER_ID, a=a, A=A, B=pool.B, salt_hex=salt,
        secret_block_b64=base64.b64encode(b"opaque-secret-block").decode(),
        timestamp="Sat Dec 5 09:08:07 UTC 2026",
    ) == signature


def test_zero_public_value_from_the_server_is_refused():
    srp = CognitoSrp("us-west-2_ExamplePool", "client")
    a, A = srp._ephemeral()
    with pytest.raises(CognitoError):
        srp.password_signature(PASSWORD, USER_ID, a, A, cognito._N, "ab", "", "now")


# =============================================================================
# A pool and an HTTP side that answer the way Circle's do
# =============================================================================

class FakePool:
    """The server's half of USER_SRP_AUTH: it checks the password claim for real."""

    def __init__(self, username=USER, password=PASSWORD, pool_name="", salt="deadbeefcafe", b=0):
        self.pool_name = pool_name or CircleProvider.COGNITO_POOL_ID.split("_", 1)[1]
        self.username = username
        self.salt = salt
        self.calls = []
        self.refresh_error = None
        identity = f"{self.pool_name}{USER_ID}:{password}".encode()
        x = int(cognito._hex_hash(cognito._pad_hex(salt) + cognito._sha256_hex(identity)), 16)
        self.v = pow(cognito._G, x, cognito._N)
        self.b = b or _secret("pool")
        self.B = (cognito._k_value() * self.v + pow(cognito._G, self.b, cognito._N)) % cognito._N

    @property
    def password_claims(self):
        return sum(1 for target, _ in self.calls if target == "RespondToAuthChallenge")

    def __call__(self, target, payload):
        self.calls.append((target, payload))
        if target == "RespondToAuthChallenge":
            return self._verify(payload["ChallengeResponses"])
        if payload["AuthFlow"] == "REFRESH_TOKEN_AUTH":
            if self.refresh_error:
                raise self.refresh_error
            return {"AuthenticationResult": {"IdToken": "id-refreshed", "AccessToken": "access-2"}}
        if payload["AuthParameters"]["USERNAME"] != self.username:
            raise CognitoError("UserNotFoundException", "User does not exist.")
        self.A = int(payload["AuthParameters"]["SRP_A"], 16)
        return {
            "ChallengeName": "PASSWORD_VERIFIER",
            "ChallengeParameters": {
                "SRP_B": format(self.B, "x"),
                "SALT": self.salt,
                "SECRET_BLOCK": base64.b64encode(b"opaque-secret-block").decode(),
                "USER_ID_FOR_SRP": USER_ID,
            },
        }

    def _verify(self, answers):
        u = int(cognito._hex_hash(cognito._pad_hex(self.A) + cognito._pad_hex(self.B)), 16)
        key = cognito._hkdf_key(pow(self.A * pow(self.v, u, cognito._N), self.b, cognito._N), u)
        message = (self.pool_name + USER_ID).encode() + b"opaque-secret-block" + answers["TIMESTAMP"].encode()
        expected = base64.b64encode(hmac.new(key, message, hashlib.sha256).digest()).decode()
        if answers["PASSWORD_CLAIM_SIGNATURE"] != expected:
            raise CognitoError("NotAuthorizedException", "Incorrect username or password.")
        return {"AuthenticationResult": {"IdToken": "id-1", "AccessToken": "access-1", "RefreshToken": "refresh-1"}}


def _http_error(url, code):
    return urllib.error.HTTPError(url, code, "no", {}, io.BytesIO(b"{}"))


class FakeHTTP:
    """Stands in for CircleProvider._http_json: Aura, the grant and the VC reads."""

    def __init__(self, aura_ok=True):
        self.calls = []
        self.aura_ok = aura_ok
        self.grants = 0
        self.grant_error = 0
        self.stale_tokens = set()

    def to(self, ending):
        return [c for c in self.calls if c["url"].endswith(ending)]

    def __call__(self, url, method="GET", headers=None, body=None):
        self.calls.append({"url": url, "method": method, "headers": headers or {}, "body": body})
        if url.endswith("/auth/session/signin"):
            if not self.aura_ok:
                raise _http_error(url, 401)
            return {"access_token": "aura-access", "refresh_token": "aura-refresh"}
        if url.endswith("/grant/admin"):
            if self.grant_error:
                raise _http_error(url, self.grant_error)
            self.grants += 1
            return {"ok": True, "token": f"admin-{self.grants}", "circleid": "circle-42"}
        if headers["Authorization"].split()[-1] in self.stale_tokens:
            raise _http_error(url, 401)
        if url.endswith("/api/QUERY/users"):
            return {"users": [{"pid": "0", "name": "Home"}, {"pid": "7", "name": "Kid"}]}
        if "/api/LOGS/usage/categories?" in url:
            return {"report": [{"data": {"3": 45}}]}
        raise AssertionError(f"unexpected {method} {url}")


def make_provider(pool, http=None, **kwargs):
    kwargs.setdefault("aura_public_key", "made-up-key")
    provider = CircleProvider(username=USER, password=PASSWORD, **kwargs)
    provider._cognito._post = pool
    provider._http_json = http or FakeHTTP()
    return provider


# =============================================================================
# Which backend
# =============================================================================

def test_auto_signs_in_on_cognito_and_reads_profiles_and_usage():
    pool = FakePool()
    provider = make_provider(pool)
    assert [p["pid"] for p in provider.list_profiles()] == ["0", "7"]
    assert provider.get_usage_categories("7") == {"report": [{"data": {"3": 45}}]}

    http = provider._http_json
    assert [c["body"] for c in http.to("/grant/admin")] == [{"deviceid": "dashboard", "jwt": "id-1"}]
    assert not http.to("/signin")
    assert pool.password_claims == 1


def test_cognito_account_needs_no_aura_key():
    assert len(make_provider(FakePool(), aura_public_key="").list_profiles()) == 2


def test_auto_moves_on_to_aura_when_the_pool_does_not_know_the_user():
    pool = FakePool(username="someone-else@example.com")
    provider = make_provider(pool)
    assert len(provider.list_profiles()) == 2
    assert provider._http_json.to("/grant/admin")[0]["body"]["jwt"] == "aura-access"
    assert pool.password_claims == 0

    # Settled: the next grant does not ask Cognito again
    provider._admin_token = ""
    provider.list_profiles()
    assert len(pool.calls) == 1


def test_auto_never_sends_a_rejected_password_on_to_aura():
    provider = make_provider(FakePool(password="something else"))
    assert provider.list_profiles() == []
    assert provider._http_json.calls == []


def test_aura_setting_never_touches_cognito():
    pool = FakePool()
    provider = make_provider(pool, auth_method="aura")
    assert len(provider.list_profiles()) == 2
    assert pool.calls == []


def test_cognito_setting_never_falls_back_to_aura():
    provider = make_provider(FakePool(username="someone-else@example.com"), auth_method="cognito")
    assert provider.list_profiles() == []
    assert provider._http_json.calls == []


def test_unknown_setting_is_refused():
    with pytest.raises(ValueError):
        CircleProvider(username=USER, password=PASSWORD, auth_method="magic")


def test_setting_comes_from_the_dashboard_config():
    secrets = {"circle.username": USER, "circle.password": PASSWORD}
    assert instantiate_provider("smarthome", "circle", secrets, {})._auth_backend is None
    provider = instantiate_provider("smarthome", "circle", secrets, {"circle.auth_method": "Aura"})
    assert provider._auth_backend == "aura"


# =============================================================================
# Not signing in more often than needed
# =============================================================================

@pytest.mark.parametrize("method, pool, http", [
    ("auto", FakePool(password="something else"), FakeHTTP()),
    ("aura", FakePool(), FakeHTTP(aura_ok=False)),
])
def test_rejected_sign_in_is_not_repeated_until_the_wait_is_over(method, pool, http, capsys):
    provider = make_provider(pool, http, auth_method=method)
    attempts = lambda: pool.password_claims + len(http.to("/signin"))
    for _ in range(5):
        assert provider.list_profiles() == []
    assert attempts() == 1

    provider._auth_retry_at = time.time() - 1
    provider.list_profiles()
    assert attempts() == 2

    said = capsys.readouterr().out
    assert "rejected" in said
    assert USER not in said and PASSWORD not in said


def test_rejected_grant_also_waits():
    http = FakeHTTP()
    http.grant_error = 403
    provider = make_provider(FakePool(), http)
    provider.list_profiles()
    provider.list_profiles()
    assert len(http.to("/grant/admin")) == 1


def test_an_unreachable_service_does_not_start_the_wait():
    pool = FakePool()
    provider = make_provider(pool)

    def offline(target, payload):
        raise urllib.error.URLError("no route")

    provider._cognito._post = offline
    assert provider.list_profiles() == []
    provider._cognito._post = pool
    assert len(provider.list_profiles()) == 2


def test_stale_admin_token_is_granted_again_without_a_new_sign_in():
    pool, http = FakePool(), FakeHTTP()
    provider = make_provider(pool, http)
    provider.list_profiles()
    http.stale_tokens.add("admin-1")
    assert len(provider.list_profiles()) == 2
    assert http.grants == 2
    assert pool.password_claims == 1


def _jwt(exp):
    payload = base64.urlsafe_b64encode(f'{{"exp": {exp}}}'.encode()).decode().rstrip("=")
    return f"h.{payload}.s"


def test_expired_identity_is_refreshed_not_signed_in_again():
    pool = FakePool()
    provider = make_provider(pool)
    provider.list_profiles()
    provider._cognito_id_token = _jwt(int(time.time()) - 10)
    provider._admin_token = ""
    assert len(provider.list_profiles()) == 2
    assert provider._http_json.to("/grant/admin")[-1]["body"]["jwt"] == "id-refreshed"
    assert provider._cognito_refresh_token == "refresh-1"
    assert pool.password_claims == 1


def test_refused_refresh_falls_back_to_the_password():
    pool = FakePool()
    provider = make_provider(pool)
    provider.list_profiles()
    pool.refresh_error = CognitoError("NotAuthorizedException", "Refresh Token has expired")
    provider._cognito_id_token = _jwt(int(time.time()) - 10)
    provider._admin_token = ""
    assert len(provider.list_profiles()) == 2
    assert pool.password_claims == 2


def test_requests_arriving_together_sign_in_once():
    pool = FakePool()
    provider = make_provider(pool)
    threads = [threading.Thread(target=provider.list_profiles) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert pool.password_claims == 1
