terraform {
  required_version = ">= 1.10.9, < 2.0.0"
  backend "gcs" {}
  required_providers {
    temporalcloud = {
      source  = "temporalio/temporalcloud"
      version = "= 1.13.0"
    }
  }
}

# TEMPORAL_CLOUD_API_KEY is supplied to the provider by the operator.
# Never accept a worker key, database URL or messaging credentials as inputs.
provider "temporalcloud" {}

variable "region" {
  type = string # inherited home-ops label, not a Temporal Cloud region
}

variable "target" {
  type = string
  validation {
    condition     = contains(["staging", "production"], var.target)
    error_message = "Only existing staging and production namespaces may be adopted."
  }
}

variable "namespace_id" {
  type = string
  validation {
    condition     = can(regex("^sockt-${var.target}\\.[a-z0-9-]+$", var.namespace_id))
    error_message = "The namespace ID must match the deployment environment."
  }
}

# Require an existing namespace on every plan. A missing namespace cannot turn
# into a new billable service. Retain its regions and history settings.
data "temporalcloud_namespace" "current" {
  id = var.namespace_id
  lifecycle {
    postcondition {
      condition     = self.name == "sockt-${var.target}" && self.api_key_auth == true
      error_message = "Unexpected Temporal identity or authentication mode."
    }
  }
}

import {
  to = temporalcloud_namespace.observer
  id = var.namespace_id
}

resource "temporalcloud_namespace" "observer" {
  name                = "sockt-${var.target}"
  regions             = data.temporalcloud_namespace.current.regions
  retention_days      = data.temporalcloud_namespace.current.retention_days
  api_key_auth        = true
  namespace_lifecycle = { enable_delete_protection = true }

  lifecycle {
    prevent_destroy = true
    # Preserve existing Cloud-side policy. No account IAM or credentials here.
    ignore_changes = [
      description, accepted_client_ca, certificate_filters, codec_server,
      connectivity_rule_ids, capacity, encryption_validation, fairness, project_id
    ]
    postcondition {
      condition     = self.id == var.namespace_id
      error_message = "Unexpected Temporal account or namespace."
    }
  }
}

output "observer" {
  value = {
    namespace   = temporalcloud_namespace.observer.id
    environment = var.target
    queue       = "sockt-${var.target}-care-observer-v1"
    protected   = temporalcloud_namespace.observer.namespace_lifecycle.enable_delete_protection
  }
}
