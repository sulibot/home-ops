// Admin workstation only. Product checkouts and CI runners never receive credentials.
import { execFileSync } from 'node:child_process';
import { createHmac } from 'node:crypto';
import { pathToFileURL } from 'node:url';
import { resolve } from 'node:path';

class SetupError extends Error {}
export function safeMessage(error) {
  return error instanceof SetupError ? error.message : 'Check local gh, SOPS and Google Cloud access.';
}
const endpoint = 'https://studio.sulibot.com/api/hook/github';
const read = (bin,args) => execFileSync(bin,args,{
  cwd:resolve(import.meta.dirname,'..'), stdio:'pipe', encoding:'utf8',timeout:45000,maxBuffer:8_000_000,
}).trim();

export function identity(repo,id,info) {
  if (!/^sulibot\/[a-z0-9][a-z0-9-]{0,39}$/.test(repo) || !Number.isSafeInteger(id) || id < 1 ||
      info.id !== id || info.full_name !== repo || info.private !== true || info.fork ||
      info.archived || info.disabled || info.default_branch !== 'main')
    throw new SetupError('Expected the original private Studio repository on main.');
}

export function hookPlan(hooks,secret) {
  const matches = hooks.filter(h=>h.config?.url===endpoint);
  if (matches.length>1 || matches.some(h=>h.name!=='web' || !Number.isSafeInteger(h.id)))
    throw new SetupError('Unexpected Studio webhook configuration.');
  return {id:matches[0]?.id, body:{name:'web',active:true,events:['push','workflow_run'],
    config:{url:endpoint,content_type:'json',insecure_ssl:'0',secret}}};
}

export function hookKey(state,id) {
  const matches = state.resources.filter(r=>!r.module && r.mode==='managed' &&
    r.type==='random_password' && r.name==='webhook');
  if (matches.length!==1 || matches[0].instances?.length!==1) throw new SetupError('Check Studio state identity.');
  const key = matches[0].instances[0]?.attributes?.result;
  if (typeof key!=='string' || key.length<32) throw new SetupError('Missing Studio webhook key.');
  return createHmac('sha256',key).update('studio-repo:'+id).digest('hex');
}

export function target(repo,id,mode) {
  if (!/^[1-9][0-9]*$/.test(id) || !Number.isSafeInteger(Number(id)) ||
      !/^sulibot\/[a-z0-9][a-z0-9-]{0,39}$/.test(repo) ||
      ['handbook','home-ops','todo','onward','tablethread','design-system'].includes(repo.split('/')[1]))
    throw new SetupError('Only new, private Studio projects are eligible.');
  if (!['check','hook','verify'].includes(mode)) throw new SetupError('Use check, hook or verify.');
}

export function verified(hook) {
  if (!hook?.active || hook.config.url!==endpoint || hook.config.content_type!=='json' ||
      String(hook.config.insecure_ssl)!=='0' || !['push','workflow_run'].every(e=>hook.events.includes(e)))
    throw new SetupError('Check the signed Studio webhook.');
}

async function access(repo,rawId,mode) {
  target(repo,rawId,mode);
  const id=Number(rawId);
  const owner = read('gh',['auth','token','--hostname','github.com']);
  const studio = read('sops',['-d','--extract','["studio_github_token"]','terraform/infra/live/common/secrets.sops.yaml']);
  async function api(path,token=owner,method='GET',data) {
    const response = await fetch('https://api.github.com/repositories/'+id+path,{
      headers:{authorization:'Bearer '+token,'content-type':'application/json'},method,
      body:JSON.stringify(data),redirect:'error',signal:AbortSignal.timeout(15000),
    });
    if (!response.ok) throw new SetupError('GitHub access check failed with HTTP '+response.status);
    return response.json();
  }
  const info=await api('');
  identity(repo,id,info);
  if (!info.permissions?.admin || !(await api('/actions/permissions')).enabled)
    throw new SetupError('Repository administration and GitHub Actions must be available.');
  identity(repo,id,await api('',studio));
  await api('/actions/runs?per_page=1',studio);
  await api('/pulls?per_page=1',studio);
  if (mode==='check') return;
  const hooks=await api('/hooks?per_page=100');
  if (mode==='verify') {
    verified(hooks.find(h=>h.config?.url===endpoint));
    await api('/contents/docs/STATUS.md?ref=main',studio);
    return;
  }
  // Read only the Studio state object. Never write it or log the process output.
  const key=hookKey(JSON.parse(read('gcloud',['storage','cat',
    'gs://sulibot-terraform-state/live/services/cloudflare-studio/default.tfstate'])),id);
  const plan=hookPlan(hooks,key);
  if (plan.id) delete plan.body.name;
  const hook=await api(plan.id ? '/hooks/'+plan.id : '/hooks',owner,plan.id?'PATCH':'POST',plan.body);
  verified(hook);
}

if (process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) {
  const [, , repo, id, mode]=process.argv;
  access(repo,id,mode).catch(error=>{
    console.error(safeMessage(error));
    process.exitCode=1;
  });
}
