# plan.json 数据约定

```json
{
  "product": "平安御享禧越终身寿险（分红型）",
  "source": "当前PDF或截图的绝对路径",
  "sourcePages": [3, 11, 12],
  "unit": "元",
  "illustrationRates": {
    "guaranteedRate": 0.0175,
    "totalRate": 0.0297,
    "source": "实际来源页码/原图稳定阶段保证利益及含红利总利益的年增长率列"
  },
  "dataScope": "main",
  "insured1": {"age": 53, "sex": "男性"},
  "insured2": {"age": 17, "sex": "男性"},
  "annualPremium": 158000,
  "paymentYears": 8,
  "totalPremium": 1264000,
  "rows": [
    {"year": 1, "dividend": 17999, "guaranteed": 17628, "sourcePage": 11},
    {"year": 88, "dividend": 13495020, "guaranteed": 4908240, "sourcePage": 12}
  ]
}
```

上面仅演示结构，不是完整可出图数据。录入实际表全部行，不只摘标注节点。`dividend`=含红利生存总利益，`guaranteed`=保证生存总利益。没有含红利列时不能虚造第二条线，应按实际范围适配本模板。

在标准双线渲染器中，`illustrationRates`为必填，两个利率都用小数（1.75%=0.0175）；填写当前计划书核实的来源数值，不能直接复制本例。此约定不要求单系列分支补造利率；没有同口径保证利益时按[养老单系列规则](pension-single-series.md)使用独立适配器，不给本标准模型填0或伪造保证值。没有明确利率时核对足够长的稳定阶段利益表，区分表格四舍五入的年增长率、保额递增率、产品预定利率、IRR；不能把后几者直接替代生存总利益年增长率。无法确认时先核实缺失数值，不强填。`source`记录实际取数页/列与口径。渲染器自动计算差额；底部标题统一为“利益计算”，大字显示`1.75% + 1.22% = 2.97%`，在三个百分比分别下方用小字标注“保证利益”“分红利益”“总利益”。大字公式不混入文字标签；图片不使用“演示利率”标题。三块底部汇总等距居中，以浅灰竖线分隔。

默认不写 `scenario`，脚本原样用计划书两列。`growthRate: 0.032` 不能作为顶层默认字段。仅用户明确要求时另写：

```json
"scenario": {
  "growthRate": 0.032,
  "baseYear": 8,
  "userRequest": "用户原话：用3.2%再做一张",
  "baseReason": "原表第8年跳升后，第9年起进入约2.97%的稳定增长阶段"
}
```

公式 `dividend(t) = dividend(baseYear) × (1 + growthRate)^(t - baseYear)`，仅 `t > baseYear` 生效。至基期必须有连续年度原值，保证利益保持原表值。`baseReason`必须说明当前表的跳升结束位置和下一年的增长变化；不能从同龄、同保费的另一产品继承基期。`illustrationRates.source`记录的是原表核实的后期增长展示口径，它不要求从基期到期末的原始数值恒定增长，也不能拿末段百分比重算保证利益。`userRequest`须来自当前任务，不复制样例授权。若用户只说“分红率”而含义不清，应说明本模板测算的是生存总利益增长，不能当成实际分红利率。

指定3.2%时，`illustrationRates`仍保存计划书原值，`scenario.growthRate=0.032`代表修改后的**总**演示利率。渲染器保持 `guaranteedRate=0.0175`，将分红展示差额从0.0122改为0.0145，底部利率区大字变为`1.75% + 1.45% = 3.2%`，下方三项小字仍为“保证利益”“分红利益”“总利益”。保证利益金额和保底利率都不得改动；3.2%不能再叠加保底。利率差额为本图展示拆分，不代表两个利益金额的独立收益率可简单相加。这段变化说明仅供模型遵循，写入校验数据即可，不能作为备注渲染到图里。

组合口径：标准双线模型使用 `dataScope: "combined-approximate"`，且必须写 `scopeNote` 用于上部说明，例如“利益沿用原图组合数据，保费及倍数以主险累计保费为基准”。`main`表示已核实取自主险利益表，不能仅剔除附险保费就标main。两条利益列必须属于同一组合；只有主险保证明细不能给组合含红利列充当保证值。组合的额外趸交保费、真实累计保费及来源行可另存 `additionalPremium`、`sourceCumulativePremium`，不要塞进标准模型会按固定主险年交校验的 `cumulativePremium`。检验组合总利益首次达到累计保费时，另外对真实组合累计保费执行断言；若标准模型的主险口径给出不同首次年份，应适配阈值逻辑，不能隐瞒差异。所有 `sourcePage`/`sourcePages` 使用PDF物理页号，并在原始行中保留来源文字；不把页脚印刷页码当作物理索引。

