"""Mutate local staging manifests to ensure unsafe changes fail closed."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from verify import (HERE, STAGES, load, verify_chart, verify_container, verify_defaults,
                    verify_helm, verify_migration, verify_policies,
                    verify_resource, verify_route, verify_service, verify_stages)


class StagingChecks(unittest.TestCase):
    probes = {("sockt-mailpit", 1025), ("sockt-web", 8080),
              ("supabase-functions", 8000), ("supabase-kong", 8000)}

    def setUp(self):
        self.objects = load((HERE / "boundary/policies.yaml").read_text())
        self.policies = {obj["metadata"]["name"]: obj for obj in self.objects}

    def test_baseline(self):
        verify_policies(self.objects, self.probes)

    def test_namespace_wide_peer(self):
        self.policies["sockt-local"]["spec"]["ingress"][0]["from"] = [{"podSelector": {}}]
        with self.assertRaisesRegex(SystemExit, "local ingress"):
            verify_policies(self.objects, self.probes)

    def test_additional_mail_peer(self):
        self.policies["mail-sink"]["spec"]["ingress"][0]["from"].append({"namespaceSelector": {}})
        with self.assertRaisesRegex(SystemExit, "SMTP"):
            verify_policies(self.objects, self.probes)

    def test_new_allow_policy(self):
        extra = deepcopy(self.policies["sockt-local"])
        extra["metadata"]["name"] = "another-ingress"
        extra["spec"]["ingress"] = [{}]
        with self.assertRaisesRegex(SystemExit, "policy set"):
            verify_policies([*self.objects, extra], self.probes)

    def test_world_access(self):
        self.policies["gateway"]["spec"]["ingress"][0]["fromEntities"] = ["world"]
        with self.assertRaisesRegex(SystemExit, "gateway"):
            verify_policies(self.objects, self.probes)

    def test_gateway_selector(self):
        del self.policies["gateway"]["spec"]["endpointSelector"]["matchExpressions"]
        with self.assertRaisesRegex(SystemExit, "gateway"):
            verify_policies(self.objects, self.probes)

    def test_gateway_port(self):
        ports = self.policies["gateway"]["spec"]["ingress"][0]["toPorts"][0]["ports"]
        ports.append({"port": "5432", "protocol": "TCP"})
        with self.assertRaisesRegex(SystemExit, "gateway"):
            verify_policies(self.objects, self.probes)

    def test_remote_node_probe(self):
        self.policies["probes"]["specs"][0]["ingress"][0]["fromEntities"].append("remote-node")
        with self.assertRaisesRegex(SystemExit, "Kubelet"):
            verify_policies(self.objects, self.probes)

    def test_new_uncovered_probe(self):
        with self.assertRaisesRegex(SystemExit, "Kubelet"):
            verify_policies(self.objects, self.probes | {("supabase-rest", 3000)})

    def test_bounded_retry(self):
        job = load((HERE / "migrate/job.yaml").read_text())[0]["spec"]
        verify_migration(job)
        for limit in (0, 9):
            with self.subTest(limit=limit), self.assertRaisesRegex(SystemExit, "retry"):
                verify_migration({**job, "backoffLimit": limit})


class ExposureChecks(unittest.TestCase):
    def setUp(self):
        self.route = load((HERE / "app/httproute.yaml").read_text())[0]["spec"]
        self.web = load((HERE / "app/web.yaml").read_text())[1]["spec"]

    def test_private_route(self):
        verify_route(self.route)
        verify_service("sockt-web", self.web)

    def test_other_gateway_resources(self):
        for kind in ("Gateway", "GRPCRoute", "TLSRoute", "TCPRoute", "Ingress", "RoleBinding"):
            with self.subTest(kind=kind), self.assertRaisesRegex(SystemExit, "resource kind"):
                verify_resource({"apiVersion": "gateway.networking.k8s.io/v1", "kind": kind,
                                 "metadata": {"name": "escape", "namespace": "sockt-staging"}})

    def test_backend_redirect(self):
        for index in (0, 1):
            for change in ({"namespace": "default"}, {"port": 5432}, {"name": "sockt-supabase-db"}):
                route = deepcopy(self.route)
                route["rules"][index]["backendRefs"][0].update(change)
                with self.subTest(index=index, change=change), self.assertRaisesRegex(SystemExit, "backend"):
                    verify_route(route)

    def test_extra_path(self):
        self.route["rules"][0]["matches"].append({"path": {"type": "PathPrefix", "value": "/"}})
        with self.assertRaisesRegex(SystemExit, "route"):
            verify_route(self.route)

    def test_service_exposure(self):
        for change in ({"externalIPs": ["192.0.2.1"]}, {"type": "LoadBalancer"},
                       {"type": "NodePort"}, {"selector": {}}, {"ports": [{"port": 5432}]}):
            with self.subTest(change=change), self.assertRaisesRegex(SystemExit, "Service"):
                verify_service("sockt-web", {**self.web, **change})


class HelmChecks(unittest.TestCase):
    def setUp(self):
        repository, release = load((HERE / "data/supabase.yaml").read_text())
        self.repository = repository["spec"]
        self.release = release["spec"]

    def test_baseline(self):
        verify_helm(self.release, self.repository)

    def test_chart_source(self):
        self.repository["url"] = "https://example.invalid"
        with self.assertRaisesRegex(SystemExit, "identity"):
            verify_helm(self.release, self.repository)

    def test_chart_name(self):
        self.release["chart"]["spec"]["chart"] = "another"
        with self.assertRaisesRegex(SystemExit, "identity"):
            verify_helm(self.release, self.repository)

    def test_unverified_values(self):
        self.release["valuesFrom"] = [{"kind": "Secret", "name": "override"}]
        with self.assertRaisesRegex(SystemExit, "inputs"):
            verify_helm(self.release, self.repository)

    def test_additional_renderer(self):
        self.release["postRenderers"].append({"kustomize": {"patches": []}})
        with self.assertRaisesRegex(SystemExit, "post-renderers"):
            verify_helm(self.release, self.repository)

    def test_changed_chart_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "supabase-0.8.0.tgz"
            archive.write_bytes(b"unexpected")
            for path in (archive, Path(directory)):
                with self.subTest(path=path), self.assertRaisesRegex(SystemExit, "Unexpected Supabase"):
                    verify_chart(path)

    def test_limit_range(self):
        limits = next(o["spec"] for o in load((HERE / "boundary/namespace.yaml").read_text())
                      if o["kind"] == "LimitRange")
        verify_defaults(limits)
        del limits["limits"][0]["defaultRequest"]["cpu"]
        with self.assertRaisesRegex(SystemExit, "LimitRange"):
            verify_defaults(limits)

    def test_unsafe_runtime(self):
        pod = load((HERE / "migrate/job.yaml").read_text())[0]["spec"]["template"]["spec"]
        container = pod["containers"][0]
        verify_container(pod, container)
        container["securityContext"]["readOnlyRootFilesystem"] = False
        with self.assertRaisesRegex(SystemExit, "Unsafe"):
            verify_container(pod, container)

    def test_chart_environment(self):
        with self.assertRaisesRegex(SystemExit, "environment"):
            verify_container({}, {"image": "postgres", "envFrom": [{"secretRef": {"name": "other"}}]})


class PromotionChecks(unittest.TestCase):
    def setUp(self):
        self.stages = {obj["metadata"]["name"]: obj["spec"] for obj in load((HERE / "ks.yaml").read_text())}
        self.job = load((HERE / "migrate/job.yaml").read_text())[0]["spec"]
        self.migrate = self.stages["sockt-staging-migrate"]
        self.app = self.stages["sockt-staging-app"]

    def test_each_phase_in_order(self):
        # Exercise the same transitions regardless of the currently shipped phase.
        for stage in self.stages.values():
            stage["suspend"] = True
        verify_stages(self.stages)
        for phase in STAGES:
            if phase == "migrate":
                for stage in (self.migrate, self.app):
                    stage["images"][0]["digest"] = "sha256:" + "a" * 64
            self.stages["sockt-staging-" + phase]["suspend"] = False
            with self.subTest(phase=phase):
                verify_stages(self.stages)

    def test_bad_promotion_order(self):
        self.migrate["suspend"] = True
        self.app["suspend"] = False
        with self.assertRaisesRegex(SystemExit, "Suspended predecessor"):
            verify_stages(self.stages)

    def test_mismatched_image(self):
        self.app["images"][0]["digest"] = "sha256:" + "a" * 64
        self.migrate["images"][0]["digest"] = "sha256:" + "b" * 64
        with self.assertRaisesRegex(SystemExit, "pins differ"):
            verify_stages(self.stages)

    def test_unpinned_migration(self):
        for stage in self.stages.values():
            stage["suspend"] = False
        for stage in (self.migrate, self.app):
            stage["images"][0]["digest"] = "sha256:" + "0" * 64
        with self.assertRaisesRegex(SystemExit, "Unpromoted"):
            verify_stages(self.stages)

    def test_dependency_must_check_every_condition(self):
        gate = self.app["dependsOn"][0]
        original = gate["readyExpr"]
        for remove in ("(!has(dep.spec.suspend) || !dep.spec.suspend) && ",
                       "dep.spec.images[0].digest == self.spec.images[0].digest && ",
                       "dep.metadata.generation == dep.status.observedGeneration && ",
                       " && dep.status.conditions.exists(c, c.type == 'Ready' && c.status == 'True')"):
            self.assertIn(remove, original)
            gate["readyExpr"] = original.replace(remove, "")
            with self.subTest(remove=remove), self.assertRaisesRegex(SystemExit, "dependency gate"):
                verify_stages(self.stages)

    def test_job_retention_and_deadline(self):
        for change in ({"activeDeadlineSeconds": 1}, {"ttlSecondsAfterFinished": 10}):
            with self.subTest(change=change), self.assertRaisesRegex(SystemExit, "retention"):
                verify_migration({**self.job, **change})

    def test_restart_policy(self):
        self.job["template"]["spec"]["restartPolicy"] = "OnFailure"
        with self.assertRaisesRegex(SystemExit, "retry"):
            verify_migration(self.job)


if __name__ == "__main__":
    unittest.main()
