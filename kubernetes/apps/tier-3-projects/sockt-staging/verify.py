#!/usr/bin/env python3
"""Render the actual Flux and Helm layers with a local copy of the chart."""

import argparse
import hashlib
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
CHART_ARCHIVE_SHA256 = "5aa07424e1137733642e3d765f0d64cd770cf929933a589459f4d2ad005e1416"
CHART_TREE_SHA256 = "9b897e1bef82d9492d6b9be9d4f47b64fca842a9a608e6f30e57dc9b9c79deb2"
STAGES = ("boundary", "data", "migrate", "app")
IMAGE = "zot.sulibot.com/sockt-staging"
READY_EXPR = (
    "(!has(dep.spec.suspend) || !dep.spec.suspend) && "
    "dep.spec.images[0].digest == self.spec.images[0].digest && "
    "dep.metadata.generation == dep.status.observedGeneration && "
    "dep.status.conditions.exists(c, c.type == 'Ready' && c.status == 'True')"
)
ALLOWED_KINDS = {
    "v1": {"ConfigMap", "LimitRange", "Namespace", "PersistentVolumeClaim", "ResourceQuota",
           "Secret", "Service", "ServiceAccount"},
    "apps/v1": {"Deployment", "StatefulSet"},
    "batch/v1": {"Job"},
    "cilium.io/v2": {"CiliumNetworkPolicy"},
    "external-secrets.io/v1": {"ExternalSecret"},
    "gateway.networking.k8s.io/v1": {"HTTPRoute"},
    "helm.toolkit.fluxcd.io/v2": {"HelmRelease"},
    "networking.k8s.io/v1": {"NetworkPolicy"},
    "source.toolkit.fluxcd.io/v1": {"HelmRepository"},
}
SERVICE_PORTS = {
    "sockt-web": 8080, "sockt-mailpit": 1025,
    "sockt-supabase-auth": 9999, "sockt-supabase-db": 5432, "sockt-supabase-functions": 8000,
    "sockt-supabase-imgproxy": 5001, "sockt-supabase-kong": 8000, "sockt-supabase-realtime": 4000,
    "sockt-supabase-rest": 3000, "sockt-supabase-storage": 5000,
}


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


def verify_service(name, spec):
    # Explicit Service shape also excludes externalIPs, ExternalName, node ports
    # and alternate selectors that could redirect a private route.
    check(name in SERVICE_PORTS, f"Unexpected Service {name}")
    port = SERVICE_PORTS[name]
    selector = {"app.kubernetes.io/name": name}
    endpoint = {"name": "smtp" if name == "sockt-mailpit" else "http",
                "port": port, "targetPort": "http" if name == "sockt-web" else port}
    expected = {"ipFamilyPolicy": "SingleStack", "ipFamilies": ["IPv6" if name == "sockt-web" else "IPv4"],
                "ports": [endpoint], "selector": selector}
    if name.startswith("sockt-supabase-"):
        selector.update({"app.kubernetes.io/name": name[len("sockt-"):], "app.kubernetes.io/instance": "sockt"})
        endpoint["protocol"] = "TCP"
        expected["type"] = "ClusterIP"
    if name == "sockt-supabase-kong":
        expected.update(ipFamilyPolicy="RequireDualStack", ipFamilies=["IPv6", "IPv4"])
    check(spec == expected, f"Unexpected Service exposure or target for {name}")


def verify_resource(obj):
    kind, meta = obj["kind"], obj["metadata"]
    check(kind in ALLOWED_KINDS.get(obj["apiVersion"], ()), f"Unexpected resource kind {kind}")
    scope = meta["name"] if kind == "Namespace" else meta.get("namespace")
    check(scope == NAMESPACE, "Namespace escape")
    if kind == "Service":
        verify_service(meta["name"], obj["spec"])


def verify_route(route):
    paths = [{"path": {"type": "PathPrefix", "value": f"/{api}/v1"}}
             for api in ("auth", "rest", "functions", "storage", "realtime")]
    check(route == {
        "parentRefs": [{"name": "gateway-internal", "namespace": "network",
                        "sectionName": "sulibot-wildcard-https"}],
        "hostnames": ["sockt-staging.sulibot.com"],
        "rules": [
            {"matches": paths, "backendRefs": [{"name": "sockt-supabase-kong", "port": 8000}]},
            {"backendRefs": [{"name": "sockt-web", "port": 8080}]},
        ],
    }, "Unexpected route, path or backend")


