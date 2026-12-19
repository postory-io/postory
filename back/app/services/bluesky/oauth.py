from urllib.parse import urlparse
from typing import Any, Tuple
import copy
import time
import json
from authlib.jose import JsonWebKey
from authlib.common.security import generate_token
from authlib.jose import jwt
from authlib.oauth2.rfc7636 import create_s256_code_challenge
import urllib.request
import logging

from app.services.bluesky.security import is_safe_url, hardened_http

logger = logging.getLogger(__name__)

# In-process memoisation of the AS discovery document. The daily Beat sweep
# rotates only weekly-due connections, but many can be due in the same pass and
# each rotation otherwise re-fetches this document. The short TTL collapses one
# sweep's N due connections to a single fetch without pinning discovery metadata
# across sweeps. Per-process (uvicorn worker / celery child). A plain dict, not
# cachetools/Redis: get+set are atomic under the GIL and this is called from
# asyncio.to_thread worker threads, while Redis would add a shared mutable trust
# boundary around security-validated metadata.
_META_CACHE_TTL_SECONDS = 600
_META_CACHE: dict[str, tuple[float, dict]] = {}


# Checks an Authorization Server metadata response against atproto OAuth requirements
def is_valid_authserver_meta(obj: dict, url: str) -> bool:
    # NOTE: these are security-critical validations. They are written as explicit
    # `if ...: raise` (not `assert`) so they are NOT stripped under -O/PYTHONOPTIMIZE.
    fetch_url = urlparse(url)
    issuer_url = urlparse(obj["issuer"])
    if issuer_url.hostname != fetch_url.hostname:
        raise ValueError("Authorization server 'issuer' hostname does not match fetch URL")
    if issuer_url.scheme != "https":
        raise ValueError("Authorization server 'issuer' must use https")
    if issuer_url.port is not None:
        raise ValueError("Authorization server 'issuer' must not include a port")
    if issuer_url.path not in ["", "/"]:
        raise ValueError("Authorization server 'issuer' must not include a path")
    if issuer_url.params != "":
        raise ValueError("Authorization server 'issuer' must not include params")
    if issuer_url.fragment != "":
        raise ValueError("Authorization server 'issuer' must not include a fragment")

    if "code" not in obj["response_types_supported"]:
        raise ValueError("Authorization server does not support 'code' response type")
    if "authorization_code" not in obj["grant_types_supported"]:
        raise ValueError("Authorization server does not support 'authorization_code' grant")
    if "refresh_token" not in obj["grant_types_supported"]:
        raise ValueError("Authorization server does not support 'refresh_token' grant")
    if "S256" not in obj["code_challenge_methods_supported"]:
        raise ValueError("Authorization server does not support S256 PKCE")
    if "none" not in obj["token_endpoint_auth_methods_supported"]:
        raise ValueError("Authorization server does not support 'none' token endpoint auth")
    if "private_key_jwt" not in obj["token_endpoint_auth_methods_supported"]:
        raise ValueError("Authorization server does not support 'private_key_jwt' token endpoint auth")
    if "ES256" not in obj["token_endpoint_auth_signing_alg_values_supported"]:
        raise ValueError("Authorization server does not support ES256 token endpoint auth signing")
    if "atproto" not in obj["scopes_supported"]:
        raise ValueError("Authorization server does not support 'atproto' scope")
    if obj["authorization_response_iss_parameter_supported"] is not True:
        raise ValueError("Authorization server does not support iss response parameter")
    if obj["pushed_authorization_request_endpoint"] is None:
        raise ValueError("Authorization server has no pushed_authorization_request_endpoint")
    if obj["require_pushed_authorization_requests"] is not True:
        raise ValueError("Authorization server does not require pushed authorization requests")
    if "ES256" not in obj["dpop_signing_alg_values_supported"]:
        raise ValueError("Authorization server does not support ES256 DPoP signing")
    if "require_request_uri_registration" in obj and obj["require_request_uri_registration"] is not True:
        raise ValueError("Authorization server require_request_uri_registration must be true")
    if obj["client_id_metadata_document_supported"] is not True:
        raise ValueError("Authorization server does not support client_id metadata document")

    return True


# Takes a Resource Server (PDS) URL, and tries to resolve it to an Authorization Server host/origin
def resolve_pds_authserver(url: str) -> str:
    # IMPORTANT: PDS endpoint URL is untrusted input, SSRF mitigations are needed
    if not is_safe_url(url):
        raise ValueError(f"Unsafe PDS URL (SSRF blocked): {url}")
    with hardened_http.get_session() as sess:
        resp = sess.get(f"{url}/.well-known/oauth-protected-resource")
    resp.raise_for_status()
    # Additionally check that status is exactly 200 (not just 2xx)
    if resp.status_code != 200:
        raise ValueError(f"Unexpected status resolving PDS authserver: {resp.status_code}")
    authserver_url = resp.json()["authorization_servers"][0]
    return authserver_url


