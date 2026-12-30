// Run from a trusted checkout. Only generate GitOps files for review.
import { execFileSync } from 'node:child_process';
import { rmSync, readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';

const root = fileURLToPath(new URL('../kubernetes/apps/tier-2-applications/actions-runner-controller/',import.meta.url));
const [, , repo, mode] = process.argv;
if (!/^sulibot\/[A-Za-z0-9](?:[A-Za-z0-9_-]{0,38}[A-Za-z0-9])?$/.test(repo) ||
    process.argv.length > 5 || (mode !== undefined && mode !== '--dedicated'))
  throw Error('Expected sulibot/<repository> [--dedicated]');
const slug = repo.split('/')[1].toLowerCase().replaceAll('_','-');
if (slug==='placeholder' || slug.length+(mode ? 15 : 7)>53) throw Error('Unsupported runner name.');
const visibility = execFileSync('gh',['repo','view',repo,'--json','visibility','--jq','.visibility'],{encoding:'utf8'});
if (visibility.trim()!=='PRIVATE') throw Error('Only private GitHub repositories may enroll.');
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
// Refuse unexpected formats or partial enrollment before changing shared files.
const selector = /values: \[onward-runner, ([a-z0-9, -]+)\]/g;
const entries = [...network.matchAll(selector)];
if (entries.length !== 1 || !/resources:\n(  - \.\/[a-z0-9.-]+\n?)+$/.test(index))
  throw Error('Check runner policy and list.');
const labels = entries[0][1].split(', ');
const slots = labels.length + 3; // Two standard Onward jobs and one turnover slot.
function quotaBlock(n) {
  return `count/pods: "${n}"\n    requests.cpu: "${n}"\n    requests.memory: ${n*2}Gi`;
}
if (!admission.includes(quotaBlock(slots)) || new Set(labels).size!==labels.length)
  throw Error('Check verification quota and runner names.');
const registered = index.split('\n').includes('  - ./'+name);
if (existsSync(dir) || registered || labels.includes(runner)) {
  if (registered && labels.includes(runner) && readFileSync(file,'utf8')===overlay) process.exit(0);
  throw Error('Existing runner or partial configuration. Review '+dir);
}
const changes = [
  [list,index,index.trimEnd()+'\n  - ./'+name+'\n'],
  [policy,network,network.replace(selector,line=>line.slice(0,-1)+', '+runner+']')],
  [quota,admission,admission.replace(quotaBlock(slots),quotaBlock(slots+1))],
];
mkdirSync(dir);
try {
  writeFileSync(file,overlay,{flag:'wx'});
  for (const [path,,after] of changes) writeFileSync(path,after);
  execFileSync('kubectl',['kustomize',join(root,'runners')]);
} catch (error) {
  for (const [path,before] of changes) writeFileSync(path,before);
  rmSync(dir,{recursive:true});
  throw error;
}
