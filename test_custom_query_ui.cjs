const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync('app/static/js/custom-query.js','utf8');new vm.Script(source);
const elements=new Map(),requests=[];let fail=false;
function element(id){if(!elements.has(id))elements.set(id,{value:'',max:'5000',textContent:'',innerHTML:'',style:{},disabled:false,events:{},children:[],appendChild(child){this.children.push(child);},addEventListener(type,fn){this.events[type]=fn;},focus(){},selectionStart:0,selectionEnd:0});return elements.get(id);}
element('canonical-data').textContent=JSON.stringify({testheader:{label:'Runs',sql:'SELECT SERIALNUMBER FROM testheader_v WHERE SERIALNUMBER = :sn',binds:{sn:'S32-2GVT91'}}});
element('query-schema').textContent=JSON.stringify({testheader:{view:'testheader_v',columns:['SERIALNUMBER','VALUE']}});
element('queryLimit').value='500';element('queryTimeout').value='15';element('queryTimeout').max='30';element('resultPageSize').value='50';
const storage=new Map();const ctx={console,URL,Blob,setTimeout,localStorage:{getItem:key=>storage.get(key)||null,setItem:(key,value)=>storage.set(key,value)},prompt:()=>null,document:{getElementById:element,querySelectorAll:()=>[],createElement:tag=>element('created'+Math.random()),body:{appendChild(){}}},MTDS:{post:async(path,body)=>{requests.push({path,body});if(fail)throw new Error('Query timed out');return {rows:Array.from({length:120},(_,i)=>({SERIALNUMBER:'SN-'+i,VALUE:i})),columns:['SERIALNUMBER','VALUE'],elapsed_ms:123,row_cap:500,capped:false,unused_binds:[]};},renderGrid:(mount,opts)=>{ctx.rendered=opts;},toast(){}}};
vm.createContext(ctx);vm.runInContext(source,ctx);
(async()=>{
 assert.equal(requests.length,0,'Page must not execute automatically');
 await vm.runInContext('run()',ctx);
 assert.equal(requests.length,1);assert.equal(requests[0].body.binds.sn,'S32-2GVT91');
 assert.equal(ctx.rendered.rows.length,50);assert.equal(element('exportCsv').disabled,false);
 element('resultFilter').value='SN-119';element('resultFilter').events.input();assert.equal(ctx.rendered.rows.length,1);
 assert.equal(ctx.rendered.rows[0].VALUE,119);
 const csv=vm.runInContext("csvText([{'a,b':'line1\\nline2',quote:'a\"b'}],['a,b','quote'])",ctx);
 assert.equal(csv.charCodeAt(0),0xfeff);assert(csv.includes('"a,b"'));assert(csv.includes('a""b'));
 element('resultFilter').value='';fail=true;await vm.runInContext('run()',ctx);
 assert.equal(element('exportCsv').disabled,true);assert.equal(vm.runInContext('queryRows.length',ctx),0);
 assert(element('result').textContent.includes('Query timed out'));assert.equal(element('runBtn').disabled,false);
 element('binds').value='broken json';await vm.runInContext('run()',ctx);assert.equal(requests.length,2);
 assert(element('validity').textContent.includes('valid JSON'));
 console.log('Custom Query UI: no auto-run, typed binds, paging/filtering, CSV quoting, stale-result clearing and error recovery passed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
