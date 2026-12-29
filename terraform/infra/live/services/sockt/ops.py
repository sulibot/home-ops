#!/usr/bin/env python3
"""Sockt namespace adoption and read-only deployment checks. No Kubernetes Secret reads."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
TARGET = {"prod": "production", "staging": "staging"}
CLUSTER = "6a847f88-2e56-4fde-bbb3-6ccfbf033d80"  # sol kube-system UID
ADDRESS = "temporalcloud_namespace.observer"
IMAGE = "zot.sulibot.com/sockt-observer@sha256:"


def require(condition, detail):
    if not condition:
        raise SystemExit(detail)


def run_json(*args):
    # Never print a whole manifest, plan or command stderr.
    result = subprocess.run(args, capture_output=True, timeout=45)
    require(result.returncode == 0, f"{args[0]} {args[1]} failed, check credentials and connectivity")
    return json.loads(result.stdout)


def ready(obj):
    return any(c["type"] == "Ready" and c["status"] == "True"
               for c in obj.get("status", {}).get("conditions", []))


def observer(obj, target):
    spec = obj["spec"]
    status = obj["status"]
    require(status["observedGeneration"] == obj["metadata"]["generation"]
            and spec["replicas"] == status["readyReplicas"] == status["updatedReplicas"]
            == status["availableReplicas"] == status["replicas"] == 2,
            "Observer rollout incomplete")
    containers = spec["template"]["spec"]["containers"]
    require(len(containers) == 1 and containers[0]["name"] == "observer", "Unexpected worker")
    worker = containers[0]
    env = {x["name"]: x for x in worker["env"]}
    require(set(env) == {"TEMPORAL_NAMESPACE", "SOCKT_ENV", "TEMPORAL_API_KEY", "TEMPORAL_ADDRESS"}
            and not worker.get("envFrom"), "Unexpected observer environment")
    namespace = env["TEMPORAL_NAMESPACE"]["value"]
    require(env["SOCKT_ENV"]["value"] == target and re.fullmatch("sockt-" + target + r"\.[a-z0-9-]+", namespace)
            and env["TEMPORAL_ADDRESS"]["value"] == namespace + ".tmprl.cloud:7233"
            and env["TEMPORAL_API_KEY"]["valueFrom"]["secretKeyRef"] == {"key": "apiKey", "name": "observer"},
            "Worker environment, namespace, endpoint or key reference mismatch")
    require(re.fullmatch(re.escape(IMAGE) + "[a-f0-9]{64}", worker["image"]), "Image must be digest-pinned")
    return namespace


def staging_app(obj, kind):
    spec = obj["spec"]
    status = obj["status"]
    containers = spec["template"]["spec"]["containers"]
    require(status["observedGeneration"] == obj["metadata"]["generation"]
            and status["availableReplicas"] == status["updatedReplicas"] == spec["replicas"] > 0
            and len(containers) == 1, "Staging rollout incomplete")
    app = containers[0]
    values = {v["name"]: v for v in app["env"]}
    expected = {"SOCKT_ENV", "SUPABASE_ANON_KEY"}
    if kind == "functions":
        expected.update({"SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"})
        require(values["SUPABASE_URL"]["value"] == "http://sockt-supabase-kong:8000", "Wrong Supabase URL")
    require(app["name"] == kind and not app.get("envFrom") and set(values) == expected
            and values["SOCKT_ENV"]["value"] == "staging"
            and re.fullmatch(r"zot\.sulibot\.com/sockt-staging@sha256:[0-9a-f]{64}", app["image"]),
            "Unexpected staging environment or image")
    for name, key in [("SUPABASE_ANON_KEY", "anonKey"), ("SUPABASE_SERVICE_ROLE_KEY", "serviceKey")]:
        if name in expected:
            require(values[name]["valueFrom"]["secretKeyRef"] == {"name": "sockt-supabase", "key": key},
                    "Wrong staging Supabase key reference")
    return app["image"]


def verify(env):
    target = TARGET[env]

    def get(kind, name, ns=None):
        return run_json("kubectl", "--request-timeout=12s", "get", kind, name, "-o", "json",
                        *(["-n", ns] if ns else []))

    require(get("namespace", "kube-system")["metadata"]["uid"] == CLUSTER, "Wrong cluster")
    ns = "sockt-observer-" + target
    obj = get("deployment", "observer", ns)
    namespace = observer(obj, target)
    external = get("externalsecret", "observer", ns)
    spec = external["spec"]
    entries = spec["data"]
    require(ready(external) and spec["target"]["name"] == "observer"
            and spec["secretStoreRef"]["name"] == "onepassword-connect"
            and len(entries) == 1 and not spec.get("dataFrom")
            and entries[0]["secretKey"] == "apiKey"
            and entries[0]["remoteRef"]["key"] == ns and entries[0]["remoteRef"]["property"] == "apiKey",
            "Observer key source unhealthy")
    if env == "staging":
        for phase in ["boundary", "data", "migrate", "app"]:
            item = get("kustomization.kustomize.toolkit.fluxcd.io", "sockt-staging-" + phase, "flux-system")
            require(not item["spec"].get("suspend") and ready(item), f"Flux {phase} unhealthy")
        require(ready(get("helmrelease", "sockt", "sockt-staging")), "Staging Supabase unhealthy")
        images = {staging_app(get("deployment", "sockt-" + kind, "sockt-staging"), kind)
                  for kind in ["functions", "web"]}
        require(len(images) == 1, "Staging app image mismatch")
    else:
        release = run_json("curl", "-q", "-fsS", "--max-time", "12", "https://sockt.app/release.json")
        require(release["source"] == "clean" and re.fullmatch("[0-9a-f]{40}", release["revision"]),
                "Check the production release")
    return namespace


def check_plan(plan, target, namespace):
    require(plan["variables"]["target"]["value"] == target
            and plan["variables"]["namespace_id"]["value"] == namespace,
            "Saved plan belongs to another target")
    found = False
    for resource in plan["resource_changes"]:
        if resource["mode"] == "data":
            continue
        change = resource["change"]
        require(not found and resource["address"] == ADDRESS and change["actions"] in (["no-op"], ["update"]),
                "Only adoption or deletion protection is allowed")
        before, after = change["before"], change["after"]
        require(before["id"] == after["id"] == namespace and after["name"] == "sockt-" + target and
                change.get("importing", {}).get("id", namespace) == namespace, "Wrong namespace")
        require(after["namespace_lifecycle"]["enable_delete_protection"] is True, "Protection missing")
        # Allow only this setting plus provider-computed endpoints.
        for key in (set(before) | set(after) | set(change.get("after_unknown", {}))) - {"namespace_lifecycle", "endpoints"}:
            require(before.get(key) == after.get(key) and change.get("after_unknown", {}).get(key) is not True,
                    "Unexpected change to " + key)
        require(after["namespace_lifecycle"] == {"enable_delete_protection": True}, "Unexpected lifecycle")
        found = True
    require(found, "Missing namespace in plan")


def clean_env():
    require(not any(k.startswith(("TF_CLI_ARGS", "TF_VAR_", "TG_", "TERRAGRUNT_", "TF_LOG")) or
                    k in ("TF_WORKSPACE", "TF_DATA_DIR", "TF_CLI_CONFIG_FILE") for k in os.environ),
            "Remove CLI or environment overrides before planning")
    keys = ("HOME", "USER", "PATH", "TMPDIR", "KUBECONFIG", "GOOGLE_APPLICATION_CREDENTIALS",
            "CLOUDSDK_CONFIG", "LANG", "SSL_CERT_FILE", "XDG_CONFIG_HOME")
    return dict({k: os.environ[k] for k in keys if k in os.environ}, TG_TF_PATH=shutil.which("tofu") or "tofu")


def inspect_plan(env, namespace, plan):
    require(0 <= time.time() - plan.stat().st_mtime < 1800, "Plan expired, re-plan")
    check_plan(run_json("tofu", "show", "-json", str(plan)), TARGET[env], namespace)


def gate(env, command, args):
    require(command in ("plan", "apply"), "Use the checked plan and apply commands")
    namespace = verify(env)
    require(namespace == os.getenv("SOCKT_NAMESPACE_ID"), "Check the target and use ops.py")
    plan = ROOT / env / ".runtime" / "namespace.tfplan"
    require(args == [command, "-input=false", "-lock-timeout=120s",
                     ("-out=" if command == "plan" else "") + str(plan)], "Use ops.py without overrides")
    if command == "apply":
        inspect_plan(env, namespace, plan)


def main():
    os.umask(0o077)
    args = sys.argv[1:]
    require(len(args) >= 2 and args[1] in TARGET, "Usage: ops.py verify|plan|apply staging|prod")
    command, env = args[:2]
    if command == "inspect" and len(args) == 2:
        return inspect_plan(env, os.environ["SOCKT_NAMESPACE_ID"], ROOT / env / ".runtime" / "namespace.tfplan")
    if command == "gate" and len(args) == 4:
        return gate(env, args[2], json.loads(args[3]))
    require(len(args) == 2 and command in ("verify", "plan", "apply"), "Unknown command")
    namespace = verify(env)
    print(env, "deployment and observer checks passed", flush=True)
    if command == "verify":
        return
    require(os.environ.get("TEMPORAL_CLOUD_API_KEY"), "Inject the operator TEMPORAL_CLOUD_API_KEY")
    directory = ROOT / env
    plan = directory / ".runtime" / "namespace.tfplan"
    plan.parent.mkdir(exist_ok=True, mode=0o700)
    if command == "plan":
        plan.unlink(missing_ok=True)
    else:
        require(plan.is_file(), "Create and review a plan first")
        require(input(f"Apply reviewed plan? Type {env} to continue: ") == env, "Cancelled")
    child = dict(clean_env(), SOCKT_NAMESPACE_ID=namespace)
    subprocess.run(["terragrunt", "init", "-input=false", "-lockfile=readonly"], check=True, cwd=directory, env=child)
    child["TEMPORAL_CLOUD_API_KEY"] = os.environ["TEMPORAL_CLOUD_API_KEY"]
    subprocess.run(["terragrunt", command, "-input=false", "-lock-timeout=120s",
                    ("-out=" if command == "plan" else "") + str(plan)], check=True, cwd=directory, env=child)
    if command == "apply":
        plan.unlink()
        verify(env)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, IndexError, TypeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit("Preflight or deployment failed (" + type(exc).__name__ + "). Check the release and credentials.")
