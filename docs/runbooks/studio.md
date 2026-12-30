# Studio (studio.sulibot.com)

Studio is the owner's product dashboard: a Worker named `studio` with static
assets, deployed by the `studio` GitHub Actions workflow in sulibot/handbook.
The whole host is behind Cloudflare Access (the owner's email, 30-day session).
Tester walk pages (`/w/*`) and walk marks (`/api/walk/*`) are open to everyone;
the Worker checks the walk token itself.

## The split

| Thing | Owned by | Where |
|---|---|---|
| Worker `studio`, site files, API | sulibot/handbook | `studio/`, `.github/workflows/studio.yml` |
| Access apps, deploy token, GitHub Actions secrets and variables, custom domain | Terragrunt | `terraform/infra/live/services/cloudflare-studio` |
| studio.sockt.app short link (302 to studio.sulibot.com), sulibot.com redirect entrypoint | Terragrunt | `terraform/infra/live/services/cloudflare-studio-redirect` |

## One-time, by the owner

1. Create two fine-grained GitHub tokens (GitHub > Settings > Developer
   settings > Personal access tokens > Fine-grained tokens), and save each in
   1Password:
   - `github_handbook_actions_token`: repository sulibot/handbook only;
     Repository permissions: Secrets read and write, Variables read and write.
   - `studio_github_token`: repositories sulibot/handbook, sulibot/todo,
     sulibot/onward, sulibot/tablethread; Repository permissions: Contents read
     and write, Pull requests read and write, Metadata read. Also Actions read
     and write on sulibot/handbook (for `repository_dispatch`).
   Then create a GitHub OAuth App for sign-in (GitHub > Settings > Developer
   settings > OAuth Apps > New): name "Studio", homepage
   https://studio.sulibot.com, callback
   https://sulibot.cloudflareaccess.com/cdn-cgi/access/callback. Save its
   client id and a new client secret in 1Password as
   `studio_github_oauth_client_id` and `studio_github_oauth_client_secret`.
2. Add all four to sops with the same key names: `sops
   terraform/infra/live/common/secrets.sops.yaml`.
3. Check the sops Cloudflare token can do what the header of
   `cloudflare-studio` lists (Access apps and policies, Workers Scripts, DNS,
   Workers Routes, and User > API Tokens: Edit), and that it can edit dynamic
   redirect rulesets on sulibot.com and sockt.app (`cloudflare-studio-redirect`).

## Order of operations

1. `cd terraform/infra/live/services/cloudflare-studio && terragrunt apply`
   with `studio_worker_exists = false`. Creates the Access apps, the deploy
   token and the GitHub secrets and variables.
2. In sulibot/handbook run the `studio` workflow once (Actions > studio > Run
   workflow). It builds the site and deploys the Worker `studio`, with its
   `GITHUB_TOKEN` secret.
3. `cd terraform/infra/live/services/cloudflare-studio-redirect && terragrunt
   apply`. Deletes the old studio.sulibot.com placeholder record and redirect and
   points studio.sockt.app at https://studio.sulibot.com. studio.sulibot.com is
   down until step 4.
4. Set `studio_worker_exists = true` in `cloudflare-studio` and apply again.
   Cloudflare creates the custom domain (and its DNS record).

## Check

- `curl -I https://studio.sulibot.com` answers a redirect to
  `sulibot.cloudflareaccess.com`.
- `https://studio.sulibot.com/w/<token>/` loads without signing in.
- Signed in as the owner, the site loads and a write (an owner action) works.
- `curl -I https://studio.sockt.app` answers 302 to `https://studio.sulibot.com`.

## Event-driven starts (added 2026-12-10)

Merges and Studio writes start Claude right away; see studio/CONTRACT.md
section 6 in sulibot/handbook. One time:

1. On claude.ai/code/routines open the scheduled task "Studio: start next
   step", Edit > Trigger + > API > Generate token. Save the token (shown once)
   in 1Password as "Studio start next step (API token)".
2. Edit the fine-grained token `github_handbook_actions_token` on GitHub: add
   repositories sulibot/todo, sulibot/onward, sulibot/tablethread and the
   Repository permission Webhooks: read and write. Its value does not change.
3. Add the API token to sops as `studio_fire_token`, then apply
   `cloudflare-studio`. It adds the /api/hook bypass, the push webhooks on the
   three product repos, and the handbook secrets STUDIO_WEBHOOK_SECRET and
   STUDIO_FIRE_TOKEN and variable STUDIO_FIRE_URL.
4. Run the handbook `studio` workflow once, so the Worker gets WEBHOOK_SECRET.

Check: each product repo's Settings > Webhooks shows a green ping to
`https://studio.sulibot.com/api/hook/github`; a merge in sulibot/todo starts a
`studio` run (event `repository_dispatch`) within a minute.

## Later

- Rotate the deploy token: taint `cloudflare_api_token.github_deploy`, apply.
- Rotate `studio_github_token`: update sops, apply `cloudflare-studio`, rerun
  the workflow (it sets the Worker's secret on every deploy).
- If the Access application is recreated its `aud` changes; applying
  `cloudflare-studio` updates the ACCESS_AUD variable, then rerun the workflow.

## Rollback

`npx wrangler@4 rollback --name studio`. Setting `studio_worker_exists = false`
removes the custom domain and takes the site offline.

## Browser results

Keep both push and workflow_run enabled on the signed Studio hook. Studio
filters completion events to the registered branch and browser workflow.
When a product is added, update product_repos here and studio/products.json
in Handbook. Check the hook delivery, the Studio build and the commit shown
under Evidence → Checks. Browser failures must refresh the view too.

## Automatic project creation

For new private projects use Handbook's Drive command, create.mjs. The three
original hooks remain Terraform-managed. Leave new projects out of product_repos.
The owner workstation runs scripts/studio-access.mjs against the immutable
GitHub repository ID. The GitHub App installation already covers new private
repos. A matching Helm release and running scale set confirm registration.

The check reads only the Studio token field with SOPS and verifies GitHub
access. The hook step reads the Studio state object in memory with gcloud
and derives an individual signing key from random_password.webhook and the
repository ID. Keep the state and credentials off runners and out of logs.
If that password rotates, rerun the hook step for each generated registration
from a trusted main checkout after the Worker receives the new key.

The only automatic infrastructure diff adds the generated runner overlay,
one runner reference, one network policy label and one quota slot. The
creator waits for the Flux workflow on the exact revision. If the policy,
main branch or PR changed, resolve the discrepancy and run Drive again.
A failed first Chrome job leaves the repository private and outside Studio.
Check the job logs and retry the failed job after fixing its cause.

To retire a project, remove its Handbook entry first, disable its signed
hook and remove its runner overlay, reference, policy label and quota slot
in a reviewed infrastructure PR. Preserve the project and research unless
the owner explicitly authorizes deletion.
Find generated registrations by githubId in Handbook's studio/products.json.
After rotation, verify a new delivery and dispatch a Studio build to refresh
any missed events. Existing Terraform-managed repositories are excluded from
the automatic hook command.
