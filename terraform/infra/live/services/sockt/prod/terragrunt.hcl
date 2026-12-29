include "root" {
  path = find_in_parent_folders("root.hcl")
}

locals {
  target = "production"
}

terraform {
  # Terragrunt 0.93 strips only the -var token from split arguments on saved
  # plan apply. Scope the inherited label to plan, where it belongs.
  extra_arguments "region_var" {
    commands  = ["plan"]
    arguments = ["-var=region=home-lab"]
  }

  source = "../_cloud"
  after_hook "check_saved_plan" {
    commands = ["plan"]
    execute  = ["python3", "${get_terragrunt_dir()}/../ops.py", "inspect", basename(get_terragrunt_dir())]
  }
  before_hook "verify_observer" {
    commands = ["plan", "apply", "destroy", "import"]
    execute  = ["python3", "${get_terragrunt_dir()}/../ops.py", "gate", basename(get_terragrunt_dir()), get_terraform_command(), jsonencode(get_terraform_cli_args())]
  }
}

inputs = {
  target       = local.target
  namespace_id = get_env("SOCKT_NAMESPACE_ID", "")
}
