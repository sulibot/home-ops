# Sockt local staging

The four Flux resources start suspended. A zero digest cannot start the application.
Use this installation only after the production release and its independent reviews
pass. The local baseline keeps cron, Edge, auth, storage, realtime and test mail
inside `sockt-staging`. It has its own Supabase installation and retained volumes.
Use synthetic users and data only.

The internal gateway serves `https://sockt-staging.sulibot.com` over TLS. The
`sulibot-wildcard-https` listener sends five API prefixes to Kong and the remaining
requests to the SPA. Keep DNS on the internal gateway. The web pod and the mail
sink have no outgoing network access. Other staging pods can resolve cluster DNS
and contact the listed local ports. Public registration is disabled. The browser
must use a separate profile and an allowlist restricted to the staging origin.

## Verify before promotion

Use the Flux CLI, Helm, Kustomize, Python 3 with PyYAML and optionally kubeconform.
Run from this directory. Supply an extracted local chart to keep validation offline.
The optional `--schemas` flag fetches Kubernetes and custom resource schemas.

```sh
chart_dir=$(mktemp -d)
helm pull supabase --version 0.8.0 --repo https://supabase-community.github.io/supabase-kubernetes --untar --untardir "$chart_dir"
python3 -B test_verify.py
python3 verify.py "$chart_dir/supabase" --schemas
```

The verifier renders the four stages and Helm post-render patches. It checks secret
references with dummy values, application image equality, route and network policy
boundaries, the Edge Service and every container's digest. It rejects any
additional ingress peers, wider selectors, gateway ports or extra policies. It compares each
rendered HTTP, TCP or gRPC health check to the local kubelet policy. PostgreSQL
uses an in-container check. Only Kong, web, Edge and Mailpit need a network
probe with these chart values. The verifier also checks that Kong uses the
generated staging JWTs for its consumers. The chart's optional asymmetric
credentials are empty. No vault or cluster access is needed for this check.

## Activate in order

1. Confirm the reviewed production release is healthy. Build the separate staging
   artifact from its exact commit on the local runner. Check the provenance and
   digest of `zot.sulibot.com/sockt-staging`. Never promote a mutable tag.
   Confirm the cluster supports the Flux dependency check with
   `kubectl explain kustomization.spec.dependsOn.readyExpr --api-version=kustomize.toolkit.fluxcd.io/v1`.
   Rehearse a failed migration in an isolated disposable installation and check
   that the app stays blocked. Rehearse two successful runs as `postgres` on the
   exact pinned Supabase Postgres image before the retained database is used.
2. Run `python3 create-secret.py --create` once with 1Password CLI access to
   `Kubernetes`. It refuses to overwrite an existing `sockt-staging` item. It
   pipes only generated fields into the vault. Record a renewal date before the
   one-year expiry of the two staging JWTs. Keep signing, database and encryption
   credentials stable across upgrades. Changing a stored password alone does
   not update the database on the retained volume. When renewing JWTs with
   the same signing key, wait for ExternalSecret reconciliation and restart
   Kong, storage, web and Edge so their environment variables refresh.
3. Change only `sockt-staging-boundary` to `suspend: false` in `ks.yaml` and
   reconcile that GitOps change. Verify the namespace, quota, policies and the
   Ready condition on the ExternalSecret. Check the Kubernetes context and run
   the disposable control below. It sends no HTTP requests. Inspect Cilium's
   policy verdict to distinguish a denied connection from a network fault.

   ```sh
   pod=$(kubectl create -f probe.yaml -o name)
   kubectl -n sockt-staging wait "$pod" --for=jsonpath='{.status.phase}'=Succeeded --timeout=100s
   kubectl -n sockt-staging logs "$pod"
   kubectl -n sockt-staging delete "$pod"
   ```

4. After the policy check, release `sockt-staging-data`. Verify the HelmRelease
   and the three retained claims. Check the database, auth, local mail sink and
   Kong. Verify that a GET of `/rest/v1/` through Kong with the staging anon key
   passes key authentication and that the same request without a key fails.
   Do not print headers. The Edge service has no endpoint until the app is released.
5. Replace both zero digests with the identical reviewed `sha256:…` in `ks.yaml`
   and unsuspend `sockt-staging-migrate`. Re-run verification before merging.
   Require a successful Job, a matching migration count and the four expected
   local cron jobs. The Job retries twice within a 15-minute deadline. Rehearse
   a delayed database startup in an isolated test and confirm a retry succeeds
   without duplicate migrations. A failed Job stays available for diagnosis.
   Use a corrected image digest to replace it after investigating the cause.
6. Unsuspend `sockt-staging-app`. Its dependency checks the exact migration
   image, observed generation and Ready condition. Confirm both Deployments roll
   out and the private route has Accepted and ResolvedRefs conditions. Verify
   `/healthz`, `/functions/v1/healthz`, the web release ID, browser CSP, denied
   signup and lack of outbound provider traffic. Test cold boot and warm restart.
   Check Cilium verdicts for denied connections to a controlled external test
   destination and another namespace from web, Edge and database pods. Verify
   that local cron reaches Edge over IPv4 and a synthetic tick is accepted.
   For later releases, update both digests together. Schema changes must support
   the prior application until the rollout finishes.

## Synthetic login and recovery

Have a cluster operator create a confirmed fictional `@example.invalid` user with
the local Auth admin API from inside the Edge pod. Use the pod's existing service
role only in that process. Never put a service key in the browser. For a test
login, use the local admin generate-link endpoint with type `magiclink`, then
exchange the returned hashed token through `/auth/v1/verify` as `type=email` with
the staging anon key. In the isolated browser test harness, keep that fixture's
short-lived session in memory and initialize only the staging origin's
`sb-sockt-staging-auth-token` local storage entry before opening the app. Do not
record tokens, links or browser storage in logs or traces. The normal OAuth
buttons require real providers and remain unavailable in this environment.
Inspect test mail only through an authorized loopback port-forward to
`deployment/sockt-mailpit` on port 8025.

Exercise a synthetic shift, quick acceptance, expiration, opt-out and an unrelated
reminder. Check that every callback stays local. Verify a snapshot restore into
a second quarantined instance and compare decisions, open offers and receipts
with all automation disabled. Keep staging workers and Temporal credentials in
their separate private configuration. Allow access only for an independently
verified staging namespace and staging worker identity. These manifests have no
Temporal credentials, cloud egress or production data.

Suspending Flux pauses reconciliation only. To halt traffic, remove the private
route and scale down the runtime through GitOps. Stop the staging cron jobs and
drain any workers separately. Keep the default deny policy and retained volumes.
For rollback, verify the previous schema remains compatible and use a reviewed
forward repair if necessary. The migration ledger rejects a missing or altered
migration. Never restore over another project.