`rows`按年度升序、唯一，金额为非负元数。可选 `age1`/`age2`为年末年龄，与投保年龄和年度一致；被保人1超过105岁时允许null。可选 `premium`/`cumulativePremium`用于核对年交金额；本脚本用于固定年交计划，不等额交费须先适配模型，不能强行均分。单人计划不写insured2。

可选 `chart`：

```json
"chart": {
  "stem": "当前案例_增额寿利益曲线",
  "yMaxWan": 2000,
  "yStepWan": 250
}
```

通常省略 `milestoneYears` 和 `callouts`，让脚本按新规则自动生成可变数量节点。回本节点为含红利生存总利益首次达到当年累计已交保费的年B，显示“第X年 · 回本”，须有连续早期年度证据。固定节点为B、`105 - insured1.age`、`105 - insured2.age`，同年去重；期末就是其中一人的105岁，不额外增加一处。过程节点改为**含红利生存总利益每超过累计总保费1倍（整倍数首次达到年份）标一次**（标题显示`超2倍`、`超3倍`……，若与回本同年且≥2倍则合并显示`回本 · 超N倍`），与任意固定节点相差小于或等于3年则跳过；长周期超10个过程节点或拥挤时自动收紧最小倍数间隔（`4→5→6→8→10`年）防止遮挡。固定105岁即使彼此很近或早于回本也都保留，不受3年规则删除。

若显式指定`chart.milestoneYears`，数组必须完全等于自动生成结果，不允许旧五节点或旧十年数组覆盖。自定义`chart.callouts`为全部非期末节点逐一提供`{tx,ty,ax,ay}`，长度为实际节点数减一，不再固定4个。精确固定或倍数节点缺少保证利益原值会报错，须补取原表，不得插值；指定增长假设也不能将缺失保证值变成已知值。`validation.json.milestoneSelection`记录`requiredYears`、`endpointIsAge105`、`multipleEvents`、`multipleByYear`、`skippedMultipleYears`及`minMultipleGapYears`，便于验证没有漏标、重复或虚构年龄。

配色、画布、字体固定在渲染器中。源数据必须覆盖回本前连续年度及所有应标注节点；期末以完整计划书中某位被保险人105岁的实际年度为准，来源没有则补全资料，不自动外推。Y轴不得截断任一条利益线或总保费。

---

## 增额寿绑定重疾（`chartType: "life-ci"`）数据约定

```json
{
  "chartType": "life-ci",
  "product": "平安倍佑福终身寿险（分红型）及附加险",
  "source": "当前PDF或截图的绝对路径",
  "unit": "元",
  "dataScope": "combined",
  "insured1": {"age": 12, "sex": "女性"},
  "firstYearPremium": 9496.28,
  "paymentYears": 20,
  "totalPremium": 189781,
  "basicCiSumInsured": 300000,
  "deathSeries": "death",
  "rows": [
    {
      "year": 1,
      "age1": 13,
      "premium": 9496,
      "cumulativePremium": 9496,
      "survival": 393,
      "death": 5747,
      "deathPlusRiderCv": 5904,
      "criticalIllness": 300066,
      "guaranteedSurvival": 386,
      "guaranteedDeath": 5743,
      "guaranteedCriticalIllness": 300000,
      "sourcePage": 16
    }
  ]
}
```

- 顶层 `chartType` 必须为 `"life-ci"`，`render.cjs` 将自动分发至 `life-ci-render.cjs`；**禁止**传 `growthRate` 或 `scenario`（全含红利曲线均按来源原值绘制）。
- `firstYearPremium`（兼容 `annualPremium`）为首年实交保费；`totalPremium` 为组合累计所交总保费。若各年保费不等（如附加 19 年交豁免险），必须逐行填写 `cumulativePremium`（允许整数取整 `premium` 之和与 `totalPremium` 相差 ≤ `paymentYears` 元）。
- `rows` 必填字段：`year`（自 1 起升序唯一整数）、`survival`（兼容 `dividend` 别名）、`death`（`身故总利益`）、`criticalIllness`（`重大疾病保险金`）。不强求 `death`/`survival`/`criticalIllness` 单调递增（如年龄段身故比例 160%→140% 切换时会自然回落）。
- 可选字段：`deathSeries`（默认 `"death"`，显式指定 `"deathPlusRiderCv"` 时改绘 `deathPlusRiderCv`）、`basicCiSumInsured`（在顶部胶囊卡显示`基本重疾保额`及底部重疾倍率副标）、`riders`、以及归档字段 `deathPlusRiderCv` / `guaranteedSurvival` / `guaranteedDeath` / `guaranteedCriticalIllness` / `mildCi` / `moderateCi` / `sourcePage`。
- 可选 `chart`：`stem`、`title`（默认`保单利益与重疾保障曲线`，不得含“增额寿”）、`eyebrow`、`yMaxWan`、`yStepWan`、`milestoneYears`（须与自动计算的回本 + 重疾超保费整倍数 + 105 岁/期末序列完全一致）、`callouts`（长度等于非期末节点数）。

