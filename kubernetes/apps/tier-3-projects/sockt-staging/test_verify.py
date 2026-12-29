"""Mutate local policy and Job manifests to ensure unsafe changes fail closed."""
from copy import deepcopy
import unittest

from verify import HERE, load, verify_migration, verify_policies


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


if __name__ == "__main__":
    unittest.main()
