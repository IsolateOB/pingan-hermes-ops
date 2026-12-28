const PLOT = { l: 190, r: 2400, t: 415, b: 1262 };

function assert(ok, message) {
  if (!ok) throw Error(message);
}

const clamp = (value, min, max) => Math.max(min, Math.min(max, value));

function uniqueSorted(values) {
  return [...new Set(values)].sort((a, b) => a - b);
}

function niceStep(value) {
  if (!Number.isFinite(value) || value <= 0) return 10;
  const power = 10 ** Math.floor(Math.log10(value));
  return [1, 2, 2.5, 5, 10].find((n) => n * power >= value) * power;
}

function spreadVerticalPositions(items, minGap, minY, maxY) {
  if (!items.length) return [];
  const sorted = items
    .map((item) => ({ ...item, labelY: item.dotY }))
    .sort((a, b) => a.dotY - b.dotY);

  const usableMax = Math.max(minY + minGap * Math.max(0, sorted.length - 1), maxY);
  // Iterative forward/backward push to guarantee >= minGap separation within [minY, usableMax]
  for (let i = 0; i < sorted.length; i++) {
    sorted[i].labelY = clamp(sorted[i].labelY, minY, usableMax);
  }
  for (let pass = 0; pass < 8; pass++) {
    for (let i = 1; i < sorted.length; i++) {
      if (sorted[i].labelY - sorted[i - 1].labelY < minGap) {
        const mid = (sorted[i].labelY + sorted[i - 1].labelY) / 2;
        sorted[i - 1].labelY = mid - minGap / 2;
        sorted[i].labelY = mid + minGap / 2;
      }
    }
    if (sorted[0].labelY < minY) {
      const shift = minY - sorted[0].labelY;
      for (const it of sorted) it.labelY += shift;
    }
    if (sorted[sorted.length - 1].labelY > usableMax) {
      const shift = sorted[sorted.length - 1].labelY - usableMax;
      for (const it of sorted) it.labelY -= shift;
    }
    for (let i = 1; i < sorted.length; i++) {
      if (sorted[i].labelY - sorted[i - 1].labelY < minGap) {
        sorted[i].labelY = sorted[i - 1].labelY + minGap;
      }
    }
    if (sorted[sorted.length - 1].labelY > usableMax) {
      sorted[sorted.length - 1].labelY = usableMax;
      for (let i = sorted.length - 2; i >= 0; i--) {
        if (sorted[i + 1].labelY - sorted[i].labelY < minGap) {
          sorted[i].labelY = sorted[i + 1].labelY - minGap;
        }
      }
    }
  }
  return sorted;
}