# Does an HTTP GET for Authorization Server (entryway) metadata, verify the contents, and return the metadata as a dict
def fetch_authserver_meta(url: str) -> dict:
    # IMPORTANT: Authorization Server URL is untrusted input, SSRF mitigations are
    # needed. This runs on EVERY call, hit or miss — the cache elides the network
    # round-trip, never a security check.
    if not is_safe_url(url):
        raise ValueError(f"Unsafe authorization server URL (SSRF blocked): {url}")

    # Keyed on the exact URL string: "https://x" and "https://x/" fetch different
    # URLs and are both legal issuers, and a path-scoped AS would otherwise have
    # two tenants collapse into one entry.
    now = time.monotonic()
    cached = _META_CACHE.get(url)
    if cached is not None and cached[0] > now:
        return copy.deepcopy(cached[1])

    with hardened_http.get_session() as sess:
        resp = sess.get(f"{url}/.well-known/oauth-authorization-server")
    resp.raise_for_status()

    authserver_meta = resp.json()
    # Raises ValueError if the metadata does not meet atproto OAuth requirements
    is_valid_authserver_meta(authserver_meta, url)

    # Successes only. Negative caching would pin an AS outage for the full TTL
    # across every connection AND the publish path.
    for key, (expires_at, _) in list(_META_CACHE.items()):
        if expires_at <= now:
            # pop, not del: this runs on several threads (asyncio.to_thread from
            # connect_flow, the FastAPI threadpool from connector_revoke) and
            # check-then-delete is not atomic — a concurrent pruner winning the
            # race must not raise KeyError into the caller's error path.
            _META_CACHE.pop(key, None)
    _META_CACHE[url] = (now + _META_CACHE_TTL_SECONDS, authserver_meta)
    # Never hand out the cached object itself — callers mutate the dicts they get.
    return copy.deepcopy(authserver_meta)


def client_assertion_jwt(
    client_id: str, authserver_url: str, client_secret_jwk: JsonWebKey
) -> str:
    client_assertion = jwt.encode(
        {"alg": "ES256", "kid": client_secret_jwk["kid"]},
        {
            "iss": client_id,
            "sub": client_id,
            "aud": authserver_url,
            "jti": generate_token(),
            "iat": int(time.time()),
            "exp": int(time.time())+(1*60), # expires in 1 minute
        },
        client_secret_jwk,
    ).decode("utf-8")
    return client_assertion


def authserver_dpop_jwt(
    method: str, url: str, nonce: str, dpop_private_jwk: JsonWebKey
) -> str:
    dpop_pub_jwk = json.loads(dpop_private_jwk.as_json(is_private=False))
    body = {
        "jti": generate_token(),
        "htm": method,
        "htu": url,
        "iat": int(time.time()),
        "exp": int(time.time()) + 30,
    }
    if nonce:
        body["nonce"] = nonce
    dpop_proof = jwt.encode(
        {"typ": "dpop+jwt", "alg": "ES256", "jwk": dpop_pub_jwk},
        body,
        dpop_private_jwk,
    ).decode("utf-8")
    return dpop_proof


# POST data to auth server with client assertion and DPoP, handling DPoP nonce rotation
# Returns latest DPoP nonce and 'requests' response object (which may be an error response)
def auth_server_post(
    authserver_url: str,
    client_id: str,
    client_secret_jwk: JsonWebKey | None,
    dpop_private_jwk: JsonWebKey,
    dpop_authserver_nonce: str,
    post_url: str,
    post_data: dict
) -> Tuple[str, Any]:
    post_data |= {"client_id": client_id}
    if client_secret_jwk is not None:
        # Self-signed JWT using the private key declared in client metadata JWKS (confidential client).
        # None = the loopback public client (token_endpoint_auth_method "none"): client_id only.
        post_data |= {
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": client_assertion_jwt(
                client_id, authserver_url, client_secret_jwk
            ),
        }

    # Create DPoP header JWT
    dpop_proof = authserver_dpop_jwt(
        "POST", post_url, dpop_authserver_nonce, dpop_private_jwk
    )

    # IMPORTANT: This method may be passed untrusted URLs as input, SSRF mitigations are needed
    if not is_safe_url(post_url):
        raise ValueError(f"Unsafe auth server POST URL (SSRF blocked): {post_url}")
    with hardened_http.get_session() as sess:
        resp = sess.post(post_url, data=post_data, headers={"DPoP": dpop_proof})

    # Handle DPoP missing/invalid nonce error by retrying with server-provided nonce
    if is_use_dpop_nonce_error_response(resp):
        dpop_authserver_nonce = resp.headers["DPoP-Nonce"]
        # Do NOT log the nonce value — it is a security-sensitive DPoP token.
        logger.debug("Retrying auth server POST with rotated DPoP nonce")
        dpop_proof = authserver_dpop_jwt(
            "POST", post_url, dpop_authserver_nonce, dpop_private_jwk
        )
        with hardened_http.get_session() as sess:
            resp = sess.post(post_url, data=post_data, headers={"DPoP": dpop_proof})

    return dpop_authserver_nonce, resp

