include "root" {
  path = find_in_parent_folders("root.hcl")
}

# Short links to Studio, the owner's product dashboard (a private claude.ai
# artifact): studio.sulibot.com and studio.sockt.app both answer with a 302 to
# the artifact. 302 rather than 301 so browsers never cache the target; if the
# artifact moves, change `target` here and apply.
#
# Each name is a proxied placeholder A record (TEST-NET-1, never contacted while
# proxied, same pattern as cloudflare-sulibot-review) plus a rule in the zone's
# dynamic-redirect entrypoint ruleset (phase http_request_dynamic_redirect).
#
# OWNERSHIP OF THE ENTRYPOINTS: a zone has exactly one entrypoint ruleset per
# phase, and this unit now owns both zones' dynamic-redirect entrypoints. Any
# later redirect in sulibot.com or sockt.app (for example the Podium legacy
# names noted in cloudflare-sulibot-review) is added as another rule here, not
# as a second cloudflare_ruleset elsewhere, which would fight this one.
#
# TOKEN: the sops API token cannot edit rulesets today (403, see
# cloudflare-sulibot-review). Before applying, give it "Zone > Dynamic Redirect:
# Edit" and "Zone > DNS: Edit" on both sulibot.com and sockt.app (sockt.app may
# not be in the token's zone list at all yet).
#
# ADOPTION: studio.sulibot.com (record and redirect) and the studio.sockt.app
# record were created by hand in the dashboard on 2026-11-30; the import blocks
# below adopt them on the first apply instead of failing with "already exists".
# An import block for a resource already in state is a no-op. The sockt.app
# redirect has no entrypoint yet, so this unit creates it.
#
# external-dns also manages sulibot.com, but with policy sync it only reaps
# records it owns through its k8s.-prefixed TXTs, so it leaves these alone.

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
  }
}

variable "region" {
  type    = string
  default = "home-lab"
}

locals {
  target = "https://claude.ai/artifact/Gygde58kir3Jdegui6iMeR"

  # nonsensitive() for the same reason as cloudflare-email-dns: the zone ID
  # arrives from sops, OpenTofu refuses a sensitive import id, and a zone ID is
  # an identifier, not a credential. sockt.app has no sops entry, so its ID is
  # written here.
  zones = {
    sulibot = {
      zone_id = nonsensitive(data.sops_file.secrets.data["cloudflare_zone_id"])
      host    = "studio.sulibot.com"
    }
    sockt = {
      zone_id = "be63abe1e9a3b2081ded7fdee1469182"
      host    = "studio.sockt.app"
    }
  }
}

resource "cloudflare_dns_record" "studio" {
  for_each = local.zones

  zone_id = each.value.zone_id
  name    = each.value.host
  type    = "A"
  content = "192.0.2.1"
  ttl     = 1
  proxied = true
  comment = "Redirect to Studio. Managed by terragrunt: services/cloudflare-studio-redirect."
}

resource "cloudflare_ruleset" "dynamic_redirect" {
  for_each = local.zones

  zone_id = each.value.zone_id
  name    = "default"
  kind    = "zone"
  phase   = "http_request_dynamic_redirect"

  rules = [{
    ref         = "studio"
    description = "$${each.value.host} to Studio"
    expression  = "(http.host eq \"$${each.value.host}\")"
    action      = "redirect"
    enabled     = true
    action_parameters = {
      from_value = {
        status_code           = 302
        preserve_query_string = false
        target_url = {
          value = local.target
        }
      }
    }
  }]

  depends_on = [cloudflare_dns_record.studio]
}

import {
  to = cloudflare_dns_record.studio["sulibot"]
  id = "$${local.zones.sulibot.zone_id}/d5c87930f56b0914531a97505ddd9bb4"
}

import {
  to = cloudflare_dns_record.studio["sockt"]
  id = "$${local.zones.sockt.zone_id}/9dbd3235397c99da37c0126e80945ace"
}

import {
  to = cloudflare_ruleset.dynamic_redirect["sulibot"]
  id = "zones/$${local.zones.sulibot.zone_id}/a1fc8c5db289491c890e5263c716d104"
}

output "short_links" {
  value = [for z in local.zones : "https://$${z.host}"]
}
EOF
}
