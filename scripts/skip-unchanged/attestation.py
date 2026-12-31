import base64
import hashlib
import json
import os
import urllib.parse
import urllib.request

from inputs import NotReusable

ISSUER = "https://token.actions.githubusercontent.com"
MAX_AGE_SECONDS = 7 * 24 * 3600
CLOCK_SKEW_SECONDS = 60
SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def get_json(url, headers=None):
    # nosemgrep: dynamic-urllib-use-detected
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=15) as response:
        return json.load(response)


def mint(key):
    url = f"{os.environ['ACTIONS_ID_TOKEN_REQUEST_URL']}&audience={urllib.parse.quote(key)}"
    return get_json(url, {"Authorization": f"Bearer {os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']}"})["value"]


def signing_keys():
    return {key["kid"]: key for key in get_json(f"{ISSUER}/.well-known/jwks")["keys"]}


def decode(part):
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def signature_matches(signed, signature, jwk):
    modulus, exponent = (int.from_bytes(decode(jwk[field]), "big") for field in ("n", "e"))
    size = (modulus.bit_length() + 7) // 8
    digest = SHA256_DIGEST_INFO + hashlib.sha256(signed).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    value = int.from_bytes(signature, "big")
    return len(signature) == size and value < modulus and pow(value, exponent, modulus).to_bytes(size, "big") == expected


def workflow_path(ref):
    return ref.split("@", 1)[0]


def verify(token, key, keys, repository_id, workflow_ref, now):
    try:
        header, payload, signature = token.split(".")
        jwk = keys[json.loads(decode(header))["kid"]]
        signed = f"{header}.{payload}".encode()
        genuine = signature_matches(signed, decode(signature), jwk)
        claims = json.loads(decode(payload)) if genuine else {}
    except (ValueError, KeyError, TypeError) as error:
        raise NotReusable(f"unreadable attestation: {error!r}") from error
    if not genuine:
        raise NotReusable("attestation not signed by GitHub")
    workflow = workflow_path(workflow_ref)
    expected = {
        "iss": ISSUER,
        "aud": key,
        "repository_id": repository_id,
        "workflow_ref": workflow,
        "job_workflow_ref": workflow,
    }
    actual = claims | {name: workflow_path(str(claims.get(name))) for name in ("workflow_ref", "job_workflow_ref")}
    wrong = [name for name, value in expected.items() if actual.get(name) != value]
    if claims.get("event_name") not in ("push", "pull_request"):
        wrong.append("event_name")
    if wrong:
        raise NotReusable(f"attestation is for something else: {', '.join(wrong)}")
    age = now - claims["iat"]
    if not -CLOCK_SKEW_SECONDS <= age <= MAX_AGE_SECONDS:
        raise NotReusable(f"attestation expired, {age / 3600:.0f} h old")
    return claims
