include "root" {
  path = find_in_parent_folders("root.hcl")
}

# Studio, the owner's product dashboard, at https://studio.sulibot.com.
#
# A Worker named `studio` with static assets, deployed by GitHub Actions
# (the `studio` workflow in sulibot/handbook, `npx wrangler@4 deploy` from
# studio/worker/wrangler.toml). This unit owns:
#   - the Access application that puts the whole host behind the owner's email
#     (30-day session, so a phone is not asked often);
#   - a bypass application for /w/* (tester walk pages), /api/walk/* (walk
#     marks, checked by a token inside the Worker) and /api/hook/* (GitHub
#     webhooks, checked by an HMAC secret inside the Worker), open to everyone;
#   - event-driven starts (2026-12-10): the webhook secret, the push webhooks
#     on the product repos that send merges to the Worker, and the handbook
#     Actions secret/variable that let a build start the "Studio: start next
#     step" scheduled task (see studio/CONTRACT.md section 6 in the handbook);
#   - the Cloudflare API token the workflow deploys with (Workers Scripts:
#     Edit on the Sulibot account, nothing else);
#   - sulibot/handbook's Actions secrets CLOUDFLARE_API_TOKEN,
#     CLOUDFLARE_ACCOUNT_ID and STUDIO_GITHUB_TOKEN, and its Actions variables
#     ACCESS_TEAM_DOMAIN and ACCESS_AUD (the Worker verifies the Access JWT
#     itself with them);
#   - the Worker's custom domain studio.sulibot.com, behind
#     `studio_worker_exists` (below). wrangler.toml no longer lists a route, so
#     Wrangler and Terraform do not both manage the domain.
#
# The Worker is not created here (Wrangler deploys it). The old redirect from
# studio.sulibot.com to a claude.ai artifact is retired in
# services/cloudflare-studio-redirect, which must be applied before the custom
# domain, because the domain needs the hostname free of a DNS record.
#
# TOKEN: the sops Cloudflare token needs "Account > Access: Apps and Policies:
# Edit", "Account > Workers Scripts: Edit", "Zone > DNS: Edit" and "Zone >
# Workers Routes: Edit" on sulibot.com (the last two for the custom domain), and
# "User > API Tokens: Edit" (to create the deploy token below).
#
# EVENT-DRIVEN STARTS (2026-12-10) need:
#   - github_handbook_actions_token widened (edit the token on GitHub; the value
#     does not change): add repositories sulibot/todo, sulibot/onward and
#     sulibot/tablethread, and Repository permission Webhooks: read and write.
#   - sops key studio_fire_token: the API token of the claude.ai scheduled task
#     "Studio: start next step" (claude.ai/code/routines > the task > Edit >
#     Trigger + > API > Generate token; shown once). 1Password: "Studio start
#     next step (API token)".
#
# NEW SOPS KEYS (add all four to terraform/infra/live/common/secrets.sops.yaml):
#   github_handbook_actions_token  fine-grained GitHub token, repository
#       sulibot/handbook only; Repository permissions: Secrets read and write,
#       Variables read and write (Metadata read is automatic). Used by the
#       github provider here.
#   studio_github_token  fine-grained GitHub token for the Studio Worker and the
#       workflow's checkouts; repositories sulibot/handbook, sulibot/todo,
#       sulibot/onward, sulibot/tablethread; Repository permissions: Contents
#       read and write, Pull requests read and write, Metadata read; plus
#       Actions read and write on sulibot/handbook (the repository_dispatch that
#       triggers a rebuild). Stored as the Actions secret STUDIO_GITHUB_TOKEN.
#
#   studio_github_oauth_client_id / studio_github_oauth_client_secret  a GitHub
#       OAuth App (GitHub > Settings > Developer settings > OAuth Apps > New):
#       name "Studio", homepage https://studio.sulibot.com, callback
#       https://sulibot.cloudflareaccess.com/cdn-cgi/access/callback.
#
# ORDER: (1) apply this unit with studio_worker_exists = false; (2) run the
# handbook `studio` workflow once (Actions > studio > Run workflow), which
# deploys the Worker; (3) apply services/cloudflare-studio-redirect; (4) flip
# studio_worker_exists to true and apply this unit again.
#
# Runbook: docs/runbooks/studio.md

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

# Fine-grained token: sulibot/handbook only, Secrets and Variables read/write
# (for the Actions secrets and variables below). Keep it in 1Password as
# "home-ops GitHub (sulibot/handbook Actions secrets)".
provider "github" {
  owner = "sulibot"
  token = data.sops_file.secrets.data["github_handbook_actions_token"]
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
    random     = { source = "hashicorp/random",      version = "~> 3.6" }
  }
}

