# Studio browser checks

On a qualifying push to `sulibot/onward`, the browser job in
`.github/workflows/browser-checks.yml` requests `onward-browser-runner`. GitHub
Actions Runner Controller (ARC) creates a pod on demand. The listener stays
online when the pool returns to zero. There is no workstation dependency.

The job uses Node, npm, Vite and Playwright to run the device build against
localhost. `PW_CHANNEL=chrome` selects the installed Google Chrome. The
image includes Chrome and fonts so the job uses the same network policy
as the standard Onward checks. Keep the runner pod free of service account
tokens, registry credentials and deployment secrets. The controller uses
its own copy of the existing GitHub App secret.

## Refresh the image

Build on a trusted machine. The recipe is outside the two Flux deployment
paths. Match the base digest in the standard Onward runner. For a Chrome
update, verify the new amd64 package version and SHA-256 against Google's
stable package index and update both arguments in the Dockerfile. Use
a new tag when rebuilding a release.

```sh
arc=kubernetes/apps/tier-2-applications/actions-runner-controller
recipe="$arc/images/studio-browser-runner"
image=zot.sulibot.com/studio-browser-runner
tag=2.338.2-chrome159.0.8154.112
docker buildx build --platform linux/amd64 --provenance=false --sbom=false \
  --push -t "$image:$tag" "$recipe"
crane digest "$image:$tag"
```

Verify the published image from a worker. Check that the runner starts
as UID 1001, `/home/runner/run.sh` is executable and headless Chrome can
render a local page. Pin the tag **and** registry digest in
`runners/browser-base/helmrelease.yaml` before merging. Keep the previous
digest in the registry for rollback. A change to an upstream tag alone will
not update the deployed browser.

## Check operation

```sh
kubectl -n actions-runner-system get externalsecret,helmrelease,autoscalingrunnerset
kubectl -n actions-runner-system get pods -l actions.github.com/scale-set-name=onward-browser-runner
kubectl get ciliumclusterwidenetworkpolicy actions-runner-jobs-onward
gh run list -R sulibot/onward --workflow browser-checks.yml --event push --limit 5
```

Confirm that the push run for the expected commit passed the browser job.
Inspect the jobs via `gh api repos/sulibot/onward/actions/runs/RUN_ID/jobs`.
The browser job must report an ephemeral runner named
`onward-browser-runner-runner-…`. After the job only the listener should
remain. A ready listener alone does not prove Chrome works.

For a queued job, check the label, listener and scale set. For a pending
pod, check worker requests, the verification quota and volume events.
For image pull failures, verify the exact digest and worker pull access.
To roll back an update, restore the last working image pin in Git. For
first-install rollback, remove the browser scale set before reverting the
policy and quota. Wait for candidate job pods to terminate first.

## New projects

Sockt (todo), Onward and Tablethread each have a separate repository-scoped
browser pool. For a new private Studio project, use one Chrome-capable pool
for both engineering and browser jobs. Run `node scripts/studio-runner.mjs sulibot/example`
in home-ops during enrollment. Use `--dedicated` only for an additional
browser pool. Ensure the runner GitHub App has access. Review and merge
the policy, quota and overlay together before the first product push.
Check available worker memory before increasing the quota. Never enroll
a public repository or run untrusted fork code on this pool.

Render the runners kustomization and check the repository, secret and
scale set names. To retire a project, drain the jobs, remove its overlay,
then remove its network selector and subtract one pod, one CPU and 2Gi
from the verification quota. Never install browser-base directly.

```sh
for repo in todo onward tablethread; do
  kubectl -n actions-runner-system get autoscalingrunnerset "$repo-browser-runner"
  gh run list -R "sulibot/$repo" --workflow browser-checks.yml --event push --limit 3
done
```
