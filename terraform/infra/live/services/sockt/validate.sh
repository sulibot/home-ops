#!/usr/bin/env bash
# No GCS, cluster, SOPS, account keys or provider APIs. Downloads pinned providers.
set -euo pipefail
cd "$(dirname "$0")"
export TG_TF_PATH
TG_TF_PATH="$(command -v tofu)"
python3 -m unittest -q
terragrunt hcl fmt --check
(cd ../supabase-sockt && terragrunt hcl fmt --check)
tofu fmt -recursive -check
for env in prod staging; do
  cmp _cloud/.terraform.lock.hcl "$env/.terraform.lock.hcl"
done

# Isolate dev state, generated files and the saved-plan regression from all live units.
python3 - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
import os, shutil, subprocess

def run(folder, *args):
    subprocess.run(args, cwd=folder, check=True, env=environment)

with TemporaryDirectory() as tmp:
    root = Path(tmp)
    environment = {k: os.environ[k] for k in ("PATH", "TG_TF_PATH", "SSL_CERT_FILE") if k in os.environ}
    environment.update(HOME=tmp, TG_NON_INTERACTIVE="true")
    # Preserve inherited region arguments without including remote state.
    parent = Path("../../../root.hcl").read_text()
    (root / "root.hcl").write_text(parent.split("remote_state {")[0] + "terraform {" + parent.split("\nterraform {")[1])
    lock = ("-input=false", "-lockfile=readonly")
    for name in ("dev", "_cloud", "../supabase-sockt", "staging", "prod"):
        source = Path(name)
        folder = root / source.name
        folder.mkdir()
        for filename in ("terragrunt.hcl", ".terraform.lock.hcl", "main.tf"):
            if filename == "main.tf" and source.name == "supabase-sockt":
                continue
            if (source / filename).exists():
                shutil.copy(source / filename, folder)
        if name == "dev":
            run(folder, "terragrunt", "init", *lock)
            run(folder, "terragrunt", "apply", "-auto-approve")
            run(folder, "terragrunt", "plan", "-detailed-exitcode")
        elif name == "_cloud":
            run(folder, "tofu", "init", "-backend=false", *lock)
            run(folder, "tofu", "validate")
        elif name == "../supabase-sockt":
            run(folder, "terragrunt", "init", "-backend=false", *lock)
            run(folder, "tofu", "validate")
        else:
            # Exercise real hook arguments with an empty, local-only module.
            (root / "_cloud/main.tf").write_text('variable "region" {}\n')
            (root / "ops.py").write_text('''import ops_real as ops, sys, os
ops.verify = lambda env: "sockt-" + ops.TARGET[env] + ".example"
ops.inspect_plan = lambda env, ns, plan: plan.stat()
ops.main()
''')
            shutil.copy("ops.py", root / "ops_real.py")
            environment["SOCKT_NAMESPACE_ID"] = "sockt-" + ("production" if name == "prod" else name) + ".example"
            plan = folder.resolve() / ".runtime/namespace.tfplan"
            plan.parent.mkdir()
            flags = ("-input=false", "-lock-timeout=120s")
            run(folder, "terragrunt", "plan", *flags, "-out=" + str(plan))
            run(folder, "terragrunt", "apply", *flags, str(plan))
PY