# Prepares and sends a pushed auth request (PAR) via HTTP POST to the Authorization Server.
# Returns "state" id HTTP response on success, without checking HTTP response status
def send_par_auth_request(
    authserver_url: str,
    authserver_meta: dict,
    login_hint: str,
    client_id: str,
    redirect_uri: str,
    scope: str,
    client_secret_jwk: JsonWebKey | None,
    dpop_private_jwk: JsonWebKey,
) -> Tuple[str, str, str, Any]:
    par_url = authserver_meta["pushed_authorization_request_endpoint"]
    state = generate_token()
    pkce_verifier = generate_token(48)

    # Generate PKCE code_challenge, and use it for PAR request
    code_challenge = create_s256_code_challenge(pkce_verifier)
    code_challenge_method = "S256"

    par_body = {
        "response_type": "code",
        "code_challenge": code_challenge,
        "code_challenge_method": code_challenge_method,
        "state": state,
        "redirect_uri": redirect_uri,
        "scope": scope,
    }
    if login_hint:
        par_body["login_hint"] = login_hint

    # IMPORTANT: Pushed Authorization Request URL is untrusted input, SSRF mitigations are needed
    if not is_safe_url(par_url):
        raise ValueError(f"Unsafe PAR URL (SSRF blocked): {par_url}")
    dpop_authserver_nonce, resp = auth_server_post(
        authserver_url=authserver_url,
        client_id=client_id,
        client_secret_jwk=client_secret_jwk,
        dpop_private_jwk=dpop_private_jwk,
        dpop_authserver_nonce="",  # not yet known
        post_url=par_url,
        post_data=par_body
    )

    return pkce_verifier, state, dpop_authserver_nonce, resp


# Completes the auth flow by sending an initial auth token request.
# Returns token response (dict) and DPoP nonce (str)
def initial_token_request(
    auth_request: dict,
    code: str,
    client_id: str,
    redirect_uri: str,
    client_secret_jwk: JsonWebKey | None,
) -> Tuple[dict, str]:
    authserver_url = auth_request["authserver_iss"]

    # Re-fetch server metadata
    authserver_meta = fetch_authserver_meta(authserver_url)

    params = {
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": auth_request["pkce_verifier"]
    }

    token_url = authserver_meta["token_endpoint"]
    dpop_private_jwk = JsonWebKey.import_key(
        json.loads(auth_request["dpop_private_jwk"])
    )

    # IMPORTANT: Token URL is untrusted input, SSRF mitigations are needed
    if not is_safe_url(token_url):
        raise ValueError(f"Unsafe token URL (SSRF blocked): {token_url}")
    dpop_authserver_nonce, resp = auth_server_post(
        authserver_url=authserver_url,
        client_id=client_id,
        client_secret_jwk=client_secret_jwk,
        dpop_private_jwk=dpop_private_jwk,
        dpop_authserver_nonce=auth_request["dpop_authserver_nonce"],
        post_url=token_url,
        post_data=params
    )

    resp.raise_for_status()
    token_body = resp.json()

    # IMPORTANT: the 'sub' field must be verified against the original request by code calling this function.

    return token_body, dpop_authserver_nonce


# Returns token response (dict) and DPoP nonce (str)
def refresh_token_request(
    user: dict,
    client_id: str,
    client_secret_jwk: JsonWebKey | None,
) -> Tuple[dict, str]:
    authserver_url = user["authserver_iss"]

    # Re-fetch server metadata
    authserver_meta = fetch_authserver_meta(authserver_url)

    params = {
        "grant_type": "refresh_token",
        "refresh_token": user["refresh_token"]
    }

    # Retrieve the existing DPoP signing key for this account/session
    token_url = authserver_meta["token_endpoint"]
    dpop_private_jwk = JsonWebKey.import_key(json.loads(user["dpop_private_jwk"]))
    dpop_authserver_nonce = user["dpop_authserver_nonce"]

    # IMPORTANT: Token URL is untrusted input, SSRF mitigations are needed
    if not is_safe_url(token_url):
        raise ValueError(f"Unsafe token URL (SSRF blocked): {token_url}")
    dpop_authserver_nonce, resp = auth_server_post(
        authserver_url=authserver_url,
        client_id=client_id,
        client_secret_jwk=client_secret_jwk,
        dpop_private_jwk=dpop_private_jwk,
        dpop_authserver_nonce=dpop_authserver_nonce,
        post_url=token_url,
        post_data=params
    )

    if resp.status_code not in [200, 201]:
        # Caller (refresh_bluesky_token) catches the raise_for_status error below
        # and reports it to product analytics; log the response body here for context.
        logger.warning(
            "Bluesky token refresh returned status %s: %s",
            resp.status_code, resp.text[:300],
        )

    resp.raise_for_status()
    token_body = resp.json()

    return token_body, dpop_authserver_nonce


