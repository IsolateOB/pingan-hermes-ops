const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { normalizeLifeCi } = require('./life-ci-model.cjs');
const { render } = require('./render.cjs');
const { sharpRuntime } = require('./model.cjs');

function makeLifeCiFixture(overrides = {}) {
  const paymentYears = 20;
  const finalYear = 93;
  const totalPremium = 189781;
  const rows = Array.from({ length: finalYear }, (_, i) => {
    const year = i + 1;
    const age = 12 + year;
    const premium = year < paymentYears ? 9496 : year === paymentYears ? 9351 : 0;
    const cum =
      year < paymentYears
        ? Math.round((year * 9496.28 * 100) / 100)
        : totalPremium;
    // Synthesize realistic shape with break-even at year 23 and 160%->140% death step-down at year 30 (age 42)
    let survival;
    if (year <= 20) survival = Math.round((year / 20) * 175530);
    else if (year === 21) survival = 180301;
    else if (year === 22) survival = 185180;
    else if (year === 23) survival = 190155;
    else survival = Math.round(190155 * Math.pow(1.025, year - 23));
    let death = Math.round(survival * (age <= 41 ? 1.1 : 0.92));
    if (year === 29) death = 212873;
    if (year === 30) death = 192080;
    // Explicit CI crossings matching totalPremium = 189,781:
    // Year 1: 1.58x (initialMultiple=1), Year 34: 2x, Year 65: 3x, Year 77: 4x, Year 86: 5x
    let criticalIllness;
    if (year < 34) criticalIllness = Math.round(300000 + (year - 1) * 2300);
    else if (year === 34) criticalIllness = 380081;
    else if (year < 65) criticalIllness = Math.round(380081 + (year - 34) * 5800);
    else if (year === 65) criticalIllness = 578754;
    else if (year < 77) criticalIllness = Math.round(578754 + (year - 65) * 14000);
    else if (year === 77) criticalIllness = 769280;
    else if (year < 86) criticalIllness = Math.round(769280 + (year - 77) * 19000);
    else if (year === 86) criticalIllness = 960304;
    else criticalIllness = Math.round(960304 + (year - 86) * 23000);
    return {
      year,
      age1: age,
      premium,
      cumulativePremium: cum,
      survival,
      death,
      deathPlusRiderCv: Math.max(death, survival),
      criticalIllness,
      guaranteedSurvival: Math.round(survival * 0.55),
      guaranteedDeath: Math.round(death * 0.55),
      guaranteedCriticalIllness: Math.max(300000, Math.round(survival * 0.55 * 1.05)),
      sourcePage: 16,
    };
  });
  return {
    chartType: 'life-ci',
    product: '平安倍佑福终身寿险（分红型）及附加险',
    source: 'synthetic-life-ci-test-only',
    unit: '元',
    dataScope: 'combined',
    insured1: { age: 12, sex: '女性' },
    firstYearPremium: 9496.28,
    paymentYears,
    totalPremium,
    basicCiSumInsured: 300000,
    rows,
    chart: { stem: 'synthetic-life-ci' },
    ...overrides,
  };
}

test('variable annual premiums with waiver-rider rounding tolerance pass validation', () => {
  const plan = makeLifeCiFixture();
  const model = normalizeLifeCi(plan);
  assert.equal(model.variablePremium, true);
  assert.equal(model.finalYear, 93);
  assert.equal(model.breakEven.year, 23);
});

test('non-monotonic death benefit step-down at age 41->42 is preserved accurately', () => {
  const plan = makeLifeCiFixture();
  const model = normalizeLifeCi(plan);
  assert.equal(model.curve.find((r) => r.year === 29).deathPlot, 212873);
  assert.equal(model.curve.find((r) => r.year === 30).deathPlot, 192080);
  assert(model.curve.find((r) => r.year === 30).deathPlot < model.curve.find((r) => r.year === 29).deathPlot);
});

