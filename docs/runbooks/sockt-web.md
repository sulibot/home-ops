# Sockt web app (sockt.app)

Sockt builds the web client with Vite and serves it through a Cloudflare
assets Worker. Supabase supplies authentication, data and Edge Functions.

Use the [Sockt environment runbook](../../terraform/infra/live/services/sockt/README.md)
for local setup, live checks, saved plans, recovery and carrier prerequisites.
The Supabase project named `sockt-stage-a` serves **production**.

## The split

| Thing | Owned by | Where |
|---|---|---|
| Site files | sulibot/todo | `web/` (assembled into `_site/` by `npm run build:site`) |
| Worker `sockt-web` (assets only, no script) | Wrangler | `wrangler.jsonc` in sulibot/todo |
| DNS records, Worker routes (sockt.app, www.sockt.app), Email Routing for privacy@sockt.app | Terragrunt | `terraform/infra/live/services/cloudflare-sockt-app` |
| Supabase auth settings (site URL, redirects, sign-up, Google, Microsoft, the emailed sign-in code through Resend) | Terragrunt | `terraform/infra/live/services/supabase-sockt` |
| Supabase project `sockt-stage-a` (ref `nagkxuryksmcdugwfsdh`, us-west-2, SOCKT org) | Supabase connector / dashboard | not Terraform-owned |
| Schema, RLS, `/sockt` and related Edge Functions | sulibot/todo | `supabase/migrations/`, `supabase/functions/`; the function deploys from GitHub Actions |
| studio.sockt.app short link | Terragrunt | `terraform/infra/live/services/cloudflare-studio-redirect` |

## First launch, in order

1. Deploy the Worker, so the route has a script to point at. From a clean
   checkout of a committed sulibot/todo revision:

   ```bash
   npm run build:site
   npx wrangler@4 deploy
   ```

   As with Podium, the sops Cloudflare token cannot upload Worker scripts, so
   this uses the owner's `npx wrangler login` session; run it without
   `CLOUDFLARE_API_TOKEN` in the environment. Wrangler also publishes it at
   `https://sockt-web.sulibot.workers.dev`.

2. Route sockt.app to it:

   ```bash
   cd terraform/infra/live/services/cloudflare-sockt-app && terragrunt apply
   ```

   If the plan says an apex or www record already exists, add an import block
   for it in the unit instead of deleting it.

3. Point Supabase sign-in at it:

   ```bash
   cd terraform/infra/live/services/sockt
   python3 auth.py plan prod
   # Review the scoped plan and confirm the target before applying.
   python3 auth.py apply prod
   ```

4. Check: `https://sockt.app/` returns the app, and "Continue with Google"
   returns to `https://sockt.app/` signed in. Mail to privacy@sockt.app
   arrives at the forwarding address in `cloudflare-sockt-app`.

## Email to Sockt

Mail for `add-<token>@sockt.app` goes to the Email Worker `sockt-inbound`
(sulibot/todo `inbound/`), which posts it to the Supabase function `inbound`.

1. Deploy the Worker and give it the shared secret (the same value as the
   Supabase function secret `INBOUND_SECRET`; keep it in 1Password):

   ```bash
   cd inbound && npm install && npx wrangler@4 deploy
   npx wrangler@4 secret put INBOUND_SECRET
   ```

2. Set `inbound_live = true` in `cloudflare-sockt-app` and `terragrunt apply`.
   The catch-all then hands every address without its own rule to the Worker;
   privacy@ keeps its forward.

3. Check: from your sign-in address, send a mail to the address Settings shows.
   It lands in the Inbox. Mail from any other address bounces.

## Microsoft sign-in

The Entra client ID lives in `supabase-sockt`. Rotate its secret in SOPS
under `sockt_microsoft_client_secret`, coordinate with the calendar function,
then use step 3. Verify the callback with a test account.

## Later deploys

Use the application release workflows in sulibot/todo for production web,
migrations and functions. Review Cloudflare route changes separately.
For auth changes follow step 3. Backfill staging with the verified revision.

## Rollback

`npx wrangler@4 deployments list` and `npx wrangler@4 rollback` with
`--name sockt-web`. Removing the routes (destroying `cloudflare-sockt-app`)
takes the site offline without touching Supabase.
