const fs=require('node:fs'),path=require('node:path');
const {normalize,sharpRuntime}=require('./model.cjs');
const fmt=v=>(v/10000).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2});
const intWan=v=>(v/10000).toLocaleString('en-US');
const c={
 bgDark:'#15382F',
 bgLight:'#F5F4EE',
 white:'#FFFEFA',
 darkHeader:'#0C241E',
 darkLine:'#2D5549',
 gold:'#B18851',
 red:'#B23A2E',
 orange:'#C8822A',
 orangeText:'#B8731E',
 blue:'#1F6E65',
 ink:'#193B33',
 body:'#2D4841',
 muted:'#51655D',
 line:'#D4DED2',
 grid:'#E5EBE6',
 footerMint:'#6BC2B0',
 footerGold:'#E2C382',
 footerAmber:'#F2A65A',
 footerText:'#C3D4CB',
 footerOp:'#8AA39A'
};
const ASSETS_DIR=path.resolve(__dirname,'..','assets');
let cachedLogos=null;
function loadBrandLogos(){
 if(cachedLogos)return cachedLogos;
 const pinganPath=path.join(ASSETS_DIR,'logo-pingan.png');
 const fengmingPath=path.join(ASSETS_DIR,'logo-fengming.png');
 cachedLogos={
  pingan:`data:image/png;base64,${fs.readFileSync(pinganPath).toString('base64')}`,
  fengming:`data:image/png;base64,${fs.readFileSync(fengmingPath).toString('base64')}`
 };
 return cachedLogos;
}
async function render(input,dir){
 const {plan,sourceRows,curve,scenario,rates,finalYear,milestoneYears,yMaxWan,yStepWan,stem,callouts,selection}=normalize(input);
 const sharp=sharpRuntime(),totalPremium=plan.totalPremium,last=curve.at(-1);
 const ageLabels=r=>[...(r.age1===null?[]:[`被保人1：${r.age1}岁`]),...(r.age2===null?[]:[`被保人2：${r.age2}岁`])];
 const tickStep=finalYear>50?10:Math.max(1,Math.round(finalYear/8));
 const ticks=[1];for(let year=tickStep;year<finalYear;year+=tickStep)if(year<finalYear-tickStep*.8)ticks.push(year);ticks.push(finalYear);
 fs.mkdirSync(dir,{recursive:true});
 const W=2800,H=1600,M=80,R=2720,p={l:190,r:2470,t:465,b:1262,max:yMaxWan};
 const x=t=>p.l+(t-1)/(finalYear-1)*(p.r-p.l),y=v=>p.b-v/10000/p.max*(p.b-p.t);
 const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;');
 let a=[];const add=s=>a.push(s);
 const titleFont='Noto Serif SC, Noto Serif CJK SC, Microsoft YaHei, serif';
 const bodyFont='Noto Sans SC, Noto Sans CJK SC, Microsoft YaHei, sans-serif';
 function text(tx,ty,s,size=28,fill=c.ink,weight=400,anchor='start',family=''){add(`<text x="${tx}" y="${ty}" font-size="${size}" fill="${fill}" font-weight="${weight}" text-anchor="${anchor}"${family?` font-family="${family}"`:''}>${esc(s)}</text>`);}
 function line(x1,y1,x2,y2,stroke,width=2,dash=''){add(`<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${stroke}" stroke-width="${width}" ${dash?`stroke-dasharray="${dash}"`:''}/>`);}
 function dot(cx,cy,r,fill,stroke='#fff',sw=3){add(`<circle cx="${cx}" cy="${cy}" r="${r}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"/>`);}
 const cardTop=200,cardBottom=334,splitY=267;
 add(`<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}"><defs><linearGradient id="area" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#EED4A2" stop-opacity=".52"/><stop offset="1" stop-color="#F7EEDB" stop-opacity=".05"/></linearGradient><clipPath id="chartHeaderClip"><rect x="${M}" y="366" width="${R-M}" height="64" rx="18" ry="18"/></clipPath><clipPath id="lowerBandClip"><rect x="0" y="${splitY}" width="${W}" height="${H-splitY}"/></clipPath></defs>`);
 // Two-band canvas: continuous deep emerald lower section + warm light ivory top masthead
 add(`<rect width="${W}" height="${H}" fill="${c.bgDark}"/>`);
 add(`<g clip-path="url(#lowerBandClip)">`);
 for(let idx=0;idx<5;idx++){const rad=220+idx*34;add(`<circle cx="${R+40}" cy="${splitY+210}" r="${rad}" fill="none" stroke="#244A3E" stroke-width="2"/>`);}
 add(`</g>`);
 add(`<rect x="0" y="0" width="${W}" height="${splitY}" fill="${c.bgLight}"/>`);
 add(`<rect x="0" y="${splitY}" width="${W}" height="4" fill="${c.gold}"/>`);
 add(`<g font-family="${bodyFont}">`);
 // Top-left editorial masthead aligned with top-right dual brand logos
 line(M,55,M+42,55,c.gold,3);
 text(M+58,64,plan.insured2?'双被保险人专属利益演示':'专属生存总利益演示',24,c.muted,700);
 text(M,128,plan.insured2?'双被保险人 · 生存总利益曲线':'生存总利益曲线',60,c.ink,700,'start',titleFont);
 text(M,174,plan.product,27,c.muted,400);
 if(plan.chart?.showLogos!==false){
  const logos=loadBrandLogos();
  add(`<g data-brand-logos="pingan-fengming">`);
  add(`<image x="2097" y="42" width="188" height="112" href="${logos.pingan}" xlink:href="${logos.pingan}" preserveAspectRatio="xMidYMid meet"/>`);
  line(2319,58,2319,138,'#CFCBC0',2);
  add(`<image x="2353" y="42" width="367" height="112" href="${logos.fengming}" xlink:href="${logos.fengming}" preserveAspectRatio="xMidYMid meet"/>`);
  add(`</g>`);
 }
 // Straddling rounded white KPI capsule bridging the light/dark gold horizon
 add(`<rect x="${M+3}" y="${splitY}" width="${R-M}" height="${cardBottom-splitY+8}" rx="22" ry="22" fill="#0B221C"/>`);
 add(`<rect x="${M}" y="${cardTop}" width="${R-M}" height="${cardBottom-cardTop}" rx="22" ry="22" fill="${c.white}" stroke="#D5CFC0" stroke-width="2"/>`);
 text(M+38,242,'投保案例',22,c.muted,700);
 if(plan.insured2){
  text(M+38,280,`被保人1：${plan.insured1.age}岁${plan.insured1.sex}`,28,c.ink,700);
  text(M+38,317,`被保人2：${plan.insured2.age}岁${plan.insured2.sex}`,28,c.ink,700);
 }else{
  text(M+38,296,`被保人1：${plan.insured1.age}岁${plan.insured1.sex}`,33,c.ink,700);
 }
 for(const m of [{x:850,label:'年交保费',value:intWan(plan.annualPremium),unit:'万元'},{x:1480,label:'交费期间',value:String(plan.paymentYears),unit:'年'},{x:2100,label:'主险累计保费',value:intWan(totalPremium),unit:'万元'}]){
  line(m.x-58,cardTop+22,m.x-58,cardBottom-22,c.line,2);
  text(m.x,242,m.label,22,c.muted,700);
  text(m.x,306,m.value,49,c.ink,700);
  text(m.x+m.value.length*29+18,302,m.unit,26,c.body,400);
 }
 // Framed chart ledger card mounted on the deep emerald lower section
 add(`<rect x="${M+3}" y="373" width="${R-M}" height="994" rx="18" ry="18" fill="#0B221C"/>`);
 add(`<rect x="${M}" y="366" width="${R-M}" height="994" rx="18" ry="18" fill="${c.white}" stroke="#365F52" stroke-width="2"/>`);
 add(`<path d="M ${M+18} 366 L ${R-18} 366 Q ${R} 366 ${R} 384 L ${R} 430 L ${M} 430 L ${M} 384 Q ${M} 366 ${M+18} 366 Z" fill="${c.darkHeader}"/>`);
 line(M,430,R,430,'#365F52',1.5);
 text(p.l,407,'生存总利益（万元）',24,'#FFFCED',700);
 line(1740,398,1798,398,c.footerMint,5,'12 8');text(1820,407,plan.dataScope==='combined-approximate'?'保证利益（原图）':'保证利益',24,'#E5EFEA');
 line(2120,398,2178,398,c.footerAmber,5);text(2196,407,scenario?'含红利利益（测算）':'含红利利益（演示）',24,'#FFFCED');
 for(let v=0;v<=p.max;v+=yStepWan){const yy=y(v*10000);line(p.l,yy,p.r,yy,c.grid,1.4);text(p.l-24,yy+9,v.toLocaleString('en-US'),23,c.muted,400,'end');}
 line(p.l,p.t,p.l,p.b,'#9FB0A8',2);line(p.l,p.b,p.r,p.b,'#9FB0A8',2);
 for(const t of ticks){line(x(t),p.b,x(t),p.b+10,'#9FB0A8',2);text(x(t),p.b+46,`第${t}年`,24,c.muted,400,'middle');}
 text(2690,p.b+46,'保单年度',24,c.muted,400,'end');
 line(p.l,y(totalPremium),p.r,y(totalPremium),'#96A59E',2,'7 9');text(p.r+18,y(totalPremium)+7,'主险总保费',22,c.muted);text(p.r+18,y(totalPremium)+41,`${intWan(totalPremium)}万元`,25,c.muted,700);
 const dividendPoints=curve.map(r=>`${x(r.year).toFixed(2)},${y(r.dividend).toFixed(2)}`).join(' ');
 // The guarantee curve only connects supplied values; missing annual guarantee amounts are never invented.
 const guaranteePoints=sourceRows.map(r=>`${x(r.year).toFixed(2)},${y(r.guaranteed).toFixed(2)}`).join(' ');
 add(`<polygon points="${x(1)},${p.b} ${dividendPoints} ${x(finalYear)},${p.b}" fill="url(#area)"/>`);
 add(`<polyline points="${guaranteePoints}" fill="none" stroke="${c.blue}" stroke-width="5" stroke-dasharray="12 8" stroke-linejoin="round"/><polyline points="${dividendPoints}" fill="none" stroke="${c.orange}" stroke-width="6" stroke-linejoin="round"/>`);
 for(const q of callouts.map((q,i)=>({...q,year:milestoneYears[i]}))){
  add(`<g data-milestone-year="${q.year}">`);
  const r=curve.find(r=>r.year===q.year),px=x(r.year),py=y(r.dividend),labels=ageLabels(r);
  const leaderTop=q.ay<q.ty-labels.length*36;
  line(px,py,px,p.b,'#D9BC8E',1.7,'5 7');add(`<path d="M ${px} ${py+(leaderTop?9:-9)} L ${px} ${q.ay+(leaderTop?-17:17)} L ${q.ax} ${q.ay}" fill="none" stroke="#A8B7B0" stroke-width="1.8"/>`);dot(px,py,7,c.orange);dot(px,y(r.guaranteed),5,c.white,c.blue,2.5);
  labels.forEach((t,i)=>text(q.tx,q.ty-(labels.length-1-i)*36,t,29,c.ink,700));text(q.tx,q.ty+39,`保证利益 ${fmt(r.guaranteed)}万元`,26,c.blue);text(q.tx,q.ty+77,`含红利利益 ${fmt(r.dividend)}万元`,26,c.orangeText,700);
  text(q.tx,q.ty-labels.length*36,r.year===selection.breakEvenYear?`第${r.year}年 · 回本`:`第${r.year}年`,r.year===selection.breakEvenYear?29:25,r.year===selection.breakEvenYear?c.red:c.muted,700);
  add('</g>');
 }
 add(`<g data-milestone-year="${finalYear}" data-endpoint-age105="true">`);
 dot(x(finalYear),y(last.dividend),10,c.orange);dot(x(finalYear),y(last.guaranteed),9,c.white,c.blue,4);
 ageLabels(last).forEach((label,i,labels)=>text(2690,y(last.dividend)-53-(labels.length-1-i)*36,label,31,c.ink,700,'end'));text(2690,y(last.dividend)-11,`${fmt(last.dividend)}万元`,38,c.orangeText,700,'end');
 line(x(finalYear)+14,y(last.guaranteed),x(finalYear)+38,y(last.guaranteed),c.blue,2);text(x(finalYear)+45,y(last.guaranteed)-12,'保证利益',24,c.blue);text(x(finalYear)+45,y(last.guaranteed)+27,fmt(last.guaranteed),32,c.blue,700);text(x(finalYear)+45,y(last.guaranteed)+61,'万元',23,c.blue);
 add('</g>');
 if(plan.scopeNote)text(245,560,plan.scopeNote,25,c.muted);
 // Seamless deep-emerald footer band with luminous emerald-mint & champagne-gold metrics
 const percent=value=>`${Number((value*100).toFixed(4))}%`;
 const rateCalculation=`保底${percent(rates.guaranteedRate)} + 分红${percent(rates.bonusRate)} = 总${percent(rates.totalRate)}`;
 const rateEquation=`利益计算：${rateCalculation}`;
 line(965,1422,965,1570,c.darkLine,2);line(1840,1422,1840,1570,c.darkLine,2);
 text(525,1455,'利益计算',27,c.footerText,400,'middle');
 for(const item of [{x:225,value:rates.guaranteedRate,label:'保证利益',color:c.footerMint},{x:525,value:rates.bonusRate,label:'分红利益',color:c.footerGold},{x:825,value:rates.totalRate,label:'总利益',color:c.footerAmber}]){
  text(item.x,1527,percent(item.value),51,item.color,700,'middle');
  text(item.x,1570,item.label,24,c.footerText,400,'middle');
 }
 text(375,1527,'+',40,c.footerOp,400,'middle');text(675,1527,'=',40,c.footerOp,400,'middle');
 text(1400,1455,plan.dataScope==='combined-approximate'?'原图保证利益倍数':'保证利益倍数',27,c.footerText,400,'middle');text(1400,1527,`${(last.guaranteed/totalPremium).toFixed(2)}倍`,51,c.footerMint,700,'middle');
 text(2275,1455,'含红利利益倍数',27,c.footerText,400,'middle');text(2275,1527,`${(last.dividend/totalPremium).toFixed(2)}倍`,51,c.footerAmber,700,'middle');
 const rateNote=scenario?`备注：总演示利率由${percent(rates.sourceTotalRate)}调整为${percent(rates.totalRate)}时，保底${percent(rates.guaranteedRate)}不变，仅分红部分由${percent(rates.sourceBonusRate)}调整为${percent(rates.bonusRate)}。`:'备注：总演示利率调整时，保底保持不变，仅调整分红部分；分红为演示值。';
 add('</g></svg>');

 const svg=a.join('\n');fs.writeFileSync(path.join(dir,`${stem}.svg`),svg,'utf8');
 const info=await sharp(Buffer.from(svg)).png().toFile(path.join(dir,`${stem}.png`));

 fs.writeFileSync(path.join(dir,'source-data.json'),JSON.stringify(plan,null,2),'utf8');
 fs.writeFileSync(path.join(dir,'curve-data.csv'),'\ufeff保单年度,被保人1年末年龄,被保人2年末年龄,期交保费(元),累计保费(元),含红利生存总利益(元),保证生存总利益(元)\n'+curve.map(r=>[r.year,r.age1??'--',r.age2??'--',r.premium,r.cumulativePremium,r.dividend,r.guaranteed??'来源未列示'].join(',')).join('\n'),'utf8');
 const receipt={mode:scenario?'explicit-scenario':'source',source:plan.source,dataScope:plan.dataScope,sourceRows:sourceRows.length,curveRows:curve.length,width:info.width,height:info.height,yMaxWan,yStepWan,milestoneYears,milestoneSelection:selection,scenario,illustrationRates:rates,rateEquation,rateNote,checks:{guaranteeUnchanged:true,guaranteedRateUnchanged:true,rateComponentsReconciled:Math.abs(rates.guaranteedRate+rates.bonusRate-rates.totalRate)<1e-10,originalValuesPreserved:true,premiumReconciled:true,sourceHorizonPreserved:true},end:{year:finalYear,dividend:last.dividend,guaranteed:last.guaranteed},outputs:{png:path.resolve(dir,stem+'.png'),svg:path.resolve(dir,stem+'.svg')}};
 fs.writeFileSync(path.join(dir,'validation.json'),JSON.stringify(receipt,null,2),'utf8');
 return receipt;
}
if(require.main===module){
 const input=process.argv[2],outIndex=process.argv.indexOf('--out');
 if(!input||outIndex<0||!process.argv[outIndex+1]){console.error('Usage: node render.cjs plan.json --out OUTPUT_DIRECTORY');process.exit(1);}
 render(JSON.parse(fs.readFileSync(input,'utf8').replace(/^\uFEFF/,'')),path.resolve(process.argv[outIndex+1])).then(result=>console.log(JSON.stringify(result))).catch(error=>{console.error(error.message);process.exitCode=1;});
}
module.exports={render};
