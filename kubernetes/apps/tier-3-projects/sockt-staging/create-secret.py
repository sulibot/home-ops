#!/usr/bin/env python3
"""Provision one fresh, isolated Supabase item. Never print any values."""

import argparse
import base64
import hashlib
import hmac
import json
import secrets
import subprocess
import time

VAULT = "Kubernetes"
ITEM = "sockt-staging"


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def token(secret, role, now):
    header = {"alg": "HS256", "typ": "JWT"}
    claims = {"iss": "supabase", "ref": ITEM, "role": role, "iat": now,
              "exp": now + 365 * 24 * 3600}
    payload = ".".join(encode(json.dumps(part, separators=(",", ":")).encode())
                       for part in [header, claims])
    signature = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest()
    return payload + "." + encode(signature)


def make_item():
    key = secrets.token_hex(32)
    now = int(time.time())
    values = {
        "dbPassword": secrets.token_hex(32),
        "jwtSecret": key,
        "anonKey": token(key, "anon", now),
        "serviceKey": token(key, "service_role", now),
        "realtimeSecretKeyBase": secrets.token_hex(48),
        "realtimeDbEncKey": secrets.token_hex(8),
        "s3KeyId": secrets.token_hex(10),
        "s3AccessKey": secrets.token_hex(20),
        "dashboardPassword": secrets.token_hex(24),
        "smtpPassword": secrets.token_hex(24),
    }
    return {"category": "SECURE_NOTE", "title": ITEM,
            "fields": [{"label": name, "type": "CONCEALED", "value": value}
                       for name, value in values.items()]}


def create():
    # A failed or locked vault must never be interpreted as a missing item.
    result = subprocess.run(["op", "item", "list", "--vault", VAULT, "--format", "json"],
                            capture_output=True, check=True)
    items = json.loads(result.stdout)
    if not isinstance(items, list) or any(i["title"] == ITEM for i in items):
        raise SystemExit("Cannot safely create sockt-staging. Check for an existing item.")
    # Pipe sensitive fields. No command-line values, shell, files or item output.
    subprocess.run(["op", "item", "create", "--vault", VAULT, "-"],
                   input=json.dumps(make_item()).encode(), stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, check=True)
    print("Created Kubernetes/sockt-staging. Renew both staging API keys within 365 days.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--create", required=True, action="store_true",
                        help="Create Kubernetes/sockt-staging if absent")
    parser.parse_args()
    try:
        create()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError):
        raise SystemExit("Could not verify or create the 1Password item. Check CLI access and the vault.") from None
