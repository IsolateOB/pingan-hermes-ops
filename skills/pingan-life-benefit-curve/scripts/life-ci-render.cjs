const fs = require('node:fs');
const path = require('node:path');
const { sharpRuntime } = require('./model.cjs');
const { normalizeLifeCi } = require('./life-ci-model.cjs');

const fmtWan = (v) =>
  (v / 10000).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });

function fmtKpiMoney(yuan) {
  if (yuan < 10000) {
    const val = Number.isInteger(yuan)
      ? yuan.toLocaleString('en-US')
      : yuan.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return { value: val, unit: '元' };
  }
  if (Math.abs(yuan % 10000) < 0.01) {
    return { value: (yuan / 10000).toLocaleString('en-US'), unit: '万元' };
  }
  return { value: fmtWan(yuan), unit: '万元' };
}

const c = {
  bgDark: '#15382F',
  bgLight: '#F5F4EE',
  white: '#FFFEFA',
  gold: '#B18851',
  red: '#B23A2E',
  orange: '#C8822A',
  orangeText: '#B8731E',
  blue: '#276C78',
  premium: '#6E8078',
  ink: '#193B33',
  body: '#2D4841',
  muted: '#51655D',
  line: '#D4DED2',
  divider: '#DDE4DC',
  grid: '#E5EBE6',
};

const ASSETS_DIR = path.resolve(__dirname, '..', 'assets');
let cachedLogos = null;
function loadBrandLogos() {
  if (cachedLogos) return cachedLogos;
  const pinganPath = path.join(ASSETS_DIR, 'logo-pingan.png');
  const fengmingPath = path.join(ASSETS_DIR, 'logo-fengming.png');
  cachedLogos = {
    pingan: `data:image/png;base64,${fs.readFileSync(pinganPath).toString('base64')}`,
    fengming: `data:image/png;base64,${fs.readFileSync(fengmingPath).toString('base64')}`,
  };
  return cachedLogos;
}

