include "root" {
  path = find_in_parent_folders("root.hcl")
}

# Sockt, the planner web app, at https://app.sockt.app. sockt.app and
# www.sockt.app are served by the same Worker, which forwards them to
# app.sockt.app (same path and query) until a landing page takes the apex
# (moved 2026-12-17). Calendar sign-ins still come back to
# sockt.app/google-linked and /microsoft-linked (the addresses registered with
# Google and Microsoft) and are forwarded on, so keep the apex routed here.
#
# Same split as onward.jobs and Podium (services/cloudflare-onward-jobs,
# services/cloudflare-sulibot-review): this unit owns the public DNS records and
# the Worker routes; the site itself is a static, assets-only Worker named
# `sockt-web`, deployed with Wrangler from the sulibot/todo repo (its
# wrangler.jsonc). The Worker must exist before this applies, because Cloudflare
# refuses a route to a missing script.
#
# No Cloudflare Access: Sockt is a public product and its own Supabase sign-in
# is the gate (services/supabase-sockt).
#
# studio.sockt.app stays with services/cloudflare-studio-redirect, which also
# owns the zone's dynamic-redirect entrypoint.
#
# TOKEN: the sops API token needs "Zone > DNS: Edit", "Zone > Workers Routes:
# Edit", "Zone > Zone Settings: Edit" and "Zone > Email Routing Rules: Edit" on
# sockt.app (the last two for privacy@sockt.app and Email to Sockt, below), and
# "User > API Tokens: Edit" (for the GitHub deploy token, below). If sockt.app is
# not in its zone list yet (see cloudflare-studio-redirect), add it before
# applying. The GitHub provider uses `github_sockt_actions_token` from sops.
#
# Runbook: docs/runbooks/sockt-web.md

locals {
  credentials  = read_terragrunt_config(find_in_parent_folders("common/credentials.hcl"))
  secrets_file = try(local.credentials.locals.secrets_file, local.credentials.inputs.secrets_file)
}

generate "providers" {
  path      = "providers.tf"
  if_exists = "overwrite_terragrunt"
  contents  = <<EOF
provider "sops" {}

data "sops_file" "secrets" {
  source_file = "$${path.module}/../../common/secrets.sops.yaml"
}

provider "cloudflare" {
  api_token = data.sops_file.secrets.data["cloudflare_api_token"]
}

# Fine-grained token: sulibot/todo only, Secrets read/write (for the Actions
# secrets below). 1Password "home-ops GitHub (sulibot/todo Actions secrets)".
provider "github" {
  owner = "sulibot"
  token = data.sops_file.secrets.data["github_sockt_actions_token"]
}
EOF
}