function normalizeLifeCi(input) {
  const p = structuredClone(input);
  assert(p && p.chartType === 'life-ci', 'Expected chartType: "life-ci"');
  assert(p.unit === '元', 'Input unit must explicitly be 元');
  assert(typeof p.product === 'string' && p.product.trim(), 'Missing current product');
  assert(typeof p.source === 'string' && p.source.trim(), 'Missing current source');
  assert(
    !Object.hasOwn(p, 'growthRate'),
    'Top-level growthRate is forbidden for life-ci charts; use source dividend-inclusive illustration values'
  );
  assert(
    !Object.hasOwn(p, 'scenario') || p.scenario == null,
    'scenario compounding is forbidden for life-ci charts; life+CI products use source dividend-inclusive illustration values rather than single-rate survival compounding'
  );

  const dataScope = p.dataScope ?? 'combined';
  assert(
    ['combined', 'main', 'combined-approximate'].includes(dataScope),
    'Declare combined, main, or combined-approximate dataScope'
  );
  const scopeNote = typeof p.scopeNote === 'string' && p.scopeNote.trim() ? p.scopeNote.trim() : null;

  const deathSeries = p.deathSeries ?? 'death';
  assert(
    ['death', 'deathPlusRiderCv'].includes(deathSeries),
    'deathSeries must be "death" or "deathPlusRiderCv"'
  );

  assert(Number.isInteger(p.paymentYears) && p.paymentYears > 0, 'Invalid paymentYears');
  const firstYearPremium = p.firstYearPremium ?? p.annualPremium;
  assert(
    Number.isFinite(firstYearPremium) && firstYearPremium > 0,
    'Invalid firstYearPremium / annualPremium'
  );
  assert(Number.isFinite(p.totalPremium) && p.totalPremium > 0, 'Invalid totalPremium');

  if (Object.hasOwn(p, 'basicCiSumInsured') && p.basicCiSumInsured != null) {
    assert(
      Number.isFinite(p.basicCiSumInsured) && p.basicCiSumInsured > 0,
      'Invalid basicCiSumInsured'
    );
  }
  const riders = Array.isArray(p.riders) ? p.riders : [];

  assert(p.insured1, 'Missing insured1');
  for (const person of [p.insured1, p.insured2].filter(Boolean)) {
    assert(
      Number.isInteger(person.age) &&
        person.age >= 0 &&
        person.age <= 105 &&
        typeof person.sex === 'string' &&
        person.sex.trim(),
      'Invalid insured age/sex'
    );
  }

  assert(Array.isArray(p.rows) && p.rows.length >= 5, 'At least five source rows are required');
  const fixedLevelPremium = Math.abs(firstYearPremium * p.paymentYears - p.totalPremium) < 0.01;
  let previousYear = 0;
  let previousCum = -1;
  let hasAllRowPremiums = true;
  let premiumSum = 0;

  const archivalKeys = [
    'deathPlusRiderCv',
    'guaranteedSurvival',
    'guaranteedDeath',
    'guaranteedCriticalIllness',
    'mildCi',
    'moderateCi',
    'sourcePage',
  ];

  const sourceRows = p.rows.map((rawRow) => {
    assert(
      Number.isInteger(rawRow.year) && rawRow.year > previousYear,
      'Source years must be unique and ascending'
    );
    previousYear = rawRow.year;

    const survival = Object.hasOwn(rawRow, 'survival') ? rawRow.survival : rawRow.dividend;
    assert(
      Number.isFinite(survival) && survival >= 0,
      `Invalid survival benefit at year ${rawRow.year}`
    );
    assert(
      Number.isFinite(rawRow.death) && rawRow.death >= 0,
      `Invalid death benefit at year ${rawRow.year}`
    );
    assert(
      Number.isFinite(rawRow.criticalIllness) && rawRow.criticalIllness >= 0,
      `Invalid criticalIllness benefit at year ${rawRow.year}`
    );
    if (deathSeries === 'deathPlusRiderCv') {
      assert(
        Number.isFinite(rawRow.deathPlusRiderCv) && rawRow.deathPlusRiderCv >= 0,
        `Missing or invalid deathPlusRiderCv at year ${rawRow.year}`
      );
    }

    let cumulativePremium;
    if (Object.hasOwn(rawRow, 'cumulativePremium') && rawRow.cumulativePremium != null) {
      cumulativePremium = rawRow.cumulativePremium;
    } else if (fixedLevelPremium) {
      cumulativePremium = Math.min(rawRow.year, p.paymentYears) * firstYearPremium;
    } else {
      throw Error(
        `Missing cumulativePremium at year ${rawRow.year}: required when annual premiums vary (e.g. waiver rider)`
      );
    }
    assert(
      Number.isFinite(cumulativePremium) && cumulativePremium >= 0,
      `Invalid cumulativePremium at year ${rawRow.year}`
    );
    assert(
      cumulativePremium + 1e-6 >= previousCum,
      `cumulativePremium must be non-decreasing at year ${rawRow.year}`
    );
    previousCum = cumulativePremium;

    let rowPremium = null;
    if (Object.hasOwn(rawRow, 'premium') && rawRow.premium != null) {
      assert(
        Number.isFinite(rawRow.premium) && rawRow.premium >= 0,
        `Invalid premium at year ${rawRow.year}`
      );
      rowPremium = rawRow.premium;
      premiumSum += rowPremium;
    } else {
      hasAllRowPremiums = false;
    }

    for (const [key, person] of [
      ['age1', p.insured1],
      ['age2', p.insured2],
    ]) {
      if (Object.hasOwn(rawRow, key)) {
        const expected = person ? person.age + rawRow.year : null;
        assert(
          rawRow[key] === expected || (key === 'age1' && expected > 105 && rawRow[key] === null),
          `${key} mismatch at year ${rawRow.year}`
        );
      }
    }

    const rowOut = {
      year: rawRow.year,
      age1: p.insured1.age + rawRow.year <= 105 ? p.insured1.age + rawRow.year : null,
      age2: p.insured2 ? p.insured2.age + rawRow.year : null,
      premium: rowPremium,
      cumulativePremium,
      survival,
      death: rawRow.death,
      criticalIllness: rawRow.criticalIllness,
      deathPlot: deathSeries === 'deathPlusRiderCv' ? rawRow.deathPlusRiderCv : rawRow.death,
    };
    for (const key of archivalKeys) {
      if (Object.hasOwn(rawRow, key) && rawRow[key] !== undefined) {
        rowOut[key] = rawRow[key];
      }
    }
    return rowOut;
  });

  assert(sourceRows[0].year === 1, 'Source must start at policy year 1');
  const finalYear = sourceRows.at(-1).year;
  assert(finalYear >= p.paymentYears, 'Source ends before payment period');
  assert(
    Math.abs(sourceRows.at(-1).cumulativePremium - p.totalPremium) < 1.0,
    `Final cumulativePremium (${sourceRows.at(-1).cumulativePremium}) does not match totalPremium (${p.totalPremium})`
  );
  if (hasAllRowPremiums) {
    assert(
      Math.abs(premiumSum - p.totalPremium) <= p.paymentYears,
      `Sum of per-row premiums (${premiumSum}) exceeds rounding tolerance vs totalPremium (${p.totalPremium})`
    );
  }

  const variablePremium = hasAllRowPremiums
    ? sourceRows.some(
        (r) =>
          r.year <= p.paymentYears && Math.abs((r.premium ?? 0) - Math.round(firstYearPremium)) > 1
      ) || !fixedLevelPremium
    : !fixedLevelPremium;

  const curve = sourceRows;
  const chart = p.chart ?? {};
  const peak =
    Math.max(
      p.totalPremium,
      ...curve.flatMap((r) => [r.cumulativePremium, r.survival, r.deathPlot, r.criticalIllness])
    ) / 10000;
  const yStepWan = chart.yStepWan ?? niceStep((peak * 1.22) / 7);
  const yMaxWan = chart.yMaxWan ?? Math.ceil((peak * 1.22) / yStepWan) * yStepWan;
  assert(
    Number.isFinite(yMaxWan) &&
      yMaxWan >= peak &&
      Number.isFinite(yStepWan) &&
      yStepWan > 0 &&
      yMaxWan / yStepWan <= 20,
    'Invalid or truncated Y axis'
  );

  const x = (t) => PLOT.l + ((t - 1) / (finalYear - 1)) * (PLOT.r - PLOT.l);
  const y = (v) => PLOT.b - (v / 10000) / yMaxWan * (PLOT.b - PLOT.t);

  // Milestones: exact break-even (optional if never reached) + in-range age-105 events + endpoint
  const breakEven = curve.find((r) => r.survival >= r.cumulativePremium) ?? null;
  if (breakEven) {
    for (let yr = 1; yr <= breakEven.year; yr++) {
      assert(
        curve.some((r) => r.year === yr),
        `Missing exact break-even data: supply annual rows through year ${breakEven.year}`
      );
    }
  }

  const age105Years = [p.insured1, p.insured2]
    .filter(Boolean)
    .map((person, index) => ({ insured: index + 1, year: 105 - person.age }))
    .filter((event) => event.year >= 1 && event.year <= finalYear);

  const availableYears = new Set(sourceRows.map((r) => r.year));
  for (const event of age105Years) {
    assert(
      availableYears.has(event.year),
      `Missing source benefits for insured ${event.insured} at age 105 (policy year ${event.year})`
    );
  }
  const endpointIsAge105 = age105Years.some((e) => e.year === finalYear);
  const initialMultiple = Math.floor(curve[0].criticalIllness / p.totalPremium);
  let maxMultiple = initialMultiple;
  const ciMultipleEvents = [];
  for (let i = 1; i < curve.length; i++) {
    const r = curve[i];
    const m = Math.floor(r.criticalIllness / p.totalPremium);
    if (m > maxMultiple && m >= 1) {
      ciMultipleEvents.push({
        year: r.year,
        multiple: m,
        criticalIllness: r.criticalIllness,
        ratio: Number((r.criticalIllness / p.totalPremium).toFixed(4)),
      });
      maxMultiple = m;
    }
  }
  const ciMultipleByYear = Object.fromEntries(
    ciMultipleEvents.map((e) => [e.year, e.multiple])
  );

  const requiredYears = uniqueSorted([
    ...(breakEven ? [breakEven.year] : []),
    ...ciMultipleEvents.map((e) => e.year),
    ...age105Years.map((e) => e.year),
    finalYear,
  ]);

  const milestoneYears = uniqueSorted(requiredYears);
  if (chart.milestoneYears) {
    assert(
      Array.isArray(chart.milestoneYears) &&
        JSON.stringify(chart.milestoneYears) === JSON.stringify(milestoneYears),
      'chart.milestoneYears must match computed break-even, CI premium-multiple crossings, and fixed milestones'
    );
  }

  // Compute right-side endpoint stacked layout first and reserve its bounding boxes
  const last = curve.at(-1);
  const endAgeCount = (last.age1 === null ? 0 : 1) + (last.age2 === null ? 0 : 1);
  const premEndY = y(p.totalPremium);
  const endpointRaw = [
    { key: 'criticalIllness', value: last.criticalIllness, dotY: y(last.criticalIllness) },
    { key: 'survival', value: last.survival, dotY: y(last.survival) },
    { key: 'deathPlot', value: last.deathPlot, dotY: y(last.deathPlot) },
  ];
  const minEndY = PLOT.t + 68;
  const maxEndYPreferred = Math.min(PLOT.b - 115, premEndY - 62);
  const maxEndY =
    maxEndYPreferred >= minEndY + 56 * 2 ? maxEndYPreferred : PLOT.b - 40;
  const endpointLayout = spreadVerticalPositions(endpointRaw, 56, minEndY, maxEndY);
  const endTopLabelY = endpointLayout[0].labelY;
  const endBottomLabelY = endpointLayout[endpointLayout.length - 1].labelY;

  const boxes = [
    {
      left: PLOT.r - 12,
      right: 2710,
      top: endTopLabelY - 66 - Math.max(0, endAgeCount - 1) * 32,
      bottom: endBottomLabelY + 26,
    },
    {
      left: PLOT.r - 12,
      right: 2710,
      top: premEndY - 34,
      bottom: premEndY + 52,
    },
  ];

  // Collision check against all 4 plotted polylines
  const seriesKeys = ['criticalIllness', 'survival', 'deathPlot', 'cumulativePremium'];
  const crossesAnyCurve = (box) =>
    seriesKeys.some((key) => {
      const pts = curve.map((r) => ({ x: x(r.year), y: y(r[key]) }));
      return pts.slice(1).some((b, i) => {
        const a = pts[i];
        const left = Math.max(a.x, box.left - 12);
        const right = Math.min(b.x, box.right + 12);
        if (left > right) return false;
        const yl = a.y + ((b.y - a.y) * (left - a.x)) / (b.x - a.x);
        const yr = a.y + ((b.y - a.y) * (right - a.x)) / (b.x - a.x);
        return Math.min(yl, yr) <= box.bottom + 12 && Math.max(yl, yr) >= box.top - 12;
      });
    });

  const intersectsBox = (a, b) =>
    a.left < b.right + 16 &&
    a.right + 16 > b.left &&
    a.top < b.bottom + 14 &&
    a.bottom + 14 > b.top;

  const interior = milestoneYears.filter((yr) => yr !== finalYear);
  const defaultBoxW = 286;

  let callouts;
  if (chart.callouts) {
    assert(
      Array.isArray(chart.callouts) && chart.callouts.length === interior.length,
      `Invalid chart.callouts: expected ${interior.length} entries`
    );
    callouts = chart.callouts.map((q, i) => {
      const yr = interior[i];
      const row = curve.find((r) => r.year === yr);
      const ageCount = Math.max(1, (row.age1 === null ? 0 : 1) + (row.age2 === null ? 0 : 1));
      const showPremium =
        q.showPremium ?? (yr <= p.paymentYears || yr === breakEven?.year);
      const boxW =
        q.boxW ?? (yr === breakEven?.year && ciMultipleByYear[yr] ? 328 : defaultBoxW);
      const boxH = q.boxH ?? 20 + 28 + 29 * ageCount + 27 * (showPremium ? 4 : 3);
      assert(
        ['tx', 'ty', 'ax', 'ay'].every((k) => Number.isFinite(q[k])),
        `Invalid callout coordinates for year ${yr}`
      );
      const placement =
        q.placement ??
        (q.ty + boxH <= Math.min(y(row.criticalIllness), y(row.survival), y(row.deathPlot))
          ? 'above'
          : 'below');
      return {
        year: yr,
        tx: q.tx,
        ty: q.ty,
        boxW,
        boxH,
        showPremium,
        ax: q.ax,
        ay: q.ay,
        placement,
      };
    });
  } else {
    const laneTops = [430, 632, 824];
    const sweepTops = Array.from({ length: 32 }, (_, i) => 426 + i * 20);
    callouts = interior.map((yr, index) => {
      const row = curve.find((r) => r.year === yr);
      const px = x(yr);
      const ageCount = Math.max(1, (row.age1 === null ? 0 : 1) + (row.age2 === null ? 0 : 1));
      const showPremium = yr <= p.paymentYears || yr === breakEven?.year;
      const boxW = yr === breakEven?.year && ciMultipleByYear[yr] ? 328 : defaultBoxW;
      const boxH = 20 + 28 + 29 * ageCount + 27 * (showPremium ? 4 : 3);
      const gridX = Array.from({ length: 38 }, (_, i) =>
        clamp(PLOT.l + 16 + i * 52, PLOT.l + 16, PLOT.r - boxW - 16)
      );

      const rotatedLanes = [
        laneTops[index % 2],
        laneTops[(index + 1) % 2],
        laneTops[2],
      ];
      const yCandidates = uniqueSorted([]).concat(
        rotatedLanes,
        sweepTops.filter((ty) => !rotatedLanes.includes(ty))
      );
      const sortedGridX = [...gridX].sort(
        (a, b) => Math.abs(a + boxW / 2 - px) - Math.abs(b + boxW / 2 - px)
      );
      const xCandidates = [
        ...new Set(
          [
            px - boxW / 2,
            px - boxW + 18,
            px - 18,
            px - boxW * 0.75,
            px - boxW * 0.25,
            ...sortedGridX,
          ].map((v) => Math.round(clamp(v, PLOT.l + 16, PLOT.r - boxW - 16)))
        ),
      ];

      let best = null;
      // Score candidates strongly by horizontal proximity to px, preferring alternating lanes (index % 2)
      // so callouts remain in strict left-to-right chronological order with short vertical leaders.
      for (const tx of xCandidates) {
        const horizDist = Math.abs(tx + boxW / 2 - px);
        if (best && horizDist > best.horizDist + 160 && horizDist > 220) continue;
        for (const ty of yCandidates) {
          const box = { left: tx, right: tx + boxW, top: ty, bottom: ty + boxH };
          if (
            box.top < PLOT.t + 6 ||
            box.bottom > PLOT.b - 18 ||
            boxes.some((other) => intersectsBox(box, other)) ||
            crossesAnyCurve(box)
          ) {
            continue;
          }
          const laneIdx = rotatedLanes.indexOf(ty);
          const lanePenalty =
            laneIdx === 0
              ? 0
              : laneIdx === 1
                ? 65
                : laneIdx === 2
                  ? 120
                  : 180 + Math.abs(ty - laneTops[index % 2]) * 0.25;
          const score = horizDist * 2.0 + lanePenalty;
          if (!best || score < best.score) {
            best = { tx, ty, box, horizDist, score };
          }
        }
      }
      assert(
        best,
        `Unable to place life-ci callout for policy year ${yr} without overlap; specify chart.callouts for all ${interior.length} non-endpoint milestones`
      );
      boxes.push(best.box);

      const minBenefitY = Math.min(y(row.criticalIllness), y(row.survival), y(row.deathPlot));
      const placement = best.ty + boxH <= minBenefitY + 2 ? 'above' : 'below';
      const ax = clamp(px, best.tx + 24, best.tx + boxW - 24);
      const ay = placement === 'above' ? best.ty + boxH : best.ty;
      return { year: yr, tx: best.tx, ty: best.ty, boxW, boxH, showPremium, ax, ay, placement };
    });
  }

  const stem =
    chart.stem ?? `${p.caseName ?? '保单重疾'}_${p.paymentYears}年交_含红利综合利益曲线`;
  assert(
    stem && !/[\\/:*?"<>|]/.test(stem) && stem !== '.' && stem !== '..',
    'Invalid output stem'
  );

  const gaps = milestoneYears.slice(1).map((yr, idx) => yr - milestoneYears[idx]);
  const selection = {
    breakEvenYear: breakEven ? breakEven.year : null,
    breakEvenBasis: '含红利生存总利益首次达到累计所交保费（计划书原值演示）',
    ciMultipleBasis: '含红利重疾保险金每超过累计所交保费1倍（整倍数首次达到年份）',
    initialCiMultiple: initialMultiple,
    ciMultipleEvents,
    ciMultipleByYear,
    age105Years,
    requiredYears,
    endpointYear: finalYear,
    endpointIsAge105,
    gaps,
    minimumGapYears: gaps.length ? Math.min(...gaps) : null,
    selectionRule:
      'exact break-even (if reached), every +1x CI-to-total-premium integer multiple crossing, age-105 event(s), and endpoint',
  };

  return {
    plan: { ...p, dataScope, scopeNote, deathSeries, firstYearPremium, riders },
    sourceRows,
    curve,
    deathSeries,
    firstYearPremium,
    variablePremium,
    finalYear,
    milestoneYears,
    ciMultipleByYear,
    ciMultipleEvents,
    breakEven,
    yMaxWan,
    yStepWan,
    stem,
    callouts,
    endpointLayout,
    plot: PLOT,
    selection,
  };
}

module.exports = { normalizeLifeCi, PLOT };
