const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { normalize } = require('./model.cjs');
const { render } = require('./render.cjs');

function fixture(age1 = 46, age2 = 24, endYear = 105 - age2) {
  return {
    product: 'Synthetic test plan',
    source: 'synthetic-test-only',
    unit: '元',
    dataScope: 'main',
    insured1: { age: age1, sex: '女性' },
    insured2: { age: age2, sex: '女性' },
    annualPremium: 100,
    paymentYears: 8,
    totalPremium: 800,
    illustrationRates: {
      guaranteedRate: 0.0175,
      totalRate: 0.03,
      source: 'Synthetic regression fixture, not customer benefit data',
    },
    rows: Array.from({ length: endYear }, (_, i) => {
      const year = i + 1;
      return {
        year,
        dividend: year < 10 ? year * 30 : 801 * 1.03 ** (year - 10),
        guaranteed: year < 10 ? year * 20 : 700 * 1.0175 ** (year - 10),
      };
    }),
    chart: { stem: 'synthetic-multiple-milestones' },
  };
}

test('label every +1x survival-to-total-premium crossing, retaining break-even and both age-105 years', () => {
  const model = normalize(fixture());
  // 801*1.03^(y-10) >= k*800: 2x=34, 3x=48, 4x=57(skip near 59), 5x=65, 6x=71, 7x=76, 8x=81(skip near 81)
  assert.deepEqual(model.milestoneYears, [10, 34, 48, 59, 65, 71, 76, 81]);
  assert.equal(model.callouts.length, model.milestoneYears.length - 1);
  assert.deepEqual(model.selection.multipleByYear, { 34: 2, 48: 3, 65: 5, 71: 6, 76: 7 });
  assert.deepEqual(
    model.selection.skippedMultipleYears.map((r) => [r.year, r.multiple]),
    [
      [10, 1],
      [57, 4],
      [81, 8],
    ]
  );
});

test('distance exactly 3 from fixed milestone is skipped; distance 4 is retained', () => {
  // 2x crossing is at year 34. insured1.age=68 => age-105 at year 37 (dist 3 -> skip 34).
  const skipped = normalize(fixture(68, 24));
  assert(!skipped.milestoneYears.includes(34));
  assert(skipped.milestoneYears.includes(37));
  assert(
    skipped.selection.skippedMultipleYears.some(
      (r) => r.year === 34 && r.nearFixedYears.includes(37)
    )
  );
  // insured1.age=67 => age-105 at year 38 (dist 4 -> retain 34).
  const kept = normalize(fixture(67, 24));
  assert(kept.milestoneYears.includes(34) && kept.milestoneYears.includes(38));
});

test('two close fixed age-105 events are both preserved, not moved or rejected', () => {
  const m = normalize(fixture(26, 24));
  assert(m.milestoneYears.includes(79) && m.milestoneYears.includes(81));
  assert(!m.milestoneYears.includes(80));
  assert.equal(m.selection.endpointIsAge105, true);
  assert.deepEqual(m.selection.requiredYears, [10, 79, 81]);
});

test('endpoint is an age-105 event and is never an extra fixed event', () => {
  const m = normalize(fixture());
  assert.equal(m.selection.requiredYears.filter((y) => y === 81).length, 1);
  assert.equal(m.milestoneYears.filter((y) => y === 81).length, 1);
  assert.throws(() => normalize(fixture(46, 24, 80)), /endpoint.*not an insured age-105/);
});

test('missing a required multiple source row cannot be replaced with interpolation', () => {
  const p = fixture();
  p.scenario = {
    growthRate: 0.03,
    baseYear: 10,
    userRequest: 'Test missing guaranteed source row at 2x crossing',
    baseReason: 'Stable 3% growth from year 11',
  };
  p.rows = p.rows.filter((r) => r.year !== 34);
  assert.throws(() => normalize(p), /Missing source benefits for 2x multiple milestone 34/);
});

test('old five-node and decade overrides cannot suppress the +1x multiple cadence', () => {
  const p1 = fixture();
  p1.chart.milestoneYears = [10, 26, 42, 59, 81];
  assert.throws(() => normalize(p1), /1x survival-multiple cadence/);
  const p2 = fixture();
  p2.chart.milestoneYears = [10, 20, 30, 40, 50, 59, 70, 81];
  assert.throws(() => normalize(p2), /1x survival-multiple cadence/);
});

test('single insured and coincident age-105 events have no duplicate endpoint', () => {
  const single = fixture(50, 24, 55);
  delete single.insured2;
  assert.deepEqual(normalize(single).milestoneYears, [10, 34, 48, 55]);
  const coincident = normalize(fixture(24, 24));
  assert.equal(coincident.milestoneYears.filter((y) => y === 81).length, 1);
  assert.equal(coincident.selection.age105Years.length, 2);
});

test('every selected node is actually labelled in the rendered SVG with 超N倍 badges', async () => {
  const baseTmp = process.env.TMPDIR || os.tmpdir();
  const dir = fs.mkdtempSync(path.join(baseTmp, 'multiple-render-test-'));
  try {
    const receipt = await render(fixture(), dir);
    const svg = fs.readFileSync(receipt.outputs.svg, 'utf8');
    const actual = [...svg.matchAll(/data-milestone-year="(\d+)"/g)].map((m) =>
      Number(m[1])
    );
    assert.deepEqual(actual, receipt.milestoneYears);
    assert(svg.includes('第10年 · 回本'));
    assert(svg.includes('第34年 · 超2倍'));
    assert(svg.includes('第48年 · 超3倍'));
    assert(svg.includes('第65年 · 超5倍'));
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('a fixed age-105 event before break-even is still preserved', () => {
  const m = normalize(fixture(100, 24));
  assert(m.milestoneYears.includes(5) && m.milestoneYears.includes(10));
  assert(m.selection.requiredYears.includes(5));
});

test('extreme 0-year-old 105-year horizon (20+ crossings) auto-tightens spacing without error', async () => {
  const baby = {
    product: 'Synthetic newborn plan',
    source: 'synthetic-test-only',
    unit: '元',
    dataScope: 'main',
    insured1: { age: 0, sex: '女性' },
    annualPremium: 100000,
    paymentYears: 3,
    totalPremium: 300000,
    illustrationRates: {
      guaranteedRate: 0.0175,
      totalRate: 0.032,
      source: 'Synthetic extreme horizon fixture',
    },
    rows: Array.from({ length: 105 }, (_, i) => {
      const year = i + 1;
      return {
        year,
        dividend: year < 6 ? year * 45000 : 306000 * 1.032 ** (year - 6),
        guaranteed: year < 6 ? year * 40000 : 280000 * 1.0175 ** (year - 6),
      };
    }),
    chart: { stem: 'synthetic-newborn-105' },
  };
  const m = normalize(baby);
  assert(m.selection.minMultipleGapYears >= 4);
  assert(m.callouts.length <= 10);
  assert.equal(m.milestoneYears[0], 6);
  assert.equal(m.milestoneYears.at(-1), 105);
});

module.exports = { fixture };