generate "main" {
  path      = "main.tf"
  if_exists = "overwrite_terragrunt"
  contents  = <<EOF
terraform {
  backend "gcs" {}

  required_providers {
    cloudflare = { source = "cloudflare/cloudflare", version = "~> 5.0" }
    sops       = { source = "carlpett/sops",         version = "~> 1.4.0" }
    github     = { source = "integrations/github",   version = "~> 6.0" }
  }
}

variable "region" {
  type    = string
  default = "home-lab"
}

locals {
  # sockt.app has no sops entry; same literal as cloudflare-studio-redirect.
  zone_id   = "be63abe1e9a3b2081ded7fdee1469182"
  domain    = "sockt.app"
  hostnames = toset([local.domain, "www.$${local.domain}", "app.$${local.domain}"])
  # Keep aligned with wrangler.jsonc in sulibot/todo.
  worker = "sockt-web"
  # Email to Sockt: the Email Worker in sulibot/todo inbound/wrangler.jsonc. Set
  # inbound_live to true only after that Worker is deployed: Cloudflare refuses
  # a catch-all that hands mail to a missing Worker.
  inbound_worker = "sockt-inbound"
  inbound_live   = true

  account_id = "089ac5ef7a1525cb7d7129cdde5873cd" # Sulibot
}

# ---------------------------------------------------------------------------
# Deploys from GitHub
# ---------------------------------------------------------------------------

# sulibot/todo's "Deploy web app" workflow runs `wrangler deploy` for the Worker
# above. This unit makes its Cloudflare token (Workers Scripts: Edit on the
# Sulibot account, nothing else) and writes it, with the account id, into that
# repository's Actions secrets. The home-ops token above needs "User > API
# Tokens: Edit" to manage it. The value lives only in Terraform state and in
# 1Password ("Sockt GitHub deploy (Cloudflare)"). To rotate: taint
# cloudflare_api_token.github_deploy, apply, then copy
# `terragrunt output -raw github_deploy_token` into that 1Password item.
resource "cloudflare_api_token" "github_deploy" {
  name = "Sockt GitHub deploy (sulibot/todo Actions)"

  policies = [{
    effect            = "allow"
    permission_groups = [{ id = "e086da7e2179491d91ee5f35b3ca210a" }] # Workers Scripts Write
    resources         = jsonencode({ "com.cloudflare.api.account.$${local.account_id}" = "*" })
  }]
}

resource "github_actions_secret" "cloudflare_api_token" {
  repository      = "todo"
  secret_name     = "CLOUDFLARE_API_TOKEN"
  plaintext_value = cloudflare_api_token.github_deploy.value
}

resource "github_actions_secret" "cloudflare_account_id" {
  repository      = "todo"
  secret_name     = "CLOUDFLARE_ACCOUNT_ID"
  plaintext_value = local.account_id
}

output "github_deploy_token" {
  value     = cloudflare_api_token.github_deploy.value
  sensitive = true
}

# A Worker route needs a proxied DNS record to attach to. TEST-NET-1 is never
# contacted while the proxy and Worker route are active, and it cannot expose an
# accidental origin if the proxy is disabled.
#
# If the zone already holds an apex or www record (a parking record made in the
# dashboard), the first apply fails with "already exists": add an import block
# for it here rather than deleting it by hand.
resource "cloudflare_dns_record" "site" {
  for_each = local.hostnames

  zone_id = local.zone_id
  name    = each.key
  type    = "A"
  content = "192.0.2.1"
  ttl     = 1
  proxied = true
  comment = "Sockt web app Worker. Managed by terragrunt: services/cloudflare-sockt-app."
}

# Proves ownership of sockt.app to Google Search Console, which Google requires
# before it verifies the Sockt OAuth consent screen branding (Google Cloud
# project sockt-516508). The token is public by design. It was added in the
# dashboard first on 2026-12-02 (owner's call, to verify sooner), so it is
# adopted here with an import block.
import {
  to = cloudflare_dns_record.google_site_verification
  id = "$${local.zone_id}/95e56d65e2925e9180bc5874a2f51390"
}

resource "cloudflare_dns_record" "google_site_verification" {
  zone_id = local.zone_id
  name    = local.domain
  type    = "TXT"
  content = "google-site-verification=7-6PxFvEHbCy-goql74bkXb4IbZYK6YFtHO_G2JEzuI"
  ttl     = 1
  # Cloudflare caps record comments at 100 characters.
  comment = "Google Search Console domain verification for the Sockt OAuth brand check (2026-12-02)"
}

# Microsoft Entra custom domain verification, so sockt.app can be the "Sockt" app registration's verified publisher
# domain (first step of Microsoft publisher verification). Keep it while the domain stays in the tenant.
resource "cloudflare_dns_record" "microsoft_domain_verification" {
  zone_id = local.zone_id
  name    = local.domain
  type    = "TXT"
  content = "MS=ms18040084"
  ttl     = 3600
  comment = "Microsoft Entra domain verification for the Sockt app publisher domain (2026-12-03)"
}

resource "cloudflare_workers_route" "site" {
  for_each = local.hostnames

  zone_id = local.zone_id
  pattern = "$${each.key}/*"
  script  = local.worker

  depends_on = [cloudflare_dns_record.site]
}

# ---------------------------------------------------------------------------
# privacy@sockt.app
# ---------------------------------------------------------------------------

# The privacy policy (sockt.app/privacy) and Google's OAuth review give
# privacy@sockt.app as the contact, so it has to arrive somewhere. Cloudflare
# Email Routing receives it: enabling it on the zone adds Cloudflare's MX
# records and the apex SPF record (Cloudflare manages those, not this file).
# Sockt does not send from the apex: sign-in codes go out through Resend.
#
# No `name`: that field enables Email Routing on a subdomain, and the API
# refuses the apex there ("must be a subdomains of sockt.app"). Left out, the
# call enables it for the zone itself.
resource "cloudflare_email_routing_dns" "inbound" {
  zone_id = local.zone_id
}

# Forwards to the address already verified on the account for sulibot.com's
# DMARC reports (services/cloudflare-email-dns). Cloudflare verifies a
# destination by an emailed link, so destinations are not managed here.
resource "cloudflare_email_routing_rule" "privacy" {
  zone_id = local.zone_id
  name    = "Sockt privacy contact"
  enabled = true

  matchers = [{
    type  = "literal"
    field = "to"
    value = "privacy@$${local.domain}"
  }]

  actions = [{
    type  = "forward"
    value = ["sulibot@gmail.com"]
  }]

  depends_on = [cloudflare_email_routing_dns.inbound]
}

# The owner's work address at sockt.app, for Microsoft Partner Center (publisher verification needs an email on the
# app's publisher domain, sockt.app). Forwards to the same verified destination as privacy@.
resource "cloudflare_email_routing_rule" "owner" {
  zone_id = local.zone_id
  name    = "Sockt owner address"
  enabled = true

  matchers = [{
    type  = "literal"
    field = "to"
    value = "sulibot@$${local.domain}"
  }]

  actions = [{
    type  = "forward"
    value = ["sulibot@gmail.com"]
  }]

  depends_on = [cloudflare_email_routing_dns.inbound]
}

# help@sockt.app: the address behind "Report a problem" on Sockt's Help page.
# Forwards to the same verified destination as privacy@.
resource "cloudflare_email_routing_rule" "help" {
  zone_id = local.zone_id
  name    = "Sockt help contact"
  enabled = true

  matchers = [{
    type  = "literal"
    field = "to"
    value = "help@$${local.domain}"
  }]

  actions = [{
    type  = "forward"
    value = ["sulibot@gmail.com"]
  }]

  depends_on = [cloudflare_email_routing_dns.inbound]
}

# Email to Sockt: every address not matched by a rule above (privacy@, help@, sulibot@) goes to
# the Email Worker, which takes add-<token>@sockt.app and bounces the rest.
resource "cloudflare_email_routing_catch_all" "inbound" {
  count   = local.inbound_live ? 1 : 0
  zone_id = local.zone_id
  name    = "Email to Sockt"
  enabled = true

  matchers = [{
    type = "all"
  }]

  actions = [{
    type  = "worker"
    value = [local.inbound_worker]
  }]

  depends_on = [cloudflare_email_routing_dns.inbound]
}

output "hostnames" {
  value = [for h in local.hostnames : "https://$${h}"]
}
EOF
}