variable "region" {
  type    = string
  default = "home-lab"
}

locals {
  account_id = data.sops_file.secrets.data["cloudflare_account_id"]
  zone_id    = data.sops_file.secrets.data["cloudflare_zone_id"]

  hostname = "studio.sulibot.com"
  # Keep aligned with `name` in studio/worker/wrangler.toml in sulibot/handbook.
  worker = "studio"

  # Flip to true after the first deploy of the Worker (the handbook `studio`
  # workflow), and after services/cloudflare-studio-redirect has removed the old
  # studio.sulibot.com record. Cloudflare refuses a custom domain for a script
  # that does not exist yet.
  studio_worker_exists = true

  # The owner's address: the same literal cloudflare-sockt-app uses for its mail
  # forwarding. It is not taken from cf_access_allowed_emails, which lists
  # several people; Studio is the owner's alone.
  owner_email = "sulibot@gmail.com"

  # The Access team domain (the name of cloudflare_zero_trust_organization in
  # services/cloudflare-access).
  team_domain = "sulibot.cloudflareaccess.com"
}

# ---------------------------------------------------------------------------
# Cloudflare Access
# ---------------------------------------------------------------------------

# Sign-in is GitHub (the owner's ask, 2026-12-10: "support Google Auth ...
# and or GitHub Auth"; GitHub for him, since his edits are repo writes). A
# GitHub OAuth App owned by sulibot supplies the client id and secret (sops
# studio_github_oauth_client_id / studio_github_oauth_client_secret); its
# callback URL is https://sulibot.cloudflareaccess.com/cdn-cgi/access/callback.
# Testers never sign in: walk pages stay open with a first name only (bypass
# below), so a tester needs no account.
resource "cloudflare_zero_trust_access_identity_provider" "github" {
  account_id = local.account_id
  name       = "GitHub"
  type       = "github"
  config = {
    client_id     = data.sops_file.secrets.data["studio_github_oauth_client_id"]
    client_secret = data.sops_file.secrets.data["studio_github_oauth_client_secret"]
  }
}

# Everything on the host is the owner's. Access adds Cf-Access-Jwt-Assertion,
# which the Worker verifies against ACCESS_TEAM_DOMAIN and ACCESS_AUD. Only the
# GitHub provider is offered, and Access goes straight to it. The policy checks
# the email GitHub returns (his primary GitHub email must be owner_email).
resource "cloudflare_zero_trust_access_application" "studio" {
  account_id                 = local.account_id
  name                       = "Studio"
  domain                     = local.hostname
  type                       = "self_hosted"
  session_duration           = "720h"
  allowed_idps               = [cloudflare_zero_trust_access_identity_provider.github.id]
  auto_redirect_to_identity  = true
  enable_binding_cookie      = false
  http_only_cookie_attribute = false
  options_preflight_bypass   = false
  policies = [{
    name       = "Allow the owner"
    decision   = "allow"
    precedence = 1
    include = [{
      email = {
        email = local.owner_email
      }
    }]
  }]
}

# Tester walk pages and walk marks are open to everyone. Access picks the most
# specific matching application, so these two paths win over the host-wide one
# above. The Worker checks the walk token on both. Same shape as the Home
# Assistant Google path bypass in services/cloudflare-access.
resource "cloudflare_zero_trust_access_application" "studio_walk_bypass" {
  account_id                 = local.account_id
  name                       = "Studio walks (path bypass)"
  type                       = "self_hosted"
  session_duration           = "24h"
  auto_redirect_to_identity  = false
  enable_binding_cookie      = false
  http_only_cookie_attribute = false
  options_preflight_bypass   = true
  destinations = [
    { type = "public", uri = "https://$${local.hostname}/w" },
    { type = "public", uri = "https://$${local.hostname}/w/*" },
    { type = "public", uri = "https://$${local.hostname}/api/walk" },
    { type = "public", uri = "https://$${local.hostname}/api/walk/*" },
    { type = "public", uri = "https://$${local.hostname}/api/hook" },
    { type = "public", uri = "https://$${local.hostname}/api/hook/*" },
  ]
  policies = [{
    name       = "Bypass walk pages and marks"
    decision   = "bypass"
    precedence = 1
    include = [{
      everyone = {}
    }]
  }]
}

