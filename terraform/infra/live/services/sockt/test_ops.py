"""Offline contract tests. No kubeconfig, provider credentials or cloud writes."""
from copy import deepcopy
import json
import os
import unittest
from unittest.mock import patch, Mock
from uuid import UUID

import auth
import ops
import sms

NS = "sockt-staging.example"


class Deployment(unittest.TestCase):
    def setUp(self):
        self.worker = dict(name="observer", image=ops.IMAGE + "a" * 64, env=[
            dict(name="SOCKT_ENV", value="staging"), dict(name="TEMPORAL_NAMESPACE", value=NS),
            dict(name="TEMPORAL_ADDRESS", value=NS + ".tmprl.cloud:7233"),
            dict(name="TEMPORAL_API_KEY", valueFrom={"secretKeyRef": {"key": "apiKey", "name": "observer"}})])
        self.obj = dict(metadata=dict(generation=3),
                        spec=dict(replicas=2, template=dict(spec=dict(containers=[self.worker]))),
                        status=dict(observedGeneration=3, readyReplicas=2, replicas=2,
                                    updatedReplicas=2, availableReplicas=2))

    def test_staging_isolation(self):
        worker = self.worker
        worker.update(name="functions", image="zot.sulibot.com/sockt-staging@sha256:" + "1"*64, env=[
            dict(name="SOCKT_ENV", value="staging"),
            dict(name="SUPABASE_URL", value="http://sockt-supabase-kong:8000"),
            dict(name="SUPABASE_ANON_KEY", valueFrom={"secretKeyRef": {"name": "sockt-supabase", "key": "anonKey"}}),
            dict(name="SUPABASE_SERVICE_ROLE_KEY", valueFrom={"secretKeyRef": {"name": "sockt-supabase", "key": "serviceKey"}})])
        ops.staging_app(self.obj, "functions")
        worker["env"].append(dict(name="BIRD_API_KEY", value="unexpected"))
        self.assertRaises(SystemExit, ops.staging_app, self.obj, "functions")
        worker["env"].pop()
        worker["env"][1]["value"] = "https://production.example"
        self.assertRaises(SystemExit, ops.staging_app, self.obj, "functions")

    def test_observer(self):
        self.assertEqual(ops.observer(self.obj, "staging"), NS)
        self.assertRaises(SystemExit, ops.observer, self.obj, "production")
        self.obj["status"]["availableReplicas"] = 1
        self.assertRaises(SystemExit, ops.observer, self.obj, "staging")

    def test_image_and_credentials(self):
        self.worker["image"] = "observer:latest"
        self.assertRaises(SystemExit, ops.observer, self.obj, "staging")
        self.worker["image"] = ops.IMAGE + "b" * 64
        self.worker["env"][-1]["valueFrom"]["secretKeyRef"]["name"] = "another-key"
        self.assertRaises(SystemExit, ops.observer, self.obj, "staging")

    @patch("ops.run_json", return_value={"metadata": {"uid": "wrong"}})
    def test_wrong_cluster(self, get):
        self.assertRaises(SystemExit, ops.verify, "prod")
        self.assertEqual(get.call_count, 1)

    @patch.dict(os.environ, {"BIRD_API_KEY": "unused"}, clear=True)
    def test_environment_overrides(self):
        self.assertNotIn("BIRD_API_KEY", ops.clean_env())
        os.environ["TF_CLI_ARGS_plan"] = "-destroy"
        self.assertRaises(SystemExit, ops.clean_env)


