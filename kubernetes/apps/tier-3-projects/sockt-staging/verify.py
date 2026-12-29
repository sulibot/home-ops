#!/usr/bin/env python3
"""Render the actual Flux and Helm layers with a local copy of the chart."""

import argparse
import json
from pathlib import Path
import re
import runpy
import subprocess
import tempfile
from unittest.mock import patch

import yaml


HERE = Path(__file__).resolve().parent
NAMESPACE = "sockt-staging"


def check(condition, message):
    if not condition:
        raise SystemExit(message)


def run(*cmd):
    return subprocess.check_output(cmd, cwd=HERE, text=True)


def load(doc):
    return [obj for obj in yaml.safe_load_all(doc) if obj]


def network_probes(container):
    ports = {p.get("name"): p["containerPort"] for p in container.get("ports", [])}
    for name in ("startupProbe", "livenessProbe", "readinessProbe"):
        probe = container.get(name, {})
        # Exec probes (including pg_isready) run inside the container.
        for kind in ("httpGet", "tcpSocket", "grpc"):
            if kind in probe:
                port = probe[kind]["port"]
                yield ports.get(port, port)


def verify_policies(manifests, probes):
    # These policies are additive. Check the full set of grants, including
    # additional peers or policies that could silently widen the boundary.
    policies = {}
    for obj in manifests:
        if obj["kind"].endswith("NetworkPolicy"):
            name = obj["metadata"]["name"]
            check(name not in policies, "Duplicate network policy")
            policies[name] = obj
    check(set(policies) == {"default-deny", "sockt-local", "mail-sink", "gateway", "probes"},
          "Unexpected network policy set")

    def policy(name, kind="NetworkPolicy", field="spec"):
        obj = policies[name]
        check(obj["kind"] == kind and set(obj) == {"apiVersion", "kind", "metadata", field},
              f"Unexpected policy definition for {name}")
        return obj[field]

    instance = {"app.kubernetes.io/instance": "sockt"}
    app = "app.kubernetes.io/name"
    both = ["Ingress", "Egress"]
    check(policy("default-deny") == {"podSelector": {}, "policyTypes": both, "ingress": [], "egress": []},
          "Missing default deny")
    ports = [{"protocol": "TCP", "port": p} for p in (1025, 3000, 4000, 5000, 5001, 5432, 8000, 9999)]
    local = [{"podSelector": {"matchLabels": instance}}]
    dns = [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
            "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}}}]
    check(policy("sockt-local") == {
        "podSelector": {"matchLabels": instance, "matchExpressions": [
            {"key": app, "operator": "NotIn", "values": ["sockt-web", "sockt-mailpit"]}]},
        "policyTypes": both,
        "ingress": [{"from": local, "ports": ports}],
        "egress": [{"to": local, "ports": ports},
                   {"to": dns, "ports": [{"protocol": p, "port": 53} for p in ("UDP", "TCP")]}],
    }, "Unexpected local ingress or egress")
    auth = {"podSelector": {"matchLabels": {app: "supabase-auth", **instance}}}
    check(policy("mail-sink") == {
        "podSelector": {"matchLabels": {app: "sockt-mailpit"}},
        "policyTypes": ["Ingress"],
        "ingress": [{"from": [auth], "ports": [{"protocol": "TCP", "port": 1025}]}],
    }, "Unexpected SMTP access")

    def ingress(entity, *allowed):
        tcp = [{"protocol": "TCP", "port": str(p)} for p in allowed]
        return [{"fromEntities": [entity], "toPorts": [{"ports": tcp}]}]

    check(policy("gateway", "CiliumNetworkPolicy") == {
        "endpointSelector": {"matchLabels": instance, "matchExpressions": [
            {"key": app, "operator": "In", "values": ["sockt-web", "supabase-kong"]}]},
        "ingress": ingress("ingress", 8080, 8000),
    }, "Unexpected gateway peers, selector or ports")

    expected = [{"endpointSelector": {"matchLabels": {app: name, **instance}},
                 "ingress": ingress("host", port)} for name, port in probes]
    observed = policy("probes", "CiliumNetworkPolicy", "specs")
    check(len(observed) == len(expected) and all(rule in observed for rule in expected),
          f"Kubelet policy must match exactly {sorted(probes)}")
    print("Verified kubelet access to " + ", ".join(f"{n}/{p}" for n, p in sorted(probes)))


def verify_migration(job):
    check(job["backoffLimit"] == 2 and job["activeDeadlineSeconds"] == 900
          and job["template"]["spec"]["restartPolicy"] == "Never", "Unexpected migration retry policy")


def verify_kong(find):
    # The chart's empty apikey Secret only concerns optional asymmetric keys.
    # Kong authenticates our staging JWTs with its separately injected credentials.
    config = yaml.safe_load(find("ConfigMap", "sockt-supabase-kong", "data")["kong.yml"])
    consumers = {c["username"]: c for c in config["consumers"]}
    kong = find("Deployment", "sockt-supabase-kong")["template"]["spec"]["containers"][0]
    env = {e["name"]: e for e in kong["env"]}
    for user, name, field in (("anon", "SUPABASE_ANON_KEY", "anonKey"),
                              ("service_role", "SUPABASE_SERVICE_KEY", "serviceKey")):
        check(env[name]["valueFrom"]["secretKeyRef"] == {"name": "sockt-supabase", "key": field}
              and {"key": "${" + name + "}"} in consumers[user]["keyauth_credentials"],
              f"Missing Kong {user} credential")
    rest = next(s for s in config["services"] if s["name"] == "rest-v1")
    check(any(p["name"] == "key-auth" for p in rest["plugins"]), "REST key authentication missing")


def verify(chart, work, schemas):
    sources = [work / "stages.yaml"]
    sources[0].write_text(run("kustomize", "build", ".."))
    stages = {m["metadata"]["name"]: m["spec"] for m in load(sources[0].read_text())
              if m["metadata"]["name"].startswith("sockt-staging-")}
    manifests = []
    previous = None
    for phase in ("boundary", "data", "migrate", "app"):
        name = "sockt-staging-" + phase
        stage = stages[name]
        if previous:
            check(stage["dependsOn"][0]["name"] == previous, f"Missing predecessor for {phase}")
            check(stage.get("suspend") or not stages[previous].get("suspend"),
                  f"Suspended predecessor for {phase}")
        previous = name
        check(stage["wait"] and stage["path"].endswith("/sockt-staging/" + phase), name)
        resource = run("flux", "build", "kustomization", name, "--kustomization-file",
                       "ks.yaml", "--path", phase, "--dry-run")
        manifests.extend(load(resource))
        sources.append(work / f"{phase}.yaml")
        sources[-1].write_text(resource)
    migrate, app = [stages["sockt-staging-" + s] for s in ("migrate", "app")]
    check(migrate["images"] == app["images"], "App and migrator image pins differ")
    digest = migrate["images"][0]["digest"]
    check(re.fullmatch("sha256:[0-9a-f]{64}", digest), "Invalid image digest")
    if not migrate.get("suspend"):
        check(digest != "sha256:" + "0" * 64, "Unpromoted staging digest")
    check("dep.metadata.generation" in app["dependsOn"][0]["readyExpr"], "Check migration generation")

    def find(kind, name, field="spec"):
        found = [m for m in manifests if m["kind"] == kind and m["metadata"]["name"] == name]
        check(len(found) == 1, f"Expected one {kind}/{name}")
        return found[0][field]

    release = find("HelmRelease", "sockt")
    info = yaml.safe_load((chart / "Chart.yaml").read_text())
    check(info["version"] == release["chart"]["spec"]["version"], "Wrong Supabase chart")
    values = work / "values.yaml"
    values.write_text(yaml.safe_dump(release["values"]))
    (work / "chart.yaml").write_text(run("helm", "template", "sockt", str(chart),
                                         "--skip-tests", "-n", NAMESPACE, "-f", str(values)))
    renderer = dict(release["postRenderers"][0]["kustomize"], resources=["chart.yaml"],
                    namespace=NAMESPACE, apiVersion="kustomize.config.k8s.io/v1beta1", kind="Kustomization")
    (work / "kustomization.yaml").write_text(yaml.safe_dump(renderer))
    rendered = run("kustomize", "build", str(work))
    manifests.extend(load(rendered))
    sources.append(work / "supabase.yaml")
    sources[-1].write_text(rendered)

    eso = find("ExternalSecret", "sockt-supabase")
    check(eso["secretStoreRef"]["name"] == "onepassword-connect"
          and eso["dataFrom"] == [{"extract": {"key": NAMESPACE}}], "Unexpected secret source")
    fields = eso["target"]["template"]["data"]
    # Test the field contract with dummy values, without contacting 1Password.
    with patch("secrets.token_hex", side_effect=lambda n: "0" * (n * 2)):
        generator = runpy.run_path(str(HERE / "create-secret.py"))
        item = generator["make_item"]()
    required = set(re.findall(r"{{ \.(\w+) }}", json.dumps(fields)))
    check(required == {f["label"] for f in item["fields"]}, "Mismatch in 1Password field names")
    keys = {"sockt-supabase": fields}
    for obj in manifests:
        if obj["kind"] == "Secret":
            check(obj["metadata"]["name"] == "sockt-supabase-apikey"
                  and not any(obj["data"].values()), "Unexpected embedded secret")
            keys[obj["metadata"]["name"]] = obj["data"]

    modes = set()
    probes = set()
    for obj in manifests:
        kind, meta = obj["kind"], obj["metadata"]
        check(kind == "Namespace" or meta.get("namespace") == NAMESPACE, "Namespace escape")
        check(kind not in ("Ingress", "RoleBinding", "ClusterRoleBinding"), "Unexpected exposure")
        if kind == "Service":
            check(obj["spec"].get("type", "ClusterIP") == "ClusterIP", "Non-local Service")
        if kind not in ("Deployment", "StatefulSet", "Job"):
            continue
        template = obj["spec"]["template"]
        pod = template["spec"]
        check(pod["automountServiceAccountToken"] is False and not pod.get("hostNetwork"), meta["name"])
        check(template["metadata"]["labels"]["app.kubernetes.io/instance"] == "sockt", meta["name"])
        for container in pod["containers"] + pod.get("initContainers", []):
            component = template["metadata"]["labels"]["app.kubernetes.io/name"]
            probes.update((component, port) for port in network_probes(container))
            check(re.search("@sha256:[a-f0-9]{64}$", container["image"]), "Unpinned image")
            env = {var["name"]: var for var in container.get("env", [])}
            for var in env.values():
                ref = var.get("valueFrom", {}).get("secretKeyRef")
                if ref:
                    check(ref["key"] in keys[ref["name"]], "Missing secret key in " + meta["name"])
            if container["image"].startswith("zot.sulibot.com/sockt-staging"):
                check(container["image"].endswith("@" + digest), "Staging image mismatch")
                role = container["args"][0]
                modes.add(role)
                check(env["SOCKT_ENV"]["value"] == "staging", "Staging guard missing")
                allowed = {"web": {"SUPABASE_ANON_KEY"}, "migrate": {"SUPABASE_DB_URL"},
                           "functions": {"SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY"}}
                check(set(env) == allowed[role] | {"SOCKT_ENV"} and not container.get("envFrom"),
                      f"Unexpected {role} credentials")
    verify_policies(manifests, probes)
    verify_migration(find("Job", "sockt-migrate"))
    verify_kong(find)
    check(modes == {"migrate", "web", "functions"}, "Incomplete application")
    svc = find("Service", "sockt-supabase-functions")
    labels = find("Deployment", "sockt-functions")["template"]["metadata"]["labels"]
    check(svc["selector"] == labels and svc["ports"][0]["targetPort"] == 8000, "Edge Service mismatch")
    check("http://sockt-supabase-functions:8000/" in rendered, "Missing Kong Edge route")
    check(sum(m["kind"] == "HTTPRoute" for m in manifests) == 1, "Expected one private route")
    route = find("HTTPRoute", "sockt")
    check(route["hostnames"] == ["sockt-staging.sulibot.com"]
          and route["parentRefs"] == [{"name": "gateway-internal", "namespace": "network",
                                       "sectionName": "sulibot-wildcard-https"}], "Route escape")
    if schemas:
        run_args = ["kubeconform", "-strict", "-summary", "-schema-location", "default",
                    "-schema-location", "https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/"
                    "{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"]
        subprocess.run([*run_args, HERE / "ks.yaml", HERE / "probe.yaml", *sources[1:]], check=True)
    print(f"Verified four stages and {len(manifests)} rendered resources without a cluster.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("chart", type=Path, help="Extracted Supabase chart directory")
    parser.add_argument("--schemas", action="store_true", help="Fetch and verify public CRD schemas")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        verify(args.chart.resolve(), Path(tmp), args.schemas)
