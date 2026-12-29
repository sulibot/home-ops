include "root" {
  path = find_in_parent_folders("root.hcl")
}

terraform {
  # Terragrunt 0.93 strips only the -var token from split arguments on saved
  # plan apply. Scope the inherited label to plan, where it belongs.
  extra_arguments "region_var" {
    commands  = ["plan"]
    arguments = ["-var=region=home-lab"]
  }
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
#   Schema, RLS and the /sockt Edge Function. Versioned in sulibot/todo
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
# entered in the dashboard on 2026-12-02 and is kept in 1Password ("Sockt Google
# OAuth client"). It is in sops as `sockt_google_client_secret`, so this unit
# owns the Google provider.
#
# MAIL: sign-in by email is a six-digit code (the app asks for it; a code works
# where a link would open the wrong browser, such as an installed app). It goes
# out through Resend with the key and verified sulibot.com sender that Plumb and
# Podium use (`plumb_smtp_password`, `plumb_smtp_sender`), named "Sockt". A
# sockt.app sender needs that domain verified in Resend first.
#
# Runbook: docs/runbooks/sockt-web.md

# Plan and apply through ../sockt/auth.py. Only the four auth values enter
# the encrypted state. The operator token stays in the provider environment.
generate "providers" {
  path      = "providers.tf"
  if_exists = "overwrite_terragrunt"
  contents  = <<EOF
provider "supabase" {}

variable "sockt_auth" {
  sensitive = true
  nullable  = false
  type = object({
    sockt_google_client_secret    = string
    sockt_microsoft_client_secret = string
    plumb_smtp_sender             = string
    plumb_smtp_password           = string
  })
  validation {
    condition     = alltrue([for value in values(var.sockt_auth) : length(trimspace(value)) > 0])
    error_message = "All four production auth settings must be present."
  }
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
    # Retain the old provider until the previous SOPS data source leaves state.
    sops     = { source = "carlpett/sops", version = "= 1.4.1" }
    supabase = { source = "supabase/supabase", version = "= 1.11.1" }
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
  google_client_secret = var.sockt_auth.sockt_google_client_secret

  # "Continue with Microsoft" (Supabase calls the provider azure). The app
  # registration "Sockt" lives in the Default Directory of sulibot@gmail.com
  # (tenant e7913b2a-349c-4f63-8521-2de9f92756d5, made 2026-12-02); its public
  # client id is below and its secret is in sops as
  # `sockt_microsoft_client_secret` (the same secret the calendar function uses
  # as MICROSOFT_CLIENT_SECRET; 1Password "Sockt Microsoft app", expires
  # 2028-12). Missing credentials block changes.
  # /common takes personal Microsoft accounts and work or school ones.
  microsoft_client_id     = "6f897e6a-bf50-46d1-b550-264eec988973"
  microsoft_client_secret = var.sockt_auth.sockt_microsoft_client_secret

  # The sign-in code mail: one sentence, the code, no images, no link.
  code_mail = <<-HTML
    <div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;font-size:16px;line-height:1.5;color:#1f2328;max-width:480px">
      <p style="margin:0 0 16px">Your Sockt sign-in code:</p>
      <p style="margin:0 0 24px;font-size:32px;font-weight:600;letter-spacing:6px">{{ .Token }}</p>
      <p style="margin:0;color:#59636e;font-size:14px">It works for 10 minutes. If you didn't ask for it, ignore this email.</p>
    </div>
  HTML

  google = {
    external_google_enabled          = true
    external_google_client_id        = local.google_client_id
    external_google_secret           = local.google_client_secret
    external_google_skip_nonce_check = false
  }

  microsoft = {
    external_azure_enabled   = true
    external_azure_client_id = local.microsoft_client_id
    external_azure_secret    = local.microsoft_client_secret
    external_azure_url       = "https://login.microsoftonline.com/common"
  }
}

resource "supabase_settings" "sockt" {
  project_ref = local.project_ref

  lifecycle {
    prevent_destroy = true
  }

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

    # Sign-in by emailed code. A new address gets the confirmation mail, a known
    # one the magic-link mail; both carry the same code and no link to click.
    external_email_enabled = true
    mailer_autoconfirm     = false
    mailer_otp_exp         = 600
    mailer_otp_length      = 6

    smtp_admin_email      = var.sockt_auth.plumb_smtp_sender
    smtp_host             = "smtp.resend.com"
    smtp_port             = "587"
    smtp_user             = "resend"
    smtp_pass             = var.sockt_auth.plumb_smtp_password
    smtp_sender_name      = "Sockt"
    rate_limit_email_sent = 100

    mailer_subjects_magic_link            = "Your Sockt sign-in code"
    mailer_templates_magic_link_content   = local.code_mail
    mailer_subjects_confirmation          = "Your Sockt sign-in code"
    mailer_templates_confirmation_content = local.code_mail
  }, local.google, local.microsoft))
}

output "project_ref" {
  value = local.project_ref
}

# The Google OAuth client and the Microsoft app registration must list this as
# a redirect URI.
output "google_redirect_uri" {
  value = "https://$${local.project_ref}.supabase.co/auth/v1/callback"
}
EOF
}