class Plans(unittest.TestCase):
    def setUp(self):
        before = dict(name="sockt-staging", id=NS, retention_days=7, api_key_auth=True)
        after = dict(before, namespace_lifecycle={"enable_delete_protection": True})
        self.change = dict(actions=["update"], before=before, after=after, importing={"id": NS})
        self.plan = dict(variables={"target": {"value": "staging"}, "namespace_id": {"value": NS}},
                         resource_changes=[dict(address=ops.ADDRESS, mode="managed", change=self.change)])

    def test_adopt_then_noop(self):
        ops.check_plan(self.plan, "staging", NS)
        self.change.pop("importing")
        self.change.update(actions=["no-op"], before=deepcopy(self.change["after"]))
        ops.check_plan(self.plan, "staging", NS)

    def test_wrong_environment_or_import(self):
        self.assertRaises(SystemExit, ops.check_plan, self.plan, "production", NS)
        self.change["importing"]["id"] = "sockt-staging.other"
        self.assertRaises(SystemExit, ops.check_plan, self.plan, "staging", NS)

    def test_replace_and_drift(self):
        for actions in [["create"], ["delete"], ["delete", "create"], ["create", "delete"]]:
            self.change.update(actions=actions)
            self.assertRaises(SystemExit, ops.check_plan, self.plan, "staging", NS)
        self.change.update(actions=["update"])
        for key, value in [("retention_days", 5), ("regions", ["elsewhere"]), ("api_key_auth", False),
                           ("new_field", "surprise"), ("namespace_lifecycle", {"enable_delete_protection": False})]:
            plan = deepcopy(self.plan)
            plan["resource_changes"][0]["change"]["after"][key] = value
            self.assertRaises(SystemExit, ops.check_plan, plan, "staging", NS)

    @patch("ops.verify", return_value=NS)
    @patch.dict(os.environ, {"SOCKT_NAMESPACE_ID": NS})
    def test_no_overrides(self, verify):
        self.assertRaises(SystemExit, ops.gate, "staging", "destroy", [])
        self.assertRaises(SystemExit, ops.gate, "staging", "apply", ["apply", "-auto-approve"])

    @patch("ops.time.time", return_value=2000)
    def test_expired(self, now):
        plan = Mock()
        plan.stat.return_value.st_mtime = 0
        self.assertRaises(SystemExit, ops.inspect_plan, "staging", NS, plan)

    def test_settings(self):
        self.plan["resource_changes"][0]["address"] = "supabase_settings.sockt"
        self.change.update(before=dict(project_ref=auth.PROJECT), after=dict(project_ref=auth.PROJECT,
            auth=json.dumps(dict(site_url="https://sockt.app", external_azure_enabled=True,
                                 external_google_enabled=True, external_email_enabled=True))))
        auth.check(self.plan)
        self.change["after"]["project_ref"] = "other"
        self.assertRaises(SystemExit, auth.check, self.plan)


class Carrier(unittest.TestCase):
    number = "+18005550100"

    @patch.dict(os.environ, {"SOCKT_BIRD_SENDER_ID": "snd_1", "BIRD_API_KEY": "bk_us1_test"})
    @patch("sms.get")
    def test_bird(self, get):
        sender = dict(id="snd_1", sender=self.number, number_id="nda_1", status="active",
                      destinations={"active": ["US"]})
        item = dict(id="nda_1", number=self.number, ownership=dict(satisfied=True), status="active")
        us = dict(country_code="US", program="tfn", status="approved", destination_enabled=True)
        get.side_effect = [sender, item, [us]]
        sms.bird(self.number)
        get.side_effect = [sender, item, [dict(us, status="pending")]]
        self.assertRaises(SystemExit, sms.bird, self.number)
        get.side_effect = [sender, dict(item, ownership={"satisfied": False})]
        self.assertRaises(SystemExit, sms.bird, self.number)

    @patch.dict(os.environ, {"SOCKT_TELNYX_REQUEST_ID": str(UUID(int=1)), "TELNYX_API_KEY": "test"})
    @patch("sms.get")
    def test_telnyx(self, get):
        get.return_value = dict(id=str(UUID(int=1)), phoneNumbers=[dict(phoneNumber=self.number)],
                                verificationStatus="Verified")
        sms.telnyx(self.number)
        self.assertRaises(SystemExit, sms.telnyx, "+18005550101")
        get.return_value["verificationStatus"] = "Rejected"
        self.assertRaises(SystemExit, sms.telnyx, self.number)

    @patch("sms.get")
    @patch("sys.argv", ["sms.py", "staging", "bird"])
    def test_nonproduction(self, get):
        self.assertRaises(SystemExit, sms.main)
        get.assert_not_called()
