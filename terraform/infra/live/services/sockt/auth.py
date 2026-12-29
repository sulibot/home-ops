#!/usr/bin/env python3
"""Operate the existing production Supabase unit with scoped credentials."""
import json
import os
import subprocess
import sys
import time

from ops import ROOT, clean_env, require, run_json

UNIT = ROOT.parent / "supabase-sockt"
SECRETS = ROOT.parents[1] / "common" / "secrets.sops.yaml"
FIELDS = ("sockt_google_client_secret", "sockt_microsoft_client_secret",
          "plumb_smtp_sender", "plumb_smtp_password")
PROJECT = "nagkxuryksmcdugwfsdh"  # sockt-stage-a is production


def extract(field):
    result = subprocess.run(["sops", "--decrypt", "--extract", json.dumps([field]), str(SECRETS)],
                            text=True, capture_output=True, timeout=45)
    require(result.returncode == 0 and result.stdout.strip(), "Missing SOPS access or " + field)
    return result.stdout.strip()


def check(plan):
    resources = [r for r in plan["resource_changes"] if r["mode"] == "managed"]
    require(len(resources) == 1 and resources[0]["address"] == "supabase_settings.sockt",
            "Expected existing production settings only")
    change = resources[0]["change"]
    require(change["actions"] in (["no-op"], ["update"])
            and change["before"]["project_ref"] == change["after"]["project_ref"] == PROJECT,
            "Refusing new, removed or retargeted settings")
    auth = json.loads(change["after"]["auth"])
    require(auth["site_url"] == "https://sockt.app" and auth["external_azure_enabled"] is True
            and auth["external_google_enabled"] is True and auth["external_email_enabled"] is True,
            "Production sign-in settings changed unexpectedly")


def main():
    os.umask(0o077)
    require(sys.argv[1:] in (["plan", "prod"], ["apply", "prod"]), "Usage: auth.py plan|apply prod")
    command = sys.argv[1]
    child = clean_env()
    os.chdir(UNIT)
    plan = UNIT / ".runtime" / "auth.tfplan"
    plan.parent.mkdir(mode=0o700, exist_ok=True)
    subprocess.run(["terragrunt", "init", "-input=false", "-lockfile=readonly"], check=True, env=child)
    if command == "plan":
        plan.unlink(missing_ok=True)
        child["TF_VAR_sockt_auth"] = json.dumps({k: extract(k) for k in FIELDS})
    else:
        require(0 <= time.time() - plan.stat().st_mtime < 1800, "Plan expired, re-plan")
        check(run_json("tofu", "show", "-json", str(plan)))
        require(input("Type prod to apply reviewed sign-in settings: ") == "prod", "Cancelled")
    child["SUPABASE_ACCESS_TOKEN"] = extract("supabase_access_token")
    subprocess.run(["terragrunt", command, "-input=false", "-lock-timeout=120s",
                    ("-out=" if command == "plan" else "") + str(plan)], env=child, check=True)
    if command == "plan":
        check(run_json("tofu", "show", "-json", str(plan)))
    else:
        plan.unlink()


if __name__ == "__main__":
    try:
        main()
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit("Auth operation failed (" + type(exc).__name__ + "). Check access and state.")
