const test=require('node:test');
const assert=require('node:assert/strict');
const {normalize}=require('./model.cjs');
function fixture(age1=46,age2=24,endYear=105-age2){
 return {product:'Synthetic test plan',source:'synthetic-test-only',unit:'元',dataScope:'main',insured1:{age:age1,sex:'女性'},insured2:{age:age2,sex:'女性'},annualPremium:100,paymentYears:8,totalPremium:800,illustrationRates:{guaranteedRate:.0175,totalRate:.03,source:'Synthetic regression fixture, not customer benefit data'},rows:Array.from({length:endYear},(_,i)=>{const year=i+1;return {year,dividend:year<10?year*30:801*1.03**(year-10),guaranteed:year<10?year*20:700*1.0175**(year-10)};}),chart:{stem:'synthetic-decade-milestones'}};
}
test('label every ten years from break-even, retaining both exact age-105 years',()=>{
 const model=normalize(fixture());
 assert.deepEqual(model.milestoneYears,[10,20,30,40,50,59,70,81]);
 assert.equal(model.callouts.length,model.milestoneYears.length-1);
 assert.deepEqual(model.selection.skippedDecadeYears.map(r=>r.year),[60,80]);
});
test('distance exactly 3 is skipped; distance 4 is retained',()=>{
 const m=normalize(fixture(52,24));
 assert(!m.milestoneYears.includes(50));
 assert(m.milestoneYears.includes(40));
 assert(m.milestoneYears.includes(53));
 assert(m.selection.skippedDecadeYears.some(r=>r.year===50&&r.nearFixedYears.includes(53)));
 const four=normalize(fixture(51,24));
 assert(four.milestoneYears.includes(50)&&four.milestoneYears.includes(54));
});
test('two close fixed age-105 events are both preserved, not moved or rejected',()=>{
 const m=normalize(fixture(26,24));
 assert(m.milestoneYears.includes(79)&&m.milestoneYears.includes(81));
 assert(!m.milestoneYears.includes(80));
 assert.equal(m.selection.endpointIsAge105,true);
 assert.deepEqual(m.selection.requiredYears,[10,79,81]);
});
test('endpoint is an age-105 event and is never an extra fixed event',()=>{
 const m=normalize(fixture());
 assert.equal(m.selection.requiredYears.filter(y=>y===81).length,1);
 assert.equal(m.milestoneYears.filter(y=>y===81).length,1);
 assert.throws(()=>normalize(fixture(46,24,80)),/endpoint.*not an insured age-105/);
});
test('decades are anchored at actual break-even, not round-number policy years',()=>{
 const p=fixture();
 p.rows.forEach(r=>{r.dividend=r.year<6?r.year*30:801*1.03**(r.year-6);});
 const m=normalize(p);
 assert.deepEqual(m.milestoneYears,[6,16,26,36,46,59,66,76,81]);
});
test('missing a required decade source row cannot be replaced with interpolation',()=>{
 const p=fixture();p.rows=p.rows.filter(r=>r.year!==20);
 assert.throws(()=>normalize(p),/Missing source benefits for ten-year milestone 20/);
});
test('old five-node overrides cannot suppress the new cadence',()=>{
 const p=fixture();p.chart.milestoneYears=[10,26,42,59,81];
 assert.throws(()=>normalize(p),/ten-year cadence/);
});
test('single insured and coincident age-105 events have no duplicate endpoint',()=>{
 const single=fixture(50,24,55);delete single.insured2;
 assert.deepEqual(normalize(single).milestoneYears,[10,20,30,40,50,55]);
 const coincident=normalize(fixture(24,24));
 assert.equal(coincident.milestoneYears.filter(y=>y===81).length,1);
 assert.equal(coincident.selection.age105Years.length,2);
});
test('every selected node is actually labelled in the rendered SVG',async()=>{
 const fs=require('node:fs'),path=require('node:path');
 const {render}=require('./render.cjs');
 const dir=fs.mkdtempSync(path.join(process.env.TMPDIR,'decade-render-test-'));
 try{
  const receipt=await render(fixture(),dir);
  const svg=fs.readFileSync(receipt.outputs.svg,'utf8');
  const actual=[...svg.matchAll(/data-milestone-year="(\d+)"/g)].map(m=>Number(m[1]));
  assert.deepEqual(actual,receipt.milestoneYears);
  for(const y of receipt.milestoneYears.slice(0,-1))assert(svg.includes(`第${y}年`));
 }finally{fs.rmSync(dir,{recursive:true,force:true});}
});
test('a fixed age-105 event before break-even is still preserved',()=>{
 const m=normalize(fixture(100,24));
 assert.deepEqual(m.milestoneYears,[5,10,20,30,40,50,60,70,81]);
 assert.equal(m.selection.decadeAnchorYear,10);
 assert(m.selection.requiredYears.includes(5));
});
module.exports={fixture};
