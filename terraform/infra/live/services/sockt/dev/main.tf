terraform {
  required_version = ">= 1.10.9, < 2.0.0"
  backend "local" {
    path = ".runtime/dev.tfstate"
  }
  required_providers {
    local = {
      source  = "hashicorp/local"
      version = "= 2.5.3"
    }
  }
}

# Generate only the local harness. Provider lifecycle is controlled by the CLI.
resource "local_file" "supabase" {
  filename             = "${path.module}/.runtime/supabase/config.toml"
  directory_permission = "0700"
  file_permission      = "0600"
  content              = <<-TOML
    project_id = "sockt-dev"
    [api]
    port = 55321
    [db]
    port = 55322
    shadow_port = 55320
    [db.migrations]
    enabled = false
    [db.seed]
    enabled = false
    [studio]
    enabled = false
    [inbucket]
    enabled = true
    port = 55324
    [auth]
    site_url = "http://127.0.0.1:5173"
    [auth.sms]
    enable_signup = false
    [analytics]
    enabled = false
    [edge_runtime]
    enabled = false
  TOML
}

resource "local_file" "observer" {
  filename             = "${path.module}/.runtime/observer.env"
  directory_permission = "0700"
  file_permission      = "0600"
  # Sockt's worker explicitly requires "test" and no API key for localhost.
  content = <<-ENV
    SOCKT_ENV=test
    TEMPORAL_ADDRESS=127.0.0.1:17233
    TEMPORAL_NAMESPACE=default
    CARE_DELIVERY_ENABLED=false
    CARE_EMAIL_ENABLED=false
  ENV
}
