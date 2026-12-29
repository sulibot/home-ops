# Sockt environments

Run the commands below from `terraform/infra/live/services/sockt`. Use a clean
checkout of the reviewed revision, OpenTofu 1.10.9, Terragrunt 0.93.8 and
Python 3.9 or newer. Run `./validate.sh` first. It downloads locked providers,
validates the modules, exercises a disposable local dev deployment twice and
tests the saved-plan hooks with a local empty module. CI needs no live credentials.

| Target | Supabase and app owner | Temporal | SMS |
| --- | --- | --- | --- |
| dev | Local CLI, blank database and mail sink | Local test namespace | Disabled |
| staging | [Flux](../../../../../kubernetes/apps/tier-3-projects/sockt-staging) on sol, synthetic data only | Existing staging namespace | No carrier secrets |
| prod | [Web release](../../../../../docs/runbooks/sockt-web.md), hosted Supabase, existing [auth unit](../supabase-sockt) | Existing production namespace | Separate read-only checks per carrier |

**Production is the hosted project named sockt-stage-a.** Never point a staging
release at it. Keep the existing auth state path and DNS unit. Do not create a
second hosted project or import a phone number into these units.

## Dev

```sh
(cd dev && export TG_TF_PATH="$(command -v tofu)" &&
  terragrunt init -lockfile=readonly && terragrunt plan && terragrunt apply)
supabase --workdir dev/.runtime start
# Separate terminal with the Temporal CLI
temporal server start-dev --ip 127.0.0.1 --port 17233 --headless
```

The apply writes local config only. Use a private Docker host and restrict
published ports to loopback. Keep the database empty or use a reviewed
synthetic fixture. Migrations and seed are off because production SQL can
reference external services. Stop with `supabase --workdir dev/.runtime stop`
and stop the dev server. To run the observer, build the reviewed
`sulibot/todo/services/coordination` package using its lockfile and run
`env -i PATH="$PATH" node --env-file="$PWD/dev/.runtime/observer.env" "$COORDINATION/worker.mjs"`
with COORDINATION set to the package's absolute path. Keep local state and
generated files private. Do not source a production env file.

## Check and deploy

1. Run `python3 ops.py verify prod` or `python3 ops.py verify staging` with
   read access to the sol cluster. Check the kube-system UID, two available
   observer replicas, target, digest, endpoint, secret references and
   ExternalSecret health. Production also checks the public release metadata.
   Staging checks all four Flux phases, the Helm release, identical web and
   functions digests and isolated app configuration. A rebuilt cluster or
   intentional worker manifest change requires a reviewed guard update.
2. For namespace adoption only, inject a short-lived, least-privilege
   Temporal **management** credential as TEMPORAL_CLOUD_API_KEY into the
   command environment. Use distinct scopes per environment. Worker credentials
   stay in their own 1Password items. Use GCS impersonation from root.hcl.
   Run `python3 ops.py plan prod`. Verify the exact namespace from the
   deployment. The only permitted outcome is import or retention of that
   namespace with delete protection enabled. Region, retention and existing
   policies must stay unchanged. Review the saved plan locally. Run
   `python3 ops.py apply prod` and type the target to confirm. Re-plan for
   zero drift. Repeat with staging only after production verification.
   A missing namespace stops deployment. Never use a bulk apply or destroy.
3. For **production auth changes only**, use `python3 auth.py plan prod`.
   This reads five named SOPS entries. Only four app settings go to the
   sensitive variable. The operator token uses SUPABASE_ACCESS_TOKEN.
   Review the auth diff in Git alongside the redacted plan. Stop if changes
   are unexpected. Apply with `python3 auth.py apply prod`, then check
   Google, Microsoft and email sign-in with test accounts and re-plan.
   Keep the legacy SOPS provider locked until the old data source leaves
   state. Previous state versions may contain the entire shared secrets file.
4. App releases, migrations and worker deployments remain in
   [sulibot/todo](https://github.com/sulibot/todo). Use the
   [observer release and synthetic probe](https://github.com/sulibot/todo/blob/main/services/coordination/README.md)
   to verify the published digest, two pollers, seven snapshots and zero
   activities. The readiness checks above cannot establish Cloud connectivity.
   Production goes first. Match the live release revision with the approved
   commit and [backfill staging](https://github.com/sulibot/todo/blob/main/scripts/staging/README.md)
   from that commit. The planning release must preserve the SQL dispatcher
   as sole owner. The observer receives no household data or messaging keys.
   No Terragrunt command promotes app images or switches on care delivery.

## Registration checks

Use a scoped credential in a private process environment for one command at
a time. Supply the expected toll-free number in E.164 format and the named
IDs from the carrier console. No number or account IDs belong in the repo.

| Command | Inputs | Checks |
| --- | --- | --- |
| `python3 sms.py prod bird` | BIRD_API_KEY (regional workspace key), SOCKT_BIRD_NUMBER, SOCKT_BIRD_SENDER_ID | [Ownership](https://bird.com/docs/guides/numbers/ownership-paperwork), active sender, US destination and [toll-free registration](https://bird.com/docs/guides/sms/sender-registration-api) |
| `python3 sms.py prod telnyx` | TELNYX_API_KEY, SOCKT_TELNYX_NUMBER, SOCKT_TELNYX_REQUEST_ID | [Verification](https://developers.telnyx.com/api-reference/verification-requests/get-verification-request) matches that number and is Verified |

Nonzero means stop the corresponding SMS rollout. Check the provider
dashboard for details. These GETs never send, purchase, file paperwork or
enable traffic. Verify routing, opt-outs and consent separately before a
live test. A carrier outage should not block an unrelated planner release.

## Recovery and drift

- Use one operator per state. GCS locks and version history cover distinct
  `live/services/sockt/{prod,staging}` prefixes and `live/services/supabase-sockt`.
  Scope IAM to the intended state and protect old versions. Treat plans and
  state as secrets. Never upload them to CI. Discard abandoned plans from
  .runtime. Apply accepts a saved plan for 30 minutes, then requires re-planning.
- On a timeout, stop and reconcile the remote resource, lock owner and state
  generation. Re-run verify and plan before retrying. If state is lost,
  freeze writers, recover the matching GCS object generation under review,
  then require a clean plan. Never force unlock a live writer or recreate the
  namespace to fix drift.
- Revert configuration in Git and make a fresh plan. Roll back worker images
  to the last replay-compatible digest. Stop probes on unexpected activity.
  Keep deletion protection. If state access is suspected, audit GCS reads and
  rotate all exposed credentials, including historical shared entries.
