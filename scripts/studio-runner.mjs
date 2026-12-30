// Run from a trusted checkout. Only generate GitOps files for review.
import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';

const root = fileURLToPath(new URL('../kubernetes/apps/tier-2-applications/actions-runner-controller/',import.meta.url));
const [, , repo, mode] = process.argv;
if (!/^sulibot\/[a-z0-9][a-z0-9-]{0,37}[a-z0-9]$/.test(repo) || mode && mode !== '--dedicated')
  throw Error('Expected sulibot/<lowercase-name> [--dedicated]');
const slug = repo.split('/')[1];
const name = slug + (mode ? '-browser' : '');
const runner = name+'-runner';
const dir = join(root,'runners',name);
const list = join(root,'runners/kustomization.yaml');
const policy = join(root,'app/runner-networkpolicy.yaml');
const quota = join(root,'runners/verification-admission.yaml');
const index = readFileSync(list,'utf8');
const network = readFileSync(policy,'utf8');
const admission = readFileSync(quota,'utf8');
const overlay = `---
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
  - ../browser-base
patches:
  - target:
      kind: HelmRelease
      name: browser-runner
    patch: |-
      - op: replace
        path: /metadata/name
        value: ${runner}
      - op: replace
        path: /spec/values/githubConfigUrl
        value: https://github.com/${repo}
      - op: replace
        path: /spec/values/githubConfigSecret
        value: ${runner}-secret
  - target:
      kind: ExternalSecret
      name: browser-runner
    patch: |-
      - op: replace
        path: /metadata/name
        value: ${runner}
      - op: replace
        path: /spec/target/name
        value: ${runner}-secret
`;
const file = join(dir,'kustomization.yaml');
if (existsSync(dir)) {
  if (readFileSync(file,'utf8')===overlay && index.split('\n').includes('  - ./'+name) &&
      network.split(/[ ,\]]/).includes(runner)) process.exit(0);
  throw Error('Existing runner or partial configuration. Review '+dir);
}
const updated = network.replace(/values: \[onward-runner, [^\]]+\]/, line=>line.slice(0,-1)+', '+runner+']');
if (network===updated || index.split('\n').includes('  - ./'+name)) throw Error('Check policy and runner list.');
const next = admission.replace(/(count\/pods|requests.cpu): "(\d+)"/g,(_,key,n)=>key+': "'+(Number(n)+1)+'"')
  .replace(/requests.memory: (\d+)Gi/,(_,n)=>'requests.memory: '+(Number(n)+2)+'Gi');
if (next.split('\n').filter((v,i)=>v!==admission.split('\n')[i]).length!==3) throw Error('Check quota.');
mkdirSync(dir);
writeFileSync(file,overlay,{flag:'wx'});
writeFileSync(list,index+'  - ./'+name+'\n');
writeFileSync(policy,updated);
writeFileSync(quota,next);