def pds_dpop_jwt(
    method: str,
    url: str,
    access_token: str,
    nonce: str,
    dpop_private_jwk: JsonWebKey,
) -> str:
    dpop_pub_jwk = json.loads(dpop_private_jwk.as_json(is_private=False))
    body = {
        "iat": int(time.time()),
        "exp": int(time.time()) + 10,
        "jti": generate_token(),
        "htm": method,
        "htu": url,
        # PKCE S256 is same as DPoP ath hashing
        "ath": create_s256_code_challenge(access_token),
    }
    if nonce:
        body["nonce"] = nonce
    dpop_proof = jwt.encode(
        {"typ": "dpop+jwt", "alg": "ES256", "jwk": dpop_pub_jwk},
        body,
        dpop_private_jwk,
    ).decode("utf-8")
    return dpop_proof

# Minimal www-authenticate header parser, only supports the format expected for DPoP nonce errors
def parse_www_authenticate(data: str) -> Tuple[str, dict]:
	scheme, _, params = data.partition(" ")
	items = urllib.request.parse_http_list(params)
	opts = urllib.request.parse_keqv_list(items)
	return scheme, opts

# A resource server may signal the need for a [new] DPoP nonce via one of two methods
# 1. WWW-Authenticate header with paramater error="use_dpop_nonce" (see https://datatracker.ietf.org/doc/html/rfc9449#RSNonce)
# 2. JSON response body with field error="use_dpop_nonce"
# The latter is only supposed to be returned by an Authorization Server (see https://datatracker.ietf.org/doc/html/rfc9449#name-authorization-server-provid), but we support it anyway.
def is_use_dpop_nonce_error_response(resp: Any) -> bool:
    if resp.status_code not in [400, 401]:
        return False
    www_authenticate = resp.headers.get("WWW-Authenticate")
    if www_authenticate:
        try:
            scheme, params = parse_www_authenticate(www_authenticate)
            if scheme.lower() == "dpop" and params.get("error") == "use_dpop_nonce":
                return True
        except Exception:
            pass
    try:
        json_body = resp.json()
        if isinstance(json_body, dict) and json_body.get("error") == "use_dpop_nonce":
            return True
    except Exception:
        pass
    return False


def pds_authed_req(
    method: str,
    url: str,
    user: dict,
    body=None,
    params: dict | None = None,
    *,
    raw_body: bytes | None = None,
    content_type: str | None = None,
) -> Tuple[Any, str]:
    """Authenticated PDS request with DPoP.

    Returns (response, updated_dpop_pds_nonce). Caller must persist the nonce
    when it changes. Supports GET and POST (JSON or raw binary via raw_body).
    """
    dpop_private_jwk = JsonWebKey.import_key(json.loads(user["dpop_private_jwk"]))
    dpop_pds_nonce = user.get("dpop_pds_nonce") or ""
    access_token = user["access_token"]
    method_u = method.upper()

    resp = None
    for _ in range(2):
        dpop_jwt = pds_dpop_jwt(
            method_u,
            url,
            access_token,
            dpop_pds_nonce,
            dpop_private_jwk,
        )
        headers = {
            "Authorization": f"DPoP {access_token}",
            "DPoP": dpop_jwt,
        }
        with hardened_http.get_session() as sess:
            if method_u == "GET":
                resp = sess.get(url, headers=headers, params=params)
            elif raw_body is not None:
                headers["Content-Type"] = content_type or "application/octet-stream"
                resp = sess.post(url, headers=headers, content=raw_body)
            else:
                resp = sess.post(url, headers=headers, json=body)

        if is_use_dpop_nonce_error_response(resp):
            dpop_pds_nonce = resp.headers["DPoP-Nonce"]
            user["dpop_pds_nonce"] = dpop_pds_nonce
            continue
        # Persist rotating nonces from successful responses when present
        if resp is not None and resp.headers.get("DPoP-Nonce"):
            dpop_pds_nonce = resp.headers["DPoP-Nonce"]
            user["dpop_pds_nonce"] = dpop_pds_nonce
        break

    return resp, dpop_pds_nonce