def verify_migration(job):
    check(job.get("backoffLimit") == 2 and job.get("activeDeadlineSeconds") == 900
          and job["template"]["spec"].get("restartPolicy") == "Never"
          and "ttlSecondsAfterFinished" not in job, "Unexpected migration retry or retention policy")


def verify_stages(stages):
    names = [f"{NAMESPACE}-{phase}" for phase in STAGES]
    check(set(stages) == set(names), "Unexpected staging phase")
    for index, (phase, name) in enumerate(zip(STAGES, names)):
        stage = stages[name]
        check(stage["wait"] and stage["path"] == f"./kubernetes/apps/tier-3-projects/{NAMESPACE}/{phase}"
              and stage["sourceRef"] == {"kind": "GitRepository", "name": "flux-system"}, name)
        if index:
            previous = names[index - 1]
            dependency = {"name": previous}
            if phase == "app":
                dependency["readyExpr"] = READY_EXPR
            check(stage["dependsOn"] == [dependency], f"Unexpected dependency gate for {phase}")
            check(stage.get("suspend") or not stages[previous].get("suspend"),
                  f"Suspended predecessor for {phase}")
    migrate, app = (stages[name] for name in names[-2:])
    digest = migrate["images"][0]["digest"]
    check(migrate["images"] == app["images"] == [{"name": IMAGE, "digest": digest}],
          "App and migrator image pins differ")
    check(re.fullmatch("sha256:[0-9a-f]{64}", digest), "Invalid image digest")
    if not migrate.get("suspend"):
        check(digest != "sha256:" + "0" * 64, "Unpromoted staging digest")
    return digest


def verify_chart(chart):
    if chart.is_file():
        check(hashlib.sha256(chart.read_bytes()).hexdigest() == CHART_ARCHIVE_SHA256,
              "Unexpected Supabase chart archive")
        return
    # Keep offline validation compatible with helm pull --untar. Include paths
    # and file contents in a stable order, independent of mtimes and tar headers.
    tree = hashlib.sha256()
    for path in sorted(chart.rglob("*"), key=lambda entry: entry.relative_to(chart).as_posix()):
        check(not path.is_symlink(), "Unexpected chart symlink")
        if path.is_file():
            tree.update(path.relative_to(chart).as_posix().encode() + b"\0")
            tree.update(hashlib.sha256(path.read_bytes()).digest())
    check(tree.hexdigest() == CHART_TREE_SHA256, "Unexpected Supabase chart contents")


def verify_helm(release, repository):
    check(repository == {"interval": "1h", "url": "https://supabase-community.github.io/supabase-kubernetes"}
          and release.get("releaseName") == "sockt"
          and release.get("chart") == {"spec": {
              "chart": "supabase", "version": "0.8.0", "interval": "1h",
              "sourceRef": {"kind": "HelmRepository", "name": "supabase-community"},
          }}, "Unexpected Supabase chart identity")
    check(set(release) == {"releaseName", "interval", "timeout", "maxHistory", "chart", "upgrade",
                           "postRenderers", "values"}, "Unverified HelmRelease inputs")
    renderers = release["postRenderers"]
    check(len(renderers) == 1 and set(renderers[0]) == {"kustomize"}, "Unexpected Helm post-renderers")


def verify_defaults(limits):
    check(limits == {"limits": [{"type": "Container", "defaultRequest": {"cpu": "50m", "memory": "128Mi"},
                                 "default": {"memory": "512Mi"}}]}, "Unexpected LimitRange defaults")


