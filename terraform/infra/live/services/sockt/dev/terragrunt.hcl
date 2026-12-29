# Local-only backend. No shared root, credentials or cluster access.
terraform {
  extra_arguments "automation" {
    commands  = ["plan", "apply"]
    arguments = ["-input=false", "-lock-timeout=30s"]
  }
}
