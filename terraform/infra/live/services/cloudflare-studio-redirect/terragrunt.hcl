include "root" {
  path = find_in_parent_folders("root.hcl")
}

# Short link to Studio, the owner's product dashboard: studio.sockt.app answers
# with a 302 to https://studio.sulibot.com (the Worker site, services/
# cloudflare-studio). 302 rather than 301 so browsers never cache the target.
# studio.sulibot.com itself used to redirect to a claude.ai artifact from here;
# that rule and its placeholder record are retired (see ORDER), but this unit
# still owns the sulibot.com entrypoint ruleset, now with no rules.
#
# studio.sockt.app is a proxied placeholder A record (TEST-NET-1, never
# contacted while proxied, same pattern as cloudflare-sulibot-review) plus a rule
# in the zone's dynamic-redirect entrypoint ruleset (phase
# http_request_dynamic_redirect).
#
# OWNERSHIP OF THE ENTRYPOINTS: a zone has exactly one entrypoint ruleset per
# phase, and this unit owns both zones' dynamic-redirect entrypoints. Any
# later redirect in sulibot.com or sockt.app (for example the Podium legacy
# names noted in cloudflare-sulibot-review) is added as another rule here, not
# as a second cloudflare_ruleset elsewhere, which would fight this one.
#
# TOKEN: the sops API token cannot edit rulesets today (403, see
# cloudflare-sulibot-review). Before applying, give it "Zone > Dynamic Redirect:
# Edit" and "Zone > DNS: Edit" on both sulibot.com and sockt.app (sockt.app may
# not be in the token's zone list at all yet).
#
# ORDER: apply after the first deploy of the Studio Worker, before flipping
# studio_worker_exists in services/cloudflare-studio. Applying deletes the
# studio.sulibot.com placeholder record (the record's resource instance leaves
# the plan when its key leaves `records`, so state is cleaned and nothing else is
# destroyed) and empties its redirect rule, which frees the hostname for the
# Worker's custom domain. studio.sulibot.com is unreachable between this apply
# and the next apply of cloudflare-studio.
#
# ADOPTION: the studio.sockt.app record was created by hand in the dashboard on
# 2026-11-30; the import blocks below adopt it and the sulibot.com entrypoint on
# the first apply instead of failing with "already exists". An import block for a
# resource already in state is a no-op. The sockt.app redirect has no entrypoint
# yet, so this unit creates it.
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
  target = "https://studio.sulibot.com"

  # nonsensitive() for the same reason as cloudflare-email-dns: the zone ID
  # arrives from sops, OpenTofu refuses a sensitive import id, and a zone ID is
  # an identifier, not a credential. sockt.app has no sops entry, so its ID is
  # written here.
  zones = {
    sulibot = {
      zone_id = nonsensitive(data.sops_file.secrets.data["cloudflare_zone_id"])
      # No redirect: studio.sulibot.com is the Worker site now. The entrypoint
      # stays here, empty, so this unit keeps owning it.
      host = null
    }
    sockt = {
      zone_id = "be63abe1e9a3b2081ded7fdee1469182"
      host    = "studio.sockt.app"
    }
  }

  # Only zones with a short link get a placeholder record.
  records = { for k, z in local.zones : k => z if z.host != null }
}

resource "cloudflare_dns_record" "studio" {
  for_each = local.records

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

  rules = [for host in compact([each.value.host]) : {
    ref         = "studio"
    description = "$${host} to Studio"
    expression  = "(http.host eq \"$${host}\")"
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
  to = cloudflare_dns_record.studio["sockt"]
  id = "$${local.zones.sockt.zone_id}/9dbd3235397c99da37c0126e80945ace"
}

import {
  to = cloudflare_ruleset.dynamic_redirect["sulibot"]
  id = "zones/$${local.zones.sulibot.zone_id}/a1fc8c5db289491c890e5263c716d104"
}

output "short_links" {
  value = [for z in local.records : "https://$${z.host}"]
}
EOF
}
