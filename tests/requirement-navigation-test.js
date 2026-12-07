"use strict";
const assert = require('assert'), fs = require('fs'), path = require('path'), vm = require('vm');
const root = path.resolve(__dirname,'..');
const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(root,'extraction-flow.js'),'utf8'),context);
const make = (tagName,dataset={},parentElement=null) => ({tagName,dataset,parentElement,open:false,value:'kept',
  classes:new Set(), classList:{add(name){this.owner.classes.add(name)},remove(name){this.owner.classes.delete(name)}},
  setAttribute(name,value){this[name]=value},scrollIntoView(){this.scrolled=true},focus(){this.focused=true}});
const attach = obj => {obj.classList.owner=obj;return obj};
const panel=attach(make('DETAILS')), field=attach(make('INPUT',{extractionField:'sample_target_g'},panel));
const external=attach(make('DETAILS')), externalModule=attach(make('ARTICLE',{externalModule:'uv_detection'},external));
const overview=attach(make('DETAILS')), phase=attach(make('DETAILS',{phaseDetails:'P03'},overview));
const all=[panel,field,external,externalModule,overview,phase];
const checklist={querySelectorAll:selector=>selector==='[data-extraction-field]'?[field]:selector==='[data-external-module]'?[externalModule]:[],
  querySelector:()=>external};
const doc={getElementById:()=>checklist,querySelectorAll:selector=>selector==='[data-phase-details]'?[phase]:all.filter(el=>el.classes.has('flow-jump-target'))};
const definition={nodes:[{phase_id:'P03',requires:['dataset_id']}],pending_requirements:[{field:'dataset_id',provider:'uv_detection'}]};
const jump=dataset=>context.jumpToConfiguredRequirement({dataset},definition,doc);
assert(jump({flowJumpKind:'field',flowJumpField:'sample_target_g'}));
assert(panel.open && field.focused && field.scrolled);
assert.equal(field.value,'kept','navigation must not submit or overwrite input');
assert(field.classes.has('flow-jump-target'));
assert(!jump({flowJumpKind:'external',flowJumpPhase:'P03'}),'external navigation is deferred until integration work resumes');
assert(!external.open);
assert(jump({flowJumpKind:'phase',flowJumpPhase:'P03'}));
assert(phase.open && overview.open && phase.focused);
assert(!field.classes.has('flow-jump-target'));
assert(!jump({flowJumpKind:'field',flowJumpField:'unknown'}));
assert(!jump({flowJumpKind:'field',flowJumpField:'\"] [data-external-module]'}),'fields use exact data matching, not CSS interpolation');
console.log('Requirement navigation: exact field focus, collapsed sections, deferred external UI, phase details and unchanged inputs passed');
