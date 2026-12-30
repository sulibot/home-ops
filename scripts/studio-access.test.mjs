import test from 'node:test';
import assert from 'node:assert/strict';
import {identity,hookKey,hookPlan,target,safeMessage,verified} from './studio-access.mjs';

test('exclude renamed, public, transferred, archived, forked or replaced repositories',()=>{
  const info={id:17,full_name:'sulibot/lab',private:true,default_branch:'main'};
  identity(info.full_name,17,info);
  for(const change of [{id:18},{full_name:'other/lab'},{archived:true},{fork:true},{private:false},{default_branch:'dev'}])
    assert.throws(()=>identity(info.full_name,17,{...info,...change}));
});
test('the signing key is scoped by immutable repository ID and only our own hook is updated',()=>{
  const state={resources:[{mode:'managed',name:'webhook',type:'random_password',instances:[{attributes:{result:'a'.repeat(40)}}]}]};
  const key=hookKey(state,17);
  assert.notEqual(key,hookKey(state,18));
  assert.equal(key,'f8b291610038e3e3188dbdb783ea7abfaba4b7c7d94cca02f069ee15a43b33a6');
  assert.throws(()=>hookKey({resources:[...state.resources,...state.resources]},17));
  assert.throws(()=>hookKey({resources:[]},17));
  const plan=hookPlan([{config:{url:'https://other'}}],key);
  assert.equal(plan.id,undefined);
  assert.deepEqual(plan.body.events,['push','workflow_run']);
  const existing={id:43,...plan.body};
  verified(existing);
  assert.throws(()=>verified({...existing,active:false}));
  assert.throws(()=>verified({...existing,config:{...existing.config,insecure_ssl:'1'}}));
  assert.equal(hookPlan([existing],key).id,43);
  assert.throws(()=>hookPlan([existing,existing],key));
});

test('reject old hooks and unsafe IDs before credential access, redact upstream errors',()=>{
  for(const repo of ['todo','onward','tablethread','handbook','home-ops'])
    assert.throws(()=>target('sulibot/'+repo,'17','hook'));
  assert.throws(()=>target('sulibot/test','0x11','hook'));
  target('sulibot/lab','17','hook');
  for(const err of [new SyntaxError('raw state'),new Error('secret stderr')])
    assert.doesNotMatch(safeMessage(err),/raw state|secret stderr/);
});
