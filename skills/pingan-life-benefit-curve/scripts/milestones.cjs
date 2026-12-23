function assert(ok,message){if(!ok)throw Error(message);}
const clamp=(value,min,max)=>Math.max(min,Math.min(max,value));
function chooseMilestones({plan,sourceRows,curve,finalYear,chart={}}){
 const breakEven=curve.find(r=>r.dividend>=r.cumulativePremium);
 assert(breakEven,'No break-even year exists in the supplied illustration');
 for(let year=1;year<=breakEven.year;year++)assert(curve.some(r=>r.year===year),`Missing exact break-even data: supply annual rows through year ${breakEven.year}`);
 const age105Years=[plan.insured1,plan.insured2].filter(Boolean).map((person,index)=>({insured:index+1,year:105-person.age}));
 // The source endpoint is one insured's exact age-105 event, not an extra event.
 assert(age105Years.some(event=>event.year===finalYear),`Source endpoint ${finalYear} is not an insured age-105 year; supply the complete plan through its actual age-105 endpoint, do not extrapolate`);
 for(const event of age105Years){
  assert(event.year>=1&&event.year<=finalYear,`Insured ${event.insured} age-105 year ${event.year} is outside the source range 1-${finalYear}; cannot satisfy all required milestones`);
  assert(sourceRows.some(r=>r.year===event.year),`Missing source benefits for insured ${event.insured} at age 105 (policy year ${event.year}); supply that exact row, do not use a nearby year`);
 }
 const required=[...new Set([breakEven.year,...age105Years.map(event=>event.year)])].sort((a,b)=>a-b);
 const available=new Set(sourceRows.map(r=>r.year));
 assert(required.every(year=>available.has(year)),'Required milestones need source-listed benefit amounts');
 const decadeYears=[],skippedDecadeYears=[];
 for(let year=breakEven.year+10;year<=finalYear;year+=10){
  const near=required.filter(fixed=>Math.abs(fixed-year)<=3);
  if(near.length){skippedDecadeYears.push({year,nearFixedYears:near,reason:'within 3 years (inclusive) of a fixed milestone'});continue;}
  assert(available.has(year),`Missing source benefits for ten-year milestone ${year}; supply that exact row, do not interpolate guaranteed benefits`);
  decadeYears.push(year);
 }
 const years=[...new Set([...required,...decadeYears])].sort((a,b)=>a-b);
 if(chart.milestoneYears){
  assert(Array.isArray(chart.milestoneYears)&&JSON.stringify(chart.milestoneYears)===JSON.stringify(years),'Milestones must follow the break-even + ten-year cadence and include both age-105 events; an old fixed-five array cannot override this rule');
 }
 const interior=years.filter(year=>year!==finalYear);
 // Labels use three staggered lanes rather than a fixed set of four callouts.
 const yMax=chart.yMaxWan??Math.max(...curve.map(r=>r.dividend/10000))*1.2;
 const y=value=>1262-value/10000/yMax*847;
 const last=curve.at(-1);
 const boxes=[{left:2310,right:2720,top:y(last.dividend)-105,bottom:y(last.dividend)+5},{left:2500,right:2720,top:y(last.guaranteed)-40,bottom:y(last.guaranteed)+72}];
 const crossesCurve=box=>['dividend','guaranteed'].some(key=>{
  const points=curve.filter(r=>r[key]!==null).map(r=>({x:190+(r.year-1)/(finalYear-1)*2280,y:y(r[key])}));
  return points.slice(1).some((b,i)=>{
   const a=points[i],left=Math.max(a.x,box.left-12),right=Math.min(b.x,box.right+12);
   if(left>right)return false;
   const yl=a.y+(b.y-a.y)*(left-a.x)/(b.x-a.x),yr=a.y+(b.y-a.y)*(right-a.x)/(b.x-a.x);
   return Math.min(yl,yr)<=box.bottom+12&&Math.max(yl,yr)>=box.top-12;
  });
 });
 const callouts=chart.callouts??interior.map((year,index)=>{
  const px=190+(year-1)/(finalYear-1)*2280;
  const fallbackX=Array.from({length:31},(_,i)=>clamp(245+i*60,245,2070)).sort((a,b)=>Math.abs(a+175-px)-Math.abs(b+175-px));
  const horizontal=[...new Set([px-170,px-340,px+15,px-80,px-520,...fallbackX].map(value=>clamp(value,245,2070)))];
  const row=curve.find(r=>r.year===year);
  const count=(row.age1===null?0:1)+(row.age2===null?0:1);
  const topOffset=Math.max(1,count)*36+24;
  const candidates=[1000,770,540];
  const ordered=[...new Set([candidates[index%3],...candidates.filter((_,i)=>i!==index%3),...Array.from({length:22},(_,i)=>530+i*30)])];
  const intersects=(a,b)=>a.left<b.right+18&&a.right+18>b.left&&a.top<b.bottom+18&&a.bottom+18>b.top;
  let selected;
  for(const tx of horizontal){
   for(const ty of ordered){
    const box={left:tx,right:tx+385,top:ty-topOffset,bottom:ty+88};
    if(box.top>=425&&box.bottom<=1240&&!boxes.some(other=>intersects(box,other))&&!crossesCurve(box)){
     const below=y(row.dividend)<box.top;
     selected={tx,ty,ax:tx+175,ay:below?box.top-18:box.bottom+10,box};break;
    }
   }
   if(selected)break;
  }
  assert(selected,`Unable to place labels for policy year ${year} without overlap; specify chart.callouts for all ${interior.length} non-endpoint milestones`);
  boxes.push(selected.box);
  return {tx:selected.tx,ty:selected.ty,ax:selected.ax,ay:selected.ay};
 });
 assert(callouts.length===interior.length&&callouts.every(q=>['tx','ty','ax','ay'].every(key=>Number.isFinite(q[key]))),`Invalid callout positions: expected ${interior.length} non-endpoint labels`);
 const gaps=years.slice(1).map((year,index)=>year-years[index]);
 return {milestoneYears:years,callouts,selection:{breakEvenYear:breakEven.year,breakEvenBasis:'含红利生存总利益首次达到累计已交保费（按当前原值或指定测算情景）',age105Years,requiredYears:required,endpointYear:finalYear,endpointIsAge105:true,decadeAnchorYear:breakEven.year,decadeIntervalYears:10,fixedProximityExclusionYears:3,decadeYears,skippedDecadeYears,gaps,minimumGapYears:gaps.length?Math.min(...gaps):null,selectionRule:'exact break-even and both age-105 events, plus every 10 years from break-even unless within 3 years inclusive of a fixed event'}};
}
module.exports={chooseMilestones};
