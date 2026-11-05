// Execute the actual vendored libraries without network or a browser engine.
const assert=require('assert'),fs=require('fs'),vm=require('vm');
let networkCalls=0;
const document={createElement:()=>({style:{},addEventListener(){},removeEventListener(){}}),addEventListener(){},removeEventListener(){},documentElement:{style:{}},body:{}};
const sandbox={console,document,navigator:{userAgent:'Offline check'},setTimeout,clearTimeout,addEventListener(){},removeEventListener(){},getComputedStyle:()=>({getPropertyValue:()=>''}),fetch(){networkCalls++;throw new Error('Internet unavailable');},XMLHttpRequest:function(){networkCalls++;throw new Error('Internet unavailable');}};
sandbox.window=sandbox;sandbox.self=sandbox;document.defaultView=sandbox;
vm.createContext(sandbox);
for(const file of ['chart.umd.js','chartjs-adapter-date-fns.bundle.min.js','hammer.min.js','chartjs-plugin-zoom.min.js']){
 vm.runInContext(fs.readFileSync('app/static/vendor/'+file,'utf8'),sandbox,{filename:file});
}
assert.equal(sandbox.Chart.version,'4.4.1');assert.equal(typeof sandbox.Hammer.Manager,'function');assert(sandbox.Chart.registry.plugins.get('zoom'));
function canvas(){
 const canvas={width:640,height:320,style:{},ownerDocument:document,addEventListener(){},removeEventListener(){},getAttribute(){return null;},setAttribute(){},getBoundingClientRect:()=>({top:0,left:0,width:640,height:320})};
 const drawing={canvas,measureText:text=>({width:String(text).length*7}),getLineDash:()=>[],createLinearGradient:()=>({addColorStop(){}})};
 const context=new Proxy(drawing,{get:(target,key)=>key in target?target[key]:()=>{}});
 canvas.getContext=()=>context;return canvas;
}
for(const type of ['line','bar','doughnut','scatter']){
 const chart=new sandbox.Chart(canvas(),{type,platform:sandbox.Chart.BasicPlatform,data:{labels:['A','B'],datasets:[{data:type==='scatter'?[{x:1,y:2},{x:2,y:3}]:[2,3]}]},options:{responsive:false,animation:false}});
 assert.equal(chart.data.datasets[0].data.length,2);chart.destroy();
}
const trend=new sandbox.Chart(canvas(),{type:'line',platform:sandbox.Chart.BasicPlatform,data:{datasets:[{data:[{x:Date.parse('2026-11-01T00:00:00Z'),y:1},{x:Date.parse('2026-11-02T00:00:00Z'),y:2}]}]},options:{responsive:false,animation:false,parsing:false,scales:{x:{type:'time'}}}});
assert.equal(trend.scales.x.type,'time');assert.equal(typeof trend.zoom,'function');assert.equal(typeof trend.pan,'function');trend.zoom(1.1);trend.resetZoom();trend.destroy();
assert.equal(networkCalls,0);console.log('Offline chart libraries: line/bar/doughnut/scatter, date adapter, zoom/reset and zero network requests passed.');