def verify_container(pod, container):
    check(not container.get("envFrom"), "Unexpected bulk environment source")
    if container["image"].startswith(IMAGE):
        security = pod["securityContext"]
        check(security.get("runAsNonRoot") is True and security.get("runAsUser") == 10001
              and security.get("runAsGroup") == 10001 and security.get("seccompProfile") == {"type": "RuntimeDefault"}
              and container.get("securityContext") == {"allowPrivilegeEscalation": False,
                  "readOnlyRootFilesystem": True, "capabilities": {"drop": ["ALL"]}}, "Unsafe Sockt container")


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
    digest = verify_stages(stages)
    manifests = []
    for phase in STAGES:
        name = f"{NAMESPACE}-{phase}"
        resource = run("flux", "build", "kustomization", name, "--kustomization-file",
                       "ks.yaml", "--path", phase, "--dry-run")
        manifests.extend(load(resource))
        sources.append(work / f"{phase}.yaml")
        sources[-1].write_text(resource)

    def find(kind, name, field="spec"):
        found = [m for m in manifests if m["kind"] == kind and m["metadata"]["name"] == name]
        check(len(found) == 1, f"Expected one {kind}/{name}")
        return found[0][field]

    release = find("HelmRelease", "sockt")
    verify_helm(release, find("HelmRepository", "supabase-community"))
    verify_chart(chart)
    verify_defaults(find("LimitRange", "sockt"))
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
        verify_resource(obj)
        if kind not in ("Deployment", "StatefulSet", "Job"):
            continue
        template = obj["spec"]["template"]
        pod = template["spec"]
        check(pod["automountServiceAccountToken"] is False and not pod.get("hostNetwork"), meta["name"])
        check(template["metadata"]["labels"]["app.kubernetes.io/instance"] == "sockt", meta["name"])
        for container in pod["containers"] + pod.get("initContainers", []):
            verify_container(pod, container)
            check(not any(p.get("hostPort") for p in container.get("ports", [])), "Host port exposure")
            component = template["metadata"]["labels"]["app.kubernetes.io/name"]
            probes.update((component, port) for port in network_probes(container))
            check(re.search("@sha256:[a-f0-9]{64}$", container["image"]), "Unpinned image")
            env = {var["name"]: var for var in container.get("env", [])}
            for var in env.values():
                ref = var.get("valueFrom", {}).get("secretKeyRef")
                if ref:
                    check(ref["key"] in keys[ref["name"]], "Missing secret key in " + meta["name"])
            if container["image"].startswith(IMAGE):
                check(container["image"] == IMAGE + "@" + digest, "Staging image mismatch")
                role = container["args"][0]
                modes.add(role)
                check(env["SOCKT_ENV"]["value"] == "staging", "Staging guard missing")
                allowed = {"web": {"SUPABASE_ANON_KEY"}, "migrate": {"SUPABASE_DB_URL"},
                           "functions": {"SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY"}}
                check(set(env) == allowed[role] | {"SOCKT_ENV"},
                      f"Unexpected {role} credentials")
    verify_policies(manifests, probes)
    verify_migration(find("Job", "sockt-migrate"))
    verify_kong(find)
    check(modes == {"migrate", "web", "functions"}, "Incomplete application")
    services = [m["metadata"]["name"] for m in manifests if m["kind"] == "Service"]
    check(sorted(services) == sorted(SERVICE_PORTS), "Unexpected set of Services")
    svc = find("Service", "sockt-supabase-functions")
    labels = find("Deployment", "sockt-functions")["template"]["metadata"]["labels"]
    check(svc["selector"] == labels and svc["ports"][0]["targetPort"] == 8000, "Edge Service mismatch")
    check("http://sockt-supabase-functions:8000/" in rendered, "Missing Kong Edge route")
    check(sum(m["kind"] == "HTTPRoute" for m in manifests) == 1, "Expected one private route")
    verify_route(find("HTTPRoute", "sockt"))
    if schemas:
        run_args = ["kubeconform", "-strict", "-summary", "-schema-location", "default",
                    "-schema-location", "https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/"
                    "{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"]
        subprocess.run([*run_args, HERE / "ks.yaml", HERE / "probe.yaml", *sources[1:]], check=True)
    print(f"Verified four stages and {len(manifests)} rendered resources without a cluster.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("chart", type=Path, help="Pinned Supabase chart archive or extracted directory")
    parser.add_argument("--schemas", action="store_true", help="Fetch and verify public CRD schemas")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        verify(args.chart.resolve(), Path(tmp), args.schemas)
