# Sockt web app (app.sockt.app)

Sockt is a planner made by Sulibot. The web app is static files (HTML, CSS and
ES modules, no build step) that sign in with Supabase and sync through one Edge
Function. It is hosted the same way as onward.jobs and Podium.

## The split

| Thing | Owned by | Where |
|---|---|---|
| Site files | sulibot/todo | `app/`, `src/`, `client/` (assembled into `_site/` by `npm run build:site`) |
| Worker `sockt-web` (assets only, no script) | Wrangler | `wrangler.jsonc` in sulibot/todo |
| DNS records, Worker routes (app.sockt.app; sockt.app and www.sockt.app forward to it), Email Routing for privacy@sockt.app | Terragrunt | `terraform/infra/live/services/cloudflare-sockt-app` |
| Supabase auth settings (site URL, redirects, sign-up, Google, the emailed sign-in code through Resend) | Terragrunt | `terraform/infra/live/services/supabase-sockt` |
| Supabase project `sockt-stage-a` (ref `nagkxuryksmcdugwfsdh`, us-west-2, SOCKT org) | Supabase connector / dashboard | not Terraform-owned |
| Schema, RLS, the `/commands` Edge Function | sulibot/todo | `supabase/migrations/`, `supabase/functions/`; the function deploys from GitHub Actions |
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
   cd terraform/infra/live/services/supabase-sockt && terragrunt apply
   ```

4. Check: `https://app.sockt.app/` returns the app (`https://sockt.app/` forwards to it), and "Continue with Google"
   returns to `https://app.sockt.app/` signed in. Mail to privacy@sockt.app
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

Once the Entra app "Sockt" exists: put its client id in `supabase-sockt`
(`microsoft_client_id`), its secret in sops as `sockt_microsoft_client_secret`,
and apply `supabase-sockt`.

## Later deploys

The site: repeat step 1. The units: `terragrunt apply` in the unit after a
change. The Edge Function deploys itself from sulibot/todo on push.

## Rollback

`npx wrangler@4 deployments list` and `npx wrangler@4 rollback` with
`--name sockt-web`. Removing the routes (destroying `cloudflare-sockt-app`)
takes the site offline without touching Supabase.