test('milestones select break-even, CI integer-multiple crossings (+1x), and endpoint (not 10-year cadence)', () => {
  const plan = makeLifeCiFixture();
  const model = normalizeLifeCi(plan);
  assert.deepEqual(model.milestoneYears, [23, 34, 65, 77, 86, 93]);
  assert.equal(model.callouts.length, 5);
  assert.equal(model.selection.initialCiMultiple, 1);
  assert.deepEqual(model.ciMultipleByYear, { 34: 2, 65: 3, 77: 4, 86: 5 });
  assert.equal(model.selection.endpointIsAge105, true);
  assert.equal(model.callouts.find((q) => q.year === 23).showPremium, true);
  assert.equal(model.callouts.find((q) => q.year === 34).showPremium, false);
  // Ensure old mechanical decade years are NOT emitted
  for (const oldYr of [13, 33, 43, 53]) {
    assert(!model.milestoneYears.includes(oldYr), `Unexpected decade milestone year ${oldYr}`);
  }
});

test('CI starting below 1x totalPremium captures the 1x crossing milestone', async () => {
  const baseTmp = process.env.TMPDIR || os.tmpdir();
  const dir = fs.mkdtempSync(path.join(baseTmp, 'life-ci-1x-test-'));
  try {
    const plan = makeLifeCiFixture({ chart: { stem: 'ci-below-1x' } });
    plan.rows.forEach((r) => {
      r.criticalIllness = 100000 + r.year * 15000;
    });
    const res = await render(plan, dir);
    assert.equal(res.milestoneSelection.initialCiMultiple, 0);
    assert.equal(res.milestoneSelection.ciMultipleByYear[6], 1);
    const svg = fs.readFileSync(res.outputs.svg, 'utf8');
    assert(svg.includes('重疾超1倍'));
    assert(!svg.includes('增额寿'));
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('endpoint vertical labels enforce >=56px separation even when values end close together', () => {
  const plan = makeLifeCiFixture();
  const last = plan.rows.at(-1);
  last.criticalIllness = 1122836;
  last.survival = 1069367;
  last.death = 1027748;
  const model = normalizeLifeCi(plan);
  assert.equal(model.endpointLayout.length, 3);
  const ys = model.endpointLayout.map((e) => e.labelY);
  assert(ys[1] - ys[0] >= 55.9, `Expected >=56px gap, got ${ys[1] - ys[0]}`);
  assert(ys[2] - ys[1] >= 55.9, `Expected >=56px gap, got ${ys[2] - ys[1]}`);
});

test('render.cjs dispatches life-ci deterministically with clean title, CI multiple badges, 4 series & dual logos', async () => {
  const baseTmp = process.env.TMPDIR || os.tmpdir();
  const dir = fs.mkdtempSync(path.join(baseTmp, 'life-ci-render-test-'));
  try {
    const plan = makeLifeCiFixture();
    const res1 = await render(plan, path.join(dir, 'run1'));
    const res2 = await render(plan, path.join(dir, 'run2'));
    assert.equal(res1.chartType, 'life-ci');
    assert.equal(res1.width, 2800);
    assert.equal(res1.height, 1600);
    const svg = fs.readFileSync(res1.outputs.svg, 'utf8');
    assert(svg.includes('重疾保险金与生存总利益曲线'));
    assert(!svg.includes('保单利益与重疾保障曲线') && !svg.includes('专属保单利益与重疾保障演示') && !svg.includes('保单利益与重疾保障演示'));
    assert(!svg.includes('增额寿'), 'Rendered SVG must not mention 增额寿');
    assert(svg.includes('data-brand-logos="pingan-fengming"'));
    assert.equal((svg.match(/<image /g) || []).length, 2);
    for (const key of ['cumulativePremium', 'death', 'survival', 'criticalIllness']) {
      assert(svg.includes(`data-series="${key}"`), `Missing polyline series ${key}`);
    }
    assert(svg.includes('累计所交保费'));
    assert(svg.includes('身故总利益（含红利）'));
    assert(svg.includes('生存总利益（含红利）'));
    assert(svg.includes('重疾保险金（含红利）'));
    assert(svg.includes('基本重疾保额'));
    assert(svg.includes('第23年 · 回本'));
    assert(svg.includes('第34年 · 重疾超2倍'));
    assert(svg.includes('第65年 · 重疾超3倍'));
    assert(svg.includes('第77年 · 重疾超4倍'));
    assert(svg.includes('第86年 · 重疾超5倍'));
    assert(svg.includes('生存总利益超保费'));
    assert(svg.includes('期末重疾保险金（105岁）'));
    assert(svg.includes('被保人：105岁'));
    assert(!svg.includes('演示利率'));
    const actualMilestones = [...svg.matchAll(/data-milestone-year="(\d+)"/g)].map((m) =>
      Number(m[1])
    );
    assert.deepEqual(actualMilestones, res1.milestoneYears);

    const sharp = sharpRuntime();
    const raw1 = await sharp(res1.outputs.png).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
    const raw2 = await sharp(res2.outputs.png).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
    assert.deepEqual(raw1.info, raw2.info);
    let diff = 0;
    for (let i = 0; i < raw1.data.length; i++) if (raw1.data[i] !== raw2.data[i]) diff++;
    assert.equal(diff, 0, 'Repeated life-ci renders must be pixel-identical');
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('dual-insured and no-break-even plans normalize and render cleanly', async () => {
  const baseTmp = process.env.TMPDIR || os.tmpdir();
  const dir = fs.mkdtempSync(path.join(baseTmp, 'life-ci-edge-test-'));
  try {
    const dual = makeLifeCiFixture({
      insured1: { age: 40, sex: '男性' },
      insured2: { age: 12, sex: '女性' },
      chart: { stem: 'dual-edge' },
    });
    dual.rows.forEach((r) => {
      r.age1 = 40 + r.year <= 105 ? 40 + r.year : null;
      r.age2 = 12 + r.year;
    });
    const dualRes = await render(dual, path.join(dir, 'dual'));
    const dualSvg = fs.readFileSync(dualRes.outputs.svg, 'utf8');
    assert(dualSvg.includes('被保人1：40岁男性') && dualSvg.includes('被保人2：12岁女性'));
    assert(dualRes.milestoneYears.includes(65), 'Dual insured age-105 year for insured1 must be included');

    const noBe = makeLifeCiFixture({ chart: { stem: 'no-be' } });
    noBe.rows = noBe.rows.slice(0, 22);
    const noBeRes = await render(noBe, path.join(dir, 'nobe'));
    assert.equal(noBeRes.milestoneSelection.breakEvenYear, null);
    assert.equal(noBeRes.milestoneSelection.endpointIsAge105, false);
    const noBeSvg = fs.readFileSync(noBeRes.outputs.svg, 'utf8');
    assert(!noBeSvg.includes('· 回本'));
    assert(noBeSvg.includes('交费期 20年'));
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('validation guards reject invalid life-ci inputs', () => {
  assert.throws(
    () => normalizeLifeCi(makeLifeCiFixture({ growthRate: 0.032 })),
    /growthRate is forbidden/
  );
  assert.throws(
    () =>
      normalizeLifeCi(
        makeLifeCiFixture({ scenario: { growthRate: 0.032, baseYear: 10 } })
      ),
    /scenario compounding is forbidden/
  );
  const missingCi = makeLifeCiFixture();
  delete missingCi.rows[5].criticalIllness;
  assert.throws(() => normalizeLifeCi(missingCi), /criticalIllness/);

  const decCum = makeLifeCiFixture();
  decCum.rows[10].cumulativePremium = decCum.rows[9].cumulativePremium - 10;
  assert.throws(() => normalizeLifeCi(decCum), /non-decreasing/);

  const missingDeathPlus = makeLifeCiFixture({ deathSeries: 'deathPlusRiderCv' });
  delete missingDeathPlus.rows[3].deathPlusRiderCv;
  assert.throws(() => normalizeLifeCi(missingDeathPlus), /deathPlusRiderCv/);

  const badSum = makeLifeCiFixture();
  badSum.rows[0].premium += 500;
  assert.throws(() => normalizeLifeCi(badSum), /rounding tolerance/);

  const missingCumVar = makeLifeCiFixture();
  delete missingCumVar.rows[5].cumulativePremium;
  assert.throws(() => normalizeLifeCi(missingCumVar), /Missing cumulativePremium/);
});
