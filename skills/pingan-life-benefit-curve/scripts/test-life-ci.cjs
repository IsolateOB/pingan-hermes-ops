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
  const rows = Array.from({ length: finalYear }, (_, i) => {
    const year = i + 1;
    const age = 12 + year;
    const premium = year < paymentYears ? 9496 : year === paymentYears ? 9351 : 0;
    const cum =
      year < paymentYears
        ? Math.round((year * 9496.28 * 100) / 100)
        : 189781;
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
    const criticalIllness = Math.round(Math.max(300000 + year * 1800, survival * 1.05));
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
    totalPremium: 189781,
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

test('backward + forward decade milestone cadence anchors at break-even year 23', () => {
  const plan = makeLifeCiFixture();
  const model = normalizeLifeCi(plan);
  assert.deepEqual(model.milestoneYears, [13, 23, 33, 43, 53, 63, 73, 83, 93]);
  assert.equal(model.callouts.length, 8);
  assert.equal(model.selection.endpointIsAge105, true);
  assert.equal(model.callouts.find((q) => q.year === 13).showPremium, true);
  assert.equal(model.callouts.find((q) => q.year === 23).showPremium, true);
  assert.equal(model.callouts.find((q) => q.year === 33).showPremium, false);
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

test('render.cjs dispatches life-ci deterministically with 4 series, dual logos, KPI & 4-col footer', async () => {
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
