include "root" {
  path = find_in_parent_folders("root.hcl")
}

# Auth settings for Sockt's Supabase project `sockt-stage-a` (ref
# nagkxuryksmcdugwfsdh, us-west-2, free plan, in the SOCKT organisation), the
# backend of the planner web app at https://sockt.app
# (services/cloudflare-sockt-app).
#
# Site URL, redirect allow-list, sign-up and the Google provider are reviewable
# in a plan here rather than clicked in the dashboard. Change them in this file:
# the next apply reverts anything set another way.
#
# WHAT THIS DOES NOT OWN, deliberately (same as supabase-onward-review):
#
#   The project. It was created through the Supabase connector and is referenced
#   by ref only, so nothing here can replace or delete it.
#
#   Schema, RLS and the /commands Edge Function. Versioned in sulibot/todo
#   (supabase/migrations, supabase/functions) and deployed by that repo's GitHub
#   Actions.
#
# CREDENTIALS
#
# `supabase_access_token` in common/secrets.sops.yaml. It is a personal token, so
# it reaches this project only while its account is an Owner or Administrator of
# the SOCKT organisation (sulibot was made Administrator on 2026-12-02).
#
# The Google OAuth client "Sockt web (Supabase sign-in)" lives in Google Cloud
# project sockt-516508. Its client id is public and written below. Its secret was
# entered in the dashboard on 2026-12-02 and is kept in 1Password. Until it is
# also in sops as `sockt_google_client_secret`, this unit leaves the Google
# provider exactly as the dashboard has it; once it is in sops, this unit owns it.
#
# MAIL: no custom SMTP yet, so Supabase's built-in sender handles auth mail, and
# it only reaches the organisation's own members. Sign-in is Google for now. An
# email link for everyone needs a verified sockt.app sender (for example in
# Resend, as Podium and Plumb use) and smtp_* settings here.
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

provider "supabase" {
  access_token = data.sops_file.secrets.data["supabase_access_token"]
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
    supabase = { source = "supabase/supabase", version = "~> 1.10" }
    sops     = { source = "carlpett/sops",     version = "~> 1.4.0" }
  }
}

variable "region" {
  type    = string
  default = "home-lab"
}

locals {
  project_ref = "nagkxuryksmcdugwfsdh"
  site_url    = "https://sockt.app"

  google_client_id     = "731195895468-5m83s2hn3ne29jev7bfif1p9ebiam4et.apps.googleusercontent.com"
  google_client_secret = try(data.sops_file.secrets.data["sockt_google_client_secret"], null)

  # Set only once the secret is in sops; until then the dashboard's values stand.
  google = local.google_client_secret == null ? {} : {
    external_google_enabled          = true
    external_google_client_id        = local.google_client_id
    external_google_secret           = local.google_client_secret
    external_google_skip_nonce_check = false
  }
}

resource "supabase_settings" "sockt" {
  project_ref = local.project_ref

  auth = jsonencode(merge({
    site_url = local.site_url
    # The app builds every auth redirect from window.location.origin: the two
    # served hosts, the Worker's workers.dev address, and local development on
    # any port.
    uri_allow_list = join(",", [
      "$${local.site_url}/**",
      "https://www.sockt.app/**",
      "https://sockt-web.sulibot.workers.dev/**",
      "http://localhost:*/**",
      "http://127.0.0.1:*/**",
    ])

    jwt_exp = 3600

    refresh_token_rotation_enabled        = true
    security_refresh_token_reuse_interval = 10

    # Open sign-up: anyone with a Google account can start a plan. A trigger in
    # the database (sulibot/todo, migration stage_a_core) makes their rows.
    disable_signup = false
  }, local.google))
}

output "project_ref" {
  value = local.project_ref
}

# The Google OAuth client must list this as an authorised redirect URI.
output "google_redirect_uri" {
  value = "https://$${local.project_ref}.supabase.co/auth/v1/callback"
}
EOF
}
