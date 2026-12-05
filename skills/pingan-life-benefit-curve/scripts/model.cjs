const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {chooseMilestones}=require('./milestones.cjs');
function sharpRuntime(){
 const roots=[process.env.CODEX_NODE_MODULES,path.join(path.dirname(process.execPath),'node_modules'),path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules')].filter(Boolean);
 try{return require('sharp');}catch{}
 for(const root of roots){try{return require(path.join(root,'sharp'));}catch{}}
 throw Error('sharp unavailable. Resolve the app workspace dependencies or set CODEX_NODE_MODULES to its node_modules directory.');
}
function assert(ok,message){if(!ok)throw Error(message);}
function normalize(input){
 const p=structuredClone(input);
 assert(p.unit==='元','Input unit must explicitly be 元');
 assert(typeof p.product==='string'&&p.product.trim(),'Missing current product');
 assert(typeof p.source==='string'&&p.source.trim(),'Missing current source');
 assert(!Object.hasOwn(p,'growthRate'),'Top-level growthRate is forbidden; default uses source values');
 assert(['main','combined-approximate'].includes(p.dataScope),'Declare main or combined-approximate dataScope');
 if(p.dataScope==='combined-approximate')assert(typeof p.scopeNote==='string'&&p.scopeNote.trim(),'Combined benefits require a visible scopeNote');
 for(const k of ['annualPremium','totalPremium'])assert(Number.isFinite(p[k])&&p[k]>0,`Invalid ${k}`);
 assert(Number.isInteger(p.paymentYears)&&p.paymentYears>0,'Invalid paymentYears');
 assert(Math.abs(p.annualPremium*p.paymentYears-p.totalPremium)<.01,'Premium reconciliation failed');
 assert(p.insured1,'Missing insured1');
 for(const i of [p.insured1,p.insured2].filter(Boolean))assert(Number.isInteger(i.age)&&i.age>=0&&i.age<=105&&typeof i.sex==='string'&&i.sex.trim(),'Invalid insured age/sex');
 assert(Array.isArray(p.rows)&&p.rows.length>=5,'At least five source rows are required');
 let previous=0;
 const sourceRows=p.rows.map(r=>{
  assert(Number.isInteger(r.year)&&r.year>previous,'Source years must be unique and ascending');previous=r.year;
  for(const k of ['dividend','guaranteed'])assert(Number.isFinite(r[k])&&r[k]>=0,`Invalid ${k} at year ${r.year}`);
  for(const [key,expected]of [['premium',r.year<=p.paymentYears?p.annualPremium:0],['cumulativePremium',Math.min(r.year,p.paymentYears)*p.annualPremium]])if(Object.hasOwn(r,key))assert(Math.abs(r[key]-expected)<.01,`${key} mismatch at year ${r.year}`);
  for(const [key,person]of [['age1',p.insured1],['age2',p.insured2]])if(Object.hasOwn(r,key)){
   const expected=person?person.age+r.year:null;
   assert(r[key]===expected||(key==='age1'&&expected>105&&r[key]===null),`${key} mismatch at year ${r.year}`);
  }
  return r;
 });
 assert(sourceRows[0].year===1,'Source must start at policy year 1');
 const finalYear=sourceRows.at(-1).year;
 assert(finalYear>=p.paymentYears,'Source ends before payment period');
 const ages=year=>({age1:p.insured1.age+year<=105?p.insured1.age+year:null,age2:p.insured2?p.insured2.age+year:null});
 const makeRow=(r,dividend)=>({...r,...ages(r.year),premium:r.year<=p.paymentYears?p.annualPremium:0,cumulativePremium:Math.min(r.year,p.paymentYears)*p.annualPremium,dividend});
 let curve;
 const scenario=p.scenario??null;
 const sourceRates=p.illustrationRates;
 assert(sourceRates&&Number.isFinite(sourceRates.guaranteedRate)&&sourceRates.guaranteedRate>=0&&Number.isFinite(sourceRates.totalRate)&&sourceRates.totalRate>=sourceRates.guaranteedRate,'Missing or invalid source illustrationRates');
 assert(typeof sourceRates.source==='string'&&sourceRates.source.trim(),'Illustration rates require a verified source');
 const totalRate=scenario?scenario.growthRate:sourceRates.totalRate;
 assert(Number.isFinite(totalRate)&&totalRate>=sourceRates.guaranteedRate,'Total illustration rate must be at least the unchanged guaranteed rate');
 const rates={guaranteedRate:sourceRates.guaranteedRate,totalRate,bonusRate:Number((totalRate-sourceRates.guaranteedRate).toFixed(12)),sourceTotalRate:sourceRates.totalRate,sourceBonusRate:Number((sourceRates.totalRate-sourceRates.guaranteedRate).toFixed(12)),source:sourceRates.source};
 if(scenario){
  assert(Number.isFinite(scenario.growthRate)&&scenario.growthRate>=0,'Invalid explicit growth rate');
  assert(typeof scenario.userRequest==='string'&&scenario.userRequest.trim(),'Scenario requires current user request');
  assert(typeof scenario.baseReason==='string'&&scenario.baseReason.trim(),'Scenario requires verified baseReason');
  assert(Number.isInteger(scenario.baseYear)&&scenario.baseYear>=1&&scenario.baseYear<finalYear,'Invalid baseYear');
  const base=sourceRows.find(r=>r.year===scenario.baseYear);
  assert(base,'Missing base-year source');
  for(let year=1;year<=scenario.baseYear;year++)assert(sourceRows.some(r=>r.year===year),`Missing original early year ${year}`);
  curve=Array.from({length:finalYear},(_,idx)=>{
   const year=idx+1,r=sourceRows.find(r=>r.year===year);
   return makeRow(r??{year,guaranteed:null},year<=scenario.baseYear?r.dividend:base.dividend*Math.pow(1+scenario.growthRate,year-scenario.baseYear));
  });
  for(let i=scenario.baseYear;i<curve.length;i++)assert(Math.abs(curve[i].dividend/curve[i-1].dividend-1-scenario.growthRate)<1e-10,'Compound growth validation failed');
 }else curve=sourceRows.map(r=>makeRow(r,r.dividend));
 for(const r of curve){const s=sourceRows.find(s=>s.year===r.year);assert(r.guaranteed===(s?.guaranteed??null),'Guarantee source changed');if(!scenario||r.year<=scenario.baseYear)assert(r.dividend===s.dividend,'Source dividend changed');}
 const chart=p.chart??{};

 const peak=Math.max(p.totalPremium,...curve.map(r=>r.dividend),...sourceRows.map(r=>r.guaranteed))/10000;
 const nice=value=>{const power=10**Math.floor(Math.log10(value));return [1,2,2.5,5,10].find(n=>n*power>=value)*power;};
 const yStepWan=chart.yStepWan??nice(peak*1.2/8),yMaxWan=chart.yMaxWan??Math.ceil(peak*1.2/yStepWan)*yStepWan;
 assert(Number.isFinite(yMaxWan)&&yMaxWan>=peak&&Number.isFinite(yStepWan)&&yStepWan>0&&yMaxWan/yStepWan<=20,'Invalid or truncated Y axis');
 const {milestoneYears,callouts,selection}=chooseMilestones({plan:p,sourceRows,curve,finalYear,chart:{...chart,yMaxWan,yStepWan}});
 const stem=chart.stem??`${p.caseName??'增额寿'}_${p.paymentYears}年交_${scenario?Number((scenario.growthRate*100).toFixed(6))+'%测算':'计划书原值'}利益曲线`;
 assert(stem&&!/[\\/:*?"<>|]/.test(stem)&&stem!=='.'&&stem!=='..','Invalid output stem');
 return {plan:p,sourceRows,curve,scenario,rates,finalYear,milestoneYears,yMaxWan,yStepWan,stem,callouts,selection};
}
module.exports={sharpRuntime,normalize};