# ---------------------------------------------------------------------------
# Custom domain
# ---------------------------------------------------------------------------

# Cloudflare creates the proxied DNS record itself. It fails if a record for the
# hostname already exists, so the placeholder in cloudflare-studio-redirect has
# to be gone first.
resource "cloudflare_workers_custom_domain" "studio" {
  count = local.studio_worker_exists ? 1 : 0

  account_id = local.account_id
  zone_id    = local.zone_id
  hostname   = local.hostname
  service    = local.worker
}

# ---------------------------------------------------------------------------
# Deploys from GitHub
# ---------------------------------------------------------------------------

# The handbook `studio` workflow runs `wrangler deploy` for the Worker. Its
# Cloudflare token is Workers Scripts: Edit on the Sulibot account, nothing
# else. The value lives only in Terraform state and in 1Password ("Studio GitHub
# deploy (Cloudflare)"). To rotate: taint cloudflare_api_token.github_deploy,
# apply, then copy `terragrunt output -raw github_deploy_token` into that item.
resource "cloudflare_api_token" "github_deploy" {
  name = "Studio GitHub deploy (sulibot/handbook Actions)"

  policies = [{
    effect            = "allow"
    permission_groups = [{ id = "e086da7e2179491d91ee5f35b3ca210a" }] # Workers Scripts Write
    resources         = jsonencode({ "com.cloudflare.api.account.$${local.account_id}" = "*" })
  }]
}

resource "github_actions_secret" "cloudflare_api_token" {
  repository      = "handbook"
  secret_name     = "CLOUDFLARE_API_TOKEN"
  plaintext_value = cloudflare_api_token.github_deploy.value
}

resource "github_actions_secret" "cloudflare_account_id" {
  repository      = "handbook"
  secret_name     = "CLOUDFLARE_ACCOUNT_ID"
  plaintext_value = local.account_id
}

# Used by the workflow's checkouts and the site generator, and set as the
# Worker's GITHUB_TOKEN secret on deploy.
resource "github_actions_secret" "studio_github_token" {
  repository      = "handbook"
  secret_name     = "STUDIO_GITHUB_TOKEN"
  plaintext_value = data.sops_file.secrets.data["studio_github_token"]
}

resource "github_actions_variable" "access_team_domain" {
  repository    = "handbook"
  variable_name = "ACCESS_TEAM_DOMAIN"
  value         = local.team_domain
}

resource "github_actions_variable" "access_aud" {
  repository    = "handbook"
  variable_name = "ACCESS_AUD"
  value         = cloudflare_zero_trust_access_application.studio.aud
}

# ---------------------------------------------------------------------------
# Event-driven starts
# ---------------------------------------------------------------------------

# Product pushes and completed browser runs notify the Worker, which
# starts a Studio build; the build starts Claude on anything new. Keep the repo
# list aligned with studio/products.json in sulibot/handbook.
locals {
  product_repos = ["todo", "onward", "tablethread"]
  # The scheduled task's id is not a secret; its token is.
  fire_url = "https://api.anthropic.com/v1/claude_code/routines/trig_012uADVXcU66DHofYbk59eUo/fire"
}

resource "random_password" "webhook" {
  length  = 40
  special = false
}

resource "github_repository_webhook" "studio" {
  for_each   = toset(local.product_repos)
  repository = each.value
  events     = ["push", "workflow_run"]
  active     = true
  configuration {
    url          = "https://$${local.hostname}/api/hook/github"
    content_type = "json"
    secret       = random_password.webhook.result
    insecure_ssl = false
  }
}

# Set as the Worker's WEBHOOK_SECRET on every deploy.
resource "github_actions_secret" "studio_webhook_secret" {
  repository      = "handbook"
  secret_name     = "STUDIO_WEBHOOK_SECRET"
  plaintext_value = random_password.webhook.result
}

resource "github_actions_variable" "studio_fire_url" {
  repository    = "handbook"
  variable_name = "STUDIO_FIRE_URL"
  value         = local.fire_url
}

resource "github_actions_secret" "studio_fire_token" {
  repository      = "handbook"
  secret_name     = "STUDIO_FIRE_TOKEN"
  plaintext_value = data.sops_file.secrets.data["studio_fire_token"]
}

output "github_deploy_token" {
  value     = cloudflare_api_token.github_deploy.value
  sensitive = true
}

output "access_aud" {
  value = cloudflare_zero_trust_access_application.studio.aud
}

output "url" {
  value = "https://$${local.hostname}"
}
EOF
}
