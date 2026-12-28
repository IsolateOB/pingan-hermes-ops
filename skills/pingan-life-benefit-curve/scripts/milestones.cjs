function assert(ok, message) {
  if (!ok) throw Error(message);
}

const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
const uniqueSorted = (values) => [...new Set(values)].sort((a, b) => a - b);

function chooseMilestones({ plan, sourceRows, curve, finalYear, chart = {} }) {
  const breakEven = curve.find((r) => r.dividend >= r.cumulativePremium);
  assert(breakEven, 'No break-even year exists in the supplied illustration');
  for (let year = 1; year <= breakEven.year; year++) {
    assert(
      curve.some((r) => r.year === year),
      `Missing exact break-even data: supply annual rows through year ${breakEven.year}`
    );
  }

  const age105Years = [plan.insured1, plan.insured2]
    .filter(Boolean)
    .map((person, index) => ({ insured: index + 1, year: 105 - person.age }));
  // The source endpoint is one insured's exact age-105 event, not an extra event.
  assert(
    age105Years.some((event) => event.year === finalYear),
    `Source endpoint ${finalYear} is not an insured age-105 year; supply the complete plan through its actual age-105 endpoint, do not extrapolate`
  );
  for (const event of age105Years) {
    assert(
      event.year >= 1 && event.year <= finalYear,
      `Insured ${event.insured} age-105 year ${event.year} is outside the source range 1-${finalYear}; cannot satisfy all required milestones`
    );
    assert(
      sourceRows.some((r) => r.year === event.year),
      `Missing source benefits for insured ${event.insured} at age 105 (policy year ${event.year}); supply that exact row, do not use a nearby year`
    );
  }

  const required = uniqueSorted([
    breakEven.year,
    ...age105Years.map((event) => event.year),
  ]);
  const available = new Set(sourceRows.map((r) => r.year));
  assert(
    required.every((year) => available.has(year)),
    'Required milestones need source-listed benefit amounts'
  );

  // Compute every +1x integer-multiple crossing of survival total benefit over totalPremium paid.
  const totalPremium = plan.totalPremium;
  const rawMultipleEvents = [];
  let maxMult = Math.floor(curve[0].dividend / totalPremium);
  for (let i = 1; i < curve.length; i++) {
    const r = curve[i];
    const m = Math.floor(r.dividend / totalPremium);
    if (m > maxMult && m >= 1) {
      rawMultipleEvents.push({
        year: r.year,
        multiple: m,
        dividend: r.dividend,
        ratio: Number((r.dividend / totalPremium).toFixed(4)),
      });
      maxMult = m;
    }
  }

  function selectMultiples(minGap) {
    const keptMultiples = [];
    const skippedMultipleYears = [];
    let lastKeptYear = -999;
    for (const ev of rawMultipleEvents) {
      const nearFixed = required.filter((fixed) => Math.abs(fixed - ev.year) <= 3);
      if (nearFixed.length) {
        skippedMultipleYears.push({
          ...ev,
          nearFixedYears: nearFixed,
          reason: 'within 3 years (inclusive) of a fixed milestone',
        });
        continue;
      }
      if (ev.year - lastKeptYear < minGap) {
        skippedMultipleYears.push({
          ...ev,
          previousMultipleYear: lastKeptYear,
          reason: 'within minimum multiple spacing gap',
        });
        continue;
      }
      assert(
        available.has(ev.year),
        `Missing source benefits for ${ev.multiple}x multiple milestone ${ev.year}; supply that exact row, do not interpolate guaranteed benefits`
      );
      keptMultiples.push(ev);
      lastKeptYear = ev.year;
    }
    const years = uniqueSorted([...required, ...keptMultiples.map((e) => e.year)]);
    return { years, keptMultiples, skippedMultipleYears };
  }

  const peak =
    Math.max(
      totalPremium,
      ...curve.map((r) => r.dividend),
      ...curve.filter((r) => r.guaranteed !== null).map((r) => r.guaranteed)
    ) / 10000;
  const yMax = chart.yMaxWan ?? peak * 1.2;
  const y = (value) => 1262 - (value / 10000) / yMax * 847;
  const x = (yr) => 190 + ((yr - 1) / (finalYear - 1)) * 2280;
  const last = curve.at(-1);
  const boxW = peak >= 10000 ? 355 : 330;

  const crossesCurve = (box) =>
    ['dividend', 'guaranteed'].some((key) => {
      const points = curve
        .filter((r) => r[key] !== null)
        .map((r) => ({ x: x(r.year), y: y(r[key]) }));
      return points.slice(1).some((b, i) => {
        const a = points[i];
        const left = Math.max(a.x, box.left - 10);
        const right = Math.min(b.x, box.right + 10);
        if (left > right) return false;
        const yl = a.y + ((b.y - a.y) * (left - a.x)) / (b.x - a.x);
        const yr = a.y + ((b.y - a.y) * (right - a.x)) / (b.x - a.x);
        return Math.min(yl, yr) <= box.bottom + 10 && Math.max(yl, yr) >= box.top - 10;
      });
    });

  const intersects = (a, b) =>
    a.left < b.right + 14 &&
    a.right + 14 > b.left &&
    a.top < b.bottom + 14 &&
    a.bottom + 14 > b.top;

  function placeCallouts(years) {
    const interior = years.filter((year) => year !== finalYear);
    const boxes = [
      {
        left: 2330,
        right: 2720,
        top: y(last.dividend) - 105,
        bottom: y(last.dividend) + 5,
      },
      {
        left: 2495,
        right: 2720,
        top: y(last.guaranteed) - 40,
        bottom: y(last.guaranteed) + 72,
      },
    ];
    // Place right-to-left so denser late multiples claim local slots near their own px first.
    const order = interior.map((year, idx) => ({ year, idx })).reverse();
    const callouts = new Array(interior.length);
    let maxHdist = 0;
    const lanes = [520, 740, 960];
    const sweepY = Array.from({ length: 34 }, (_, i) => 490 + i * 22);
    for (const { year, idx } of order) {
      const px = x(year);
      const row = curve.find((r) => r.year === year);
      const count = (row.age1 === null ? 0 : 1) + (row.age2 === null ? 0 : 1);
      const topOffset = Math.max(1, count) * 36 + 28;
      const gridX = Array.from({ length: 42 }, (_, i) =>
        clamp(210 + i * 48, 210, 2440 - boxW)
      ).sort((a, b) => Math.abs(a + boxW / 2 - px) - Math.abs(b + boxW / 2 - px));
      const horizontal = [
        ...new Set(
          [
            px - boxW / 2,
            px - boxW + 20,
            px - 20,
            px - boxW * 0.85,
            px - boxW * 0.15,
            ...gridX,
          ].map((value) => Math.round(clamp(value, 210, 2440 - boxW)))
        ),
      ];
      const yCands = [...new Set([lanes[idx % 3], ...lanes, ...sweepY])];
      let best = null;
      for (const tx of horizontal) {
        const hdist = Math.abs(tx + boxW / 2 - px);
        if (best && hdist > best.hdist + 180 && hdist > 220) continue;
        for (const ty of yCands) {
          const box = {
            left: tx,
            right: tx + boxW,
            top: ty - topOffset,
            bottom: ty + 88,
          };
          if (
            box.top >= 425 &&
            box.bottom <= 1245 &&
            !boxes.some((other) => intersects(box, other)) &&
            !crossesCurve(box)
          ) {
            const below = y(row.dividend) < box.top;
            const vdist = below
              ? box.top - y(row.dividend)
              : y(row.dividend) - box.bottom;
            const score = hdist * 2.2 + vdist * 0.35 + (lanes.includes(ty) ? 0 : 30);
            if (!best || score < best.score) {
              best = { tx, ty, hdist, below, box, score };
            }
          }
        }
      }
      if (!best) return null;
      boxes.push(best.box);
      if (best.hdist > maxHdist) maxHdist = best.hdist;
      const ax = clamp(px, best.tx + 24, best.tx + boxW - 24);
      const ay = best.below ? best.box.top - 10 : best.box.bottom + 10;
      callouts[idx] = { tx: best.tx, ty: best.ty, ax, ay };
    }
    return { callouts, maxHdist };
  }

  let chosen = null;
  if (chart.callouts) {
    const sel = selectMultiples(4);
    const interior = sel.years.filter((year) => year !== finalYear);
    if (chart.milestoneYears) {
      assert(
        Array.isArray(chart.milestoneYears) &&
          JSON.stringify(chart.milestoneYears) === JSON.stringify(sel.years),
        'Milestones must follow the break-even + 1x survival-multiple cadence and include both age-105 events; an old fixed-five or decade array cannot override this rule'
      );
    }
    assert(
      Array.isArray(chart.callouts) &&
        chart.callouts.length === interior.length &&
        chart.callouts.every((q) =>
          ['tx', 'ty', 'ax', 'ay'].every((key) => Number.isFinite(q[key]))
        ),
      `Invalid callout positions: expected ${interior.length} non-endpoint labels`
    );
    chosen = { minGap: 4, ...sel, callouts: chart.callouts, maxHdist: null };
  } else {
    for (const minGap of [4, 5, 6, 8, 10]) {
      const sel = selectMultiples(minGap);
      if (sel.years.length - 1 > 10 && minGap < 10) continue;
      const placed = placeCallouts(sel.years);
      if (placed && (placed.maxHdist <= 420 || minGap === 10)) {
        chosen = { minGap, ...sel, ...placed };
        break;
      }
    }
    assert(
      chosen,
      'Unable to place survival-multiple milestone labels without overlap; specify chart.callouts'
    );
    if (chart.milestoneYears) {
      assert(
        Array.isArray(chart.milestoneYears) &&
          JSON.stringify(chart.milestoneYears) === JSON.stringify(chosen.years),
        'Milestones must follow the break-even + 1x survival-multiple cadence and include both age-105 events; an old fixed-five or decade array cannot override this rule'
      );
    }
  }

  const multipleByYear = Object.fromEntries(
    chosen.keptMultiples.map((e) => [e.year, e.multiple])
  );
  const breakEvenMult = rawMultipleEvents.find(
    (e) => e.year === breakEven.year && e.multiple >= 2
  );
  if (breakEvenMult && !multipleByYear[breakEven.year]) {
    multipleByYear[breakEven.year] = breakEvenMult.multiple;
  }

  const gaps = chosen.years.slice(1).map((year, index) => year - chosen.years[index]);
  return {
    milestoneYears: chosen.years,
    callouts: chosen.callouts,
    selection: {
      breakEvenYear: breakEven.year,
      breakEvenBasis: '含红利生存总利益首次达到累计已交保费（按当前原值或指定测算情景）',
      multipleBasis: '含红利生存总利益每超过累计总保费1倍（整倍数首次达到年份）',
      multipleEvents: chosen.keptMultiples,
      multipleByYear,
      skippedMultipleYears: chosen.skippedMultipleYears,
      minMultipleGapYears: chosen.minGap,
      age105Years,
      requiredYears: required,
      endpointYear: finalYear,
      endpointIsAge105: true,
      fixedProximityExclusionYears: 3,
      gaps,
      minimumGapYears: gaps.length ? Math.min(...gaps) : null,
      selectionRule:
        'exact break-even and both age-105 events, plus every +1x survival-benefit-to-total-premium integer multiple crossing unless within 3 years inclusive of a fixed event (or tightened spacing on long horizons to prevent overlap)',
    },
  };
}

module.exports = { chooseMilestones };