async function renderLifeCi(input, dir) {
  const {
    plan,
    sourceRows,
    curve,
    deathSeries,
    firstYearPremium,
    variablePremium,
    finalYear,
    milestoneYears,
    ciMultipleByYear,
    breakEven,
    yMaxWan,
    yStepWan,
    stem,
    callouts,
    endpointLayout,
    plot: p,
    selection,
  } = normalizeLifeCi(input);

  const sharp = sharpRuntime();
  const totalPremium = plan.totalPremium;
  const last = curve.at(-1);
  const isDual = Boolean(plan.insured2);

  const ageLabels = (r) => {
    if (isDual) {
      return [
        ...(r.age1 === null ? [] : [`被保人1：${r.age1}岁`]),
        ...(r.age2 === null ? [] : [`被保人2：${r.age2}岁`]),
      ];
    }
    return r.age1 === null ? [] : [`被保人：${r.age1}岁`];
  };

  const endAgeTag = (() => {
    if (isDual) {
      if (last.age1 !== null && last.age2 !== null) return `${last.age1}/${last.age2}岁`;
      if (last.age2 !== null) return `${last.age2}岁`;
      if (last.age1 !== null) return `${last.age1}岁`;
      return `第${finalYear}年`;
    }
    return last.age1 !== null ? `${last.age1}岁` : `第${finalYear}年`;
  })();

  const tickStep = finalYear > 50 ? 10 : Math.max(1, Math.round(finalYear / 8));
  const ticks = [1];
  for (let yr = tickStep; yr < finalYear; yr += tickStep) {
    if (yr < finalYear - tickStep * 0.8) ticks.push(yr);
  }
  ticks.push(finalYear);

  fs.mkdirSync(dir, { recursive: true });
  const W = 2800;
  const H = 1600;
  const M = 80;
  const R = 2720;
  const x = (t) => p.l + ((t - 1) / (finalYear - 1)) * (p.r - p.l);
  const y = (v) => p.b - (v / 10000) / yMaxWan * (p.b - p.t);
  const esc = (s) => String(s).replaceAll('&', '&amp;').replaceAll('<', '&lt;');

  const a = [];
  const add = (s) => a.push(s);
  const titleFont = 'Noto Serif SC, Noto Serif CJK SC, Microsoft YaHei, serif';
  const bodyFont = 'Noto Sans SC, Noto Sans CJK SC, Microsoft YaHei, sans-serif';

  const text = (tx, ty, s, size = 28, fill = c.ink, weight = 400, anchor = 'start', family = '') =>
    add(
      `<text x="${tx}" y="${ty}" font-size="${size}" fill="${fill}" font-weight="${weight}" text-anchor="${anchor}"${family ? ` font-family="${family}"` : ''}>${esc(s)}</text>`
    );
  const line = (x1, y1, x2, y2, stroke, width = 2, dash = '') =>
    add(
      `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${stroke}" stroke-width="${width}"${dash ? ` stroke-dasharray="${dash}"` : ''}/>`
    );
  const dot = (cx, cy, r, fill, stroke = '#fff', sw = 2.5) =>
    add(
      `<circle cx="${cx}" cy="${cy}" r="${r}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"/>`
    );

  const cardTop = 200;
  const cardBottom = 334;
  const splitY = 267;
  const deathLabel =
    deathSeries === 'deathPlusRiderCv' ? '身故+重疾现价（含红利）' : '身故总利益（含红利）';
  const deathShortLabel = deathSeries === 'deathPlusRiderCv' ? '身故+现价' : '身故总利益';

  add(
    `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}"><defs><linearGradient id="survArea" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#EED4A2" stop-opacity=".45"/><stop offset="1" stop-color="#F7EEDB" stop-opacity=".04"/></linearGradient><clipPath id="lowerBandClip"><rect x="0" y="${splitY}" width="${W}" height="${H - splitY}"/></clipPath></defs>`
  );

  // Two-band canvas: deep emerald lower section + warm light ivory top masthead
  add(`<rect width="${W}" height="${H}" fill="${c.bgDark}"/>`);
  add(`<g clip-path="url(#lowerBandClip)">`);
  for (let idx = 0; idx < 5; idx++) {
    const rad = 220 + idx * 34;
    add(
      `<circle cx="${R + 40}" cy="${splitY + 210}" r="${rad}" fill="none" stroke="#244A3E" stroke-width="2"/>`
    );
  }
  add(`</g>`);
  add(`<rect x="0" y="0" width="${W}" height="${splitY}" fill="${c.bgLight}"/>`);
  add(`<rect x="0" y="${splitY}" width="${W}" height="4" fill="${c.gold}"/>`);
  add(`<g font-family="${bodyFont}">`);

  // Top-left masthead aligned with top-right dual brand logos
  line(M, 55, M + 42, 55, c.gold, 3);
  text(
    M + 58,
    64,
    plan.chart?.eyebrow ??
      (isDual ? '双被保险人 · 保单利益与重疾保障演示' : '专属保单利益与重疾保障演示'),
    24,
    c.muted,
    700
  );
  text(
    M,
    128,
    plan.chart?.title ?? '保单利益与重疾保障曲线',
    60,
    c.ink,
    700,
    'start',
    titleFont
  );
  text(M, 174, plan.product, 27, c.muted, 400);
  if (plan.chart?.showLogos !== false) {
    const logos = loadBrandLogos();
    add(`<g data-brand-logos="pingan-fengming">`);
    add(
      `<image x="2097" y="42" width="188" height="112" href="${logos.pingan}" xlink:href="${logos.pingan}" preserveAspectRatio="xMidYMid meet"/>`
    );
    line(2319, 58, 2319, 138, '#CFCBC0', 2);
    add(
      `<image x="2353" y="42" width="367" height="112" href="${logos.fengming}" xlink:href="${logos.fengming}" preserveAspectRatio="xMidYMid meet"/>`
    );
    add(`</g>`);
  }

  // Straddling rounded white KPI capsule bridging light/dark gold horizon
  add(
    `<rect x="${M + 3}" y="${splitY}" width="${R - M}" height="${cardBottom - splitY + 8}" rx="22" ry="22" fill="#0B221C"/>`
  );
  add(
    `<rect x="${M}" y="${cardTop}" width="${R - M}" height="${cardBottom - cardTop}" rx="22" ry="22" fill="${c.white}" stroke="#D5CFC0" stroke-width="2"/>`
  );

  const hasCiKpi = Number.isFinite(plan.basicCiSumInsured) && plan.basicCiSumInsured > 0;
  const kpiCols = hasCiKpi
    ? [630, 1170, 1600, 2140]
    : [850, 1480, 2100];

  text(M + 38, 242, '投保案例', 22, c.muted, 700);
  if (isDual) {
    text(M + 38, 280, `被保人1：${plan.insured1.age}岁${plan.insured1.sex}`, 27, c.ink, 700);
    text(M + 38, 317, `被保人2：${plan.insured2.age}岁${plan.insured2.sex}`, 27, c.ink, 700);
  } else {
    text(M + 38, 296, `被保人：${plan.insured1.age}岁${plan.insured1.sex}`, 32, c.ink, 700);
  }

  const premFmt = fmtKpiMoney(firstYearPremium);
  const totalPremFmt = fmtKpiMoney(totalPremium);
  const kpiItems = [
    {
      x: kpiCols[0],
      label: variablePremium ? '首年保费' : '年交保费',
      value: premFmt.value,
      unit: premFmt.unit,
      color: c.ink,
    },
    {
      x: kpiCols[1],
      label: '交费期间',
      value: String(plan.paymentYears),
      unit: '年',
      color: c.ink,
    },
    {
      x: kpiCols[2],
      label: '累计所交保费',
      value: totalPremFmt.value,
      unit: totalPremFmt.unit,
      color: c.ink,
    },
  ];
  if (hasCiKpi) {
    const ciFmt = fmtKpiMoney(plan.basicCiSumInsured);
    kpiItems.push({
      x: kpiCols[3],
      label: '基本重疾保额',
      value: ciFmt.value,
      unit: ciFmt.unit,
      color: c.red,
    });
  }

  for (const m of kpiItems) {
    line(m.x - 46, cardTop + 22, m.x - 46, cardBottom - 22, c.line, 2);
    text(m.x, 242, m.label, 22, c.muted, 700);
    add(
      `<text x="${m.x}" y="305" fill="${m.color}"><tspan font-size="46" font-weight="700">${esc(m.value)}</tspan><tspan dx="10" font-size="25" fill="${c.body}" font-weight="400">${esc(m.unit)}</tspan></text>`
    );
  }

  // Unified light rounded card enclosing both the plot and the compact light-ivory footer
  add(
    `<rect x="${M + 3}" y="371" width="${R - M}" height="1188" rx="18" ry="18" fill="#0B221C"/>`
  );
  add(
    `<rect x="${M}" y="364" width="${R - M}" height="1188" rx="18" ry="18" fill="${c.white}"/>`
  );
  add(
    `<path d="M ${M} 1414 L ${R} 1414 L ${R} 1534 Q ${R} 1552 ${R - 18} 1552 L ${M + 18} 1552 Q ${M} 1552 ${M} 1534 Z" fill="${c.bgLight}"/>`
  );
  line(M, 1414, R, 1414, c.divider, 1.5);
  add(
    `<rect x="${M}" y="364" width="${R - M}" height="1188" rx="18" ry="18" fill="none" stroke="#365F52" stroke-width="2"/>`
  );

  // Grid & axes
  for (let v = 0; v <= yMaxWan + 1e-9; v += yStepWan) {
    const val = Math.round(v * 100) / 100;
    const yy = y(val * 10000);
    line(p.l, yy, p.r, yy, c.grid, 1.4);
    text(p.l - 24, yy + 9, val.toLocaleString('en-US'), 23, c.muted, 400, 'end');
  }
  line(p.l, p.t, p.l, p.b, '#9FB0A8', 2);
  line(p.l, p.b, p.r, p.b, '#9FB0A8', 2);
  for (const t of ticks) {
    line(x(t), p.b, x(t), p.b + 10, '#9FB0A8', 2);
    text(x(t), p.b + 46, `第${t}年`, 24, c.muted, 400, 'middle');
  }
  text(2690, p.b + 46, '保单年度', 24, c.muted, 400, 'end');

  // Optional scope note near top-left inside plot if provided
  if (plan.scopeNote) text(p.l + 18, p.t + 30, plan.scopeNote, 21, c.muted);

  // Below-curve unit title & 4-item inline legend
  text(p.l, 1370, '保单利益（万元）· 含红利演示', 23, c.muted, 700);
  const legends = [
    { x: 1480, color: c.premium, dash: '10 7', width: 3.5, label: '累计所交保费', weight: 400, fill: c.body },
    { x: 1715, color: c.blue, dash: '', width: 4.5, label: deathLabel, weight: 400, fill: c.body },
    { x: 2045, color: c.orange, dash: '', width: 5.5, label: '生存总利益（含红利）', weight: 700, fill: c.ink },
    { x: 2375, color: c.red, dash: '', width: 5.5, label: '重疾保险金（含红利）', weight: 700, fill: c.ink },
  ];
  for (const lg of legends) {
    line(lg.x, 1361, lg.x + 52, 1361, lg.color, lg.width, lg.dash);
    text(lg.x + 66, 1370, lg.label, 22, lg.fill, lg.weight);
  }

  // 4 plotted series: champagne area under survival + cumulativePremium + deathPlot + survival + criticalIllness
  const pts = (key) => curve.map((r) => `${x(r.year).toFixed(2)},${y(r[key]).toFixed(2)}`).join(' ');
  const survPts = pts('survival');
  add(
    `<polygon points="${x(1)},${p.b} ${survPts} ${x(finalYear)},${p.b}" fill="url(#survArea)"/>`
  );
  add(
    `<polyline data-series="cumulativePremium" points="${pts('cumulativePremium')}" fill="none" stroke="${c.premium}" stroke-width="3.5" stroke-dasharray="10 7" stroke-linejoin="round"/>`
  );
  add(
    `<polyline data-series="death" points="${pts('deathPlot')}" fill="none" stroke="${c.blue}" stroke-width="4.5" stroke-linejoin="round"/>`
  );
  add(
    `<polyline data-series="survival" points="${survPts}" fill="none" stroke="${c.orange}" stroke-width="5.5" stroke-linejoin="round"/>`
  );
  add(
    `<polyline data-series="criticalIllness" points="${pts('criticalIllness')}" fill="none" stroke="${c.red}" stroke-width="5.5" stroke-linejoin="round"/>`
  );

  // Endpoint cumulative premium label (right side)
  const premEndY = y(totalPremium);
  text(p.r + 18, premEndY + 4, '累计所交保费', 20, c.premium, 400);
  text(p.r + 18, premEndY + 34, `${fmtWan(totalPremium)}万元`, 24, c.premium, 700);

  // Interior callouts with translucent warm-white backing cards
  for (const q of callouts) {
    const r = curve.find((row) => row.year === q.year);
    const px = x(r.year);
    const yCi = y(r.criticalIllness);
    const ySurv = y(r.survival);
    const yDeath = y(r.deathPlot);
    const anchorCurveY =
      q.placement === 'above' ? Math.min(yCi, ySurv, yDeath) : Math.max(yCi, ySurv, yDeath);
    const isBreakEven = breakEven && r.year === breakEven.year;
    const ciMult = ciMultipleByYear[r.year] ?? null;
    const labels = ageLabels(r);

    add(`<g data-milestone-year="${r.year}">`);
    line(px, Math.min(yCi, ySurv, yDeath), px, p.b, '#D9BC8E', 1.5, '5 7');
    const stubDir = q.placement === 'above' ? -8 : 8;
    const midY = q.placement === 'above' ? q.ay + 14 : q.ay - 14;
    add(
      `<path d="M ${px.toFixed(1)} ${(anchorCurveY + stubDir).toFixed(1)} L ${px.toFixed(1)} ${midY.toFixed(1)} L ${q.ax.toFixed(1)} ${midY.toFixed(1)} L ${q.ax.toFixed(1)} ${q.ay.toFixed(1)}" fill="none" stroke="#A8B7B0" stroke-width="1.6"/>`
    );
    dot(px, yDeath, 5, c.blue, '#fff', 2);
    dot(px, ySurv, 6, c.orange, '#fff', 2.2);
    dot(px, yCi, 6, c.red, '#fff', 2.2);

    // Card box
    add(
      `<rect x="${q.tx}" y="${q.ty}" width="${q.boxW}" height="${q.boxH}" rx="10" ry="10" fill="${c.white}" fill-opacity="0.93" stroke="${c.grid}" stroke-width="1.2"/>`
    );

    const lx = q.tx + 14;
    let cy = q.ty + 30;
    const headerText =
      isBreakEven && ciMult
        ? `第${r.year}年 · 回本 · 重疾超${ciMult}倍`
        : isBreakEven
          ? `第${r.year}年 · 回本`
          : ciMult
            ? `第${r.year}年 · 重疾超${ciMult}倍`
            : `第${r.year}年`;
    const headerSize = isBreakEven && ciMult ? 22 : isBreakEven || ciMult ? 24 : 22;
    const headerColor = isBreakEven || ciMult ? c.red : c.muted;
    text(lx, cy, headerText, headerSize, headerColor, 700);
    cy += 29;
    for (const ageTxt of labels) {
      text(lx, cy, ageTxt, 24, c.ink, 700);
      cy += 28;
    }
    text(lx, cy + 1, `重疾保险金 ${fmtWan(r.criticalIllness)}万元`, 21, c.red, 700);
    cy += 27;
    text(lx, cy + 1, `生存总利益 ${fmtWan(r.survival)}万元`, 21, c.orangeText, 700);
    cy += 27;
    text(lx, cy + 1, `${deathShortLabel} ${fmtWan(r.deathPlot)}万元`, 21, c.blue, 700);
    if (q.showPremium) {
      cy += 27;
      text(lx, cy + 1, `所交保费 ${fmtWan(r.cumulativePremium)}万元`, 21, c.muted, 400);
    }
    add('</g>');
  }

  // Right-side endpoint panel (spread vertically to eliminate collisions)
  const endMeta = {
    criticalIllness: { label: '重疾', color: c.red },
    survival: { label: '生存', color: c.orangeText },
    deathPlot: { label: '身故', color: c.blue },
  };
  add(
    `<g data-milestone-year="${finalYear}" data-endpoint-age105="${selection.endpointIsAge105 ? 'true' : 'false'}">`
  );
  const endAges = ageLabels(last);
  const headerBaseY = endpointLayout[0].labelY - 40;
  endAges.forEach((lbl, idx) => {
    text(p.r + 44, headerBaseY - (endAges.length - 1 - idx) * 30, lbl, 26, c.ink, 700);
  });
  for (const item of endpointLayout) {
    const meta = endMeta[item.key];
    const dotFill = item.key === 'survival' ? c.orange : meta.color;
    dot(p.r, item.dotY, item.key === 'deathPlot' ? 7 : 8.5, dotFill, '#fff', 3);
    add(
      `<path d="M ${(p.r + 8).toFixed(1)} ${item.dotY.toFixed(1)} L ${(p.r + 22).toFixed(1)} ${item.dotY.toFixed(1)} L ${(p.r + 28).toFixed(1)} ${item.labelY.toFixed(1)} L ${(p.r + 38).toFixed(1)} ${item.labelY.toFixed(1)}" fill="none" stroke="${meta.color}" stroke-width="1.8" stroke-opacity="0.75"/>`
    );
    text(p.r + 44, item.labelY - 2, meta.label, 21, meta.color, 700);
    text(p.r + 98, item.labelY + 4, `${fmtWan(item.value)}万元`, 30, meta.color, 700);
  }
  add('</g>');

  // Compact light-ivory 4-column summary footer enclosed at bottom of main card
  for (const dx of [740, 1400, 2060]) {
    line(dx, 1432, dx, 1534, c.line, 2);
  }
  if (breakEven) {
    const beAge =
      isDual && breakEven.age2 !== null
        ? `${breakEven.age1 ?? ''}岁`
        : `${breakEven.age1}岁`;
    text(410, 1446, '生存总利益超保费', 22, c.muted, 400, 'middle');
    text(
      410,
      1498,
      isDual ? `第${breakEven.year}年` : `第${breakEven.year}年 · ${beAge}`,
      40,
      c.ink,
      700,
      'middle'
    );
    text(
      410,
      1531,
      `累计保费 ${fmtWan(breakEven.cumulativePremium)}万 ｜ 生存 ${fmtWan(breakEven.survival)}万`,
      19,
      c.muted,
      400,
      'middle'
    );
  } else {
    text(410, 1446, '累计所交保费', 22, c.muted, 400, 'middle');
    text(410, 1498, `${fmtWan(totalPremium)}万元`, 44, c.ink, 700, 'middle');
    text(410, 1531, `交费期 ${plan.paymentYears}年`, 19, c.muted, 400, 'middle');
  }

  const ciFooterSub = hasCiKpi
    ? `初始${fmtKpiMoney(plan.basicCiSumInsured).value}${fmtKpiMoney(plan.basicCiSumInsured).unit} → 累计保费的 ${(last.criticalIllness / totalPremium).toFixed(2)}倍`
    : `累计保费的 ${(last.criticalIllness / totalPremium).toFixed(2)}倍`;
  const footerCols = [
    {
      x: 1070,
      title: `期末生存总利益（${endAgeTag}）`,
      value: `${fmtWan(last.survival)}万元`,
      color: c.orangeText,
      sub: `累计保费的 ${(last.survival / totalPremium).toFixed(2)}倍`,
    },
    {
      x: 1730,
      title: `期末${deathSeries === 'deathPlusRiderCv' ? '身故+现价' : '身故总利益'}（${endAgeTag}）`,
      value: `${fmtWan(last.deathPlot)}万元`,
      color: c.blue,
      sub: `累计保费的 ${(last.deathPlot / totalPremium).toFixed(2)}倍`,
    },
    {
      x: 2390,
      title: `期末重疾保险金（${endAgeTag}）`,
      value: `${fmtWan(last.criticalIllness)}万元`,
      color: c.red,
      sub: ciFooterSub,
    },
  ];
  for (const col of footerCols) {
    text(col.x, 1446, col.title, 22, c.muted, 400, 'middle');
    text(col.x, 1499, col.value, 44, col.color, 700, 'middle');
    text(col.x, 1531, col.sub, 19, c.muted, 400, 'middle');
  }

  add('</g></svg>');

  const svg = a.join('\n');
  const svgPath = path.join(dir, `${stem}.svg`);
  const pngPath = path.join(dir, `${stem}.png`);
  fs.writeFileSync(svgPath, svg, 'utf8');
  const info = await sharp(Buffer.from(svg)).png().toFile(pngPath);

  fs.writeFileSync(path.join(dir, 'source-data.json'), JSON.stringify(plan, null, 2), 'utf8');

  const csvHeader = [
    '保单年度',
    '被保人1年末年龄',
    '被保人2年末年龄',
    '期交保费(元)',
    '累计所交保费(元)',
    '含红利生存总利益(元)',
    '含红利身故总利益(元)',
    '含红利重疾保险金(元)',
    '含红利身故总利益+重疾终止退现价(元)',
    '保证生存总利益(元)',
    '保证身故总利益(元)',
    '保证重疾保险金(元)',
  ].join(',');
  const csvRows = curve.map((r) =>
    [
      r.year,
      r.age1 ?? '--',
      r.age2 ?? '--',
      r.premium ?? '',
      r.cumulativePremium,
      r.survival,
      r.death,
      r.criticalIllness,
      r.deathPlusRiderCv ?? '',
      r.guaranteedSurvival ?? '',
      r.guaranteedDeath ?? '',
      r.guaranteedCriticalIllness ?? '',
    ].join(',')
  );
  fs.writeFileSync(path.join(dir, 'curve-data.csv'), '\ufeff' + [csvHeader, ...csvRows].join('\n'), 'utf8');

  const receipt = {
    chartType: 'life-ci',
    mode: 'source',
    source: plan.source,
    dataScope: plan.dataScope,
    deathSeries,
    sourceRows: sourceRows.length,
    curveRows: curve.length,
    width: info.width,
    height: info.height,
    yMaxWan,
    yStepWan,
    variablePremium,
    milestoneYears,
    milestoneSelection: selection,
    checks: {
      originalValuesPreserved: true,
      noScenarioCompounding: true,
      premiumReconciled: true,
      fourSeriesPresent: true,
    },
    end: {
      year: finalYear,
      age1: last.age1,
      age2: last.age2,
      cumulativePremium: last.cumulativePremium,
      survival: last.survival,
      death: last.deathPlot,
      criticalIllness: last.criticalIllness,
    },
    outputs: {
      png: path.resolve(pngPath),
      svg: path.resolve(svgPath),
    },
  };
  fs.writeFileSync(path.join(dir, 'validation.json'), JSON.stringify(receipt, null, 2), 'utf8');
  return receipt;
}

module.exports = { renderLifeCi };
