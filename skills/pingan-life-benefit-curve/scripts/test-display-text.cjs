const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {render}=require('./render.cjs');
function checkDisplay(svg,plan,scenario){
 const nodes=Array.from(svg.matchAll(/<text\b[^>]*>([\s\S]*?)<\/text>/g),m=>m[1]);
 const esc=s=>s.replaceAll('&','&amp;').replaceAll('<','&lt;');
 assert(nodes.includes(esc(plan.product)),'Subtitle must contain only the product name');
 assert(!nodes.some(t=>/[｜|]\s*\d+年交方案/.test(t)),'Subtitle must not append a payment-plan suffix');
 assert(!svg.includes('交费期结束'),'Remove payment-end commentary');
 assert(!svg.includes('利益按计划书原值演示'),'Remove original-value commentary');
 assert(svg.includes('交费期间'),'Preserve the structured premium information');
 assert(svg.includes('主险累计保费'),'Preserve premium totals');
 assert(svg.includes('含红利利益（'+(scenario?'测算':'演示')+'）'),'Keep the correct illustration legend');
 if(scenario){
  const label=`第${scenario.baseYear+1}年起按${Number((scenario.growthRate*100).toFixed(6))}%年复利测算`;
  assert(nodes.includes(label),'Explicit scenarios must retain the starting-year/rate disclosure');
 }else assert(!svg.includes('年复利测算'),'Source mode must not add a growth-rate assumption');
}
async function main(){
 const input=process.argv[2],i=process.argv.indexOf('--out');
 assert(input&&i>=0&&process.argv[i+1],'Usage: node test-display-text.cjs PLAN.json --out OUTPUT');
 const plan=JSON.parse(fs.readFileSync(input,'utf8').replace(/^\uFEFF/,''));
 const out=path.resolve(process.argv[i+1]);
 const source=structuredClone(plan);delete source.scenario;
 const sourceResult=await render(source,path.join(out,'source'));
 checkDisplay(fs.readFileSync(sourceResult.outputs.svg,'utf8'),source,null);
 const scenario=structuredClone(source);
 const baseYear=Math.min(10,source.rows.at(-1).year-1);
 scenario.scenario={growthRate:.032,baseYear,userRequest:'Automated test only: explicit 3.2% scenario',baseReason:'Automated display test; not a customer-requested projection'};
 const modeled=await render(scenario,path.join(out,'scenario-test-only'));
 checkDisplay(fs.readFileSync(modeled.outputs.svg,'utf8'),scenario,scenario.scenario);
 assert.equal(sourceResult.sourceRows,source.rows.length);
 assert.equal(sourceResult.curveRows,source.rows.length);
 assert.equal(sourceResult.end.guaranteed,source.rows.at(-1).guaranteed);
 assert.equal(sourceResult.end.dividend,source.rows.at(-1).dividend);
 assert.equal(modeled.end.guaranteed,source.rows.at(-1).guaranteed);
 const result={passed:true,cases:['source-display','explicit-scenario-display'],originalRows:sourceResult.sourceRows,guaranteeUnchanged:true,originalValuesPreserved:true,sourceOutput:sourceResult.outputs};
 fs.writeFileSync(path.join(out,'display-text-test-results.json'),JSON.stringify(result,null,2),'utf8');
 console.log(JSON.stringify(result));
}
if(require.main===module)main().catch(e=>{console.error(e.stack);process.exitCode=1;});
module.exports={checkDisplay};
