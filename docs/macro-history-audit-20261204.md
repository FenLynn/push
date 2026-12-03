# 宏观历史逐条审计

只读核查时间（UTC）：2026-12-03T16:01:16.155241+00:00。共 373 条序列、62 个分组。

有效 373；错误 0；空序列 0；默认请求截短 197；旧原始频率保留期损失 72。

这是修复前的线上基线，不把月度汇总称为原始日价；不把缺期计为零，也不把来源提供的估计序列改称实测。

表内首尾日期是实际观测，不是查询参数或界面时间选项。`汇总` 表示早期原始频率已压缩；该问题与请求截短分别记录。

## activity

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.activity.all.fixed_asset_cumulative`<br>固定资产投资累计 | monthly / monthly | 2012-02-29 | 2026-10-31 | 163 | 否 | — |
| `finance.activity.all.fixed_asset_investment`<br>固定资产投资当月值 | monthly / monthly | 2012-03-31 | 2026-10-31 | 148 | 否 | — |
| `finance.activity.all.fixed_asset_yoy`<br>固定资产投资当月同比 | monthly / monthly | 2013-03-31 | 2026-10-31 | 138 | 否 | — |
| `finance.activity.all.industrial_cumulative_yoy`<br>工业增加值累计同比 | monthly / monthly | 2008-02-29 | 2026-10-31 | 207 | 否 | — |
| `finance.activity.all.industrial_yoy`<br>规模以上工业增加值同比 | monthly / monthly | 2008-02-29 | 2026-10-31 | 195 | 否 | — |
| `finance.activity.all.retail_sales`<br>社会消费品零售额当月值 | monthly / monthly | 2008-01-31 | 2026-10-31 | 196 | 否 | — |
| `finance.activity.all.retail_sales_cumulative`<br>社会消费品零售额累计 | monthly / monthly | 2008-01-31 | 2026-10-31 | 211 | 否 | — |
| `finance.activity.all.retail_sales_cumulative_yoy`<br>社会消费品零售额累计同比 | monthly / monthly | 2008-01-31 | 2026-10-31 | 211 | 否 | — |
| `finance.activity.all.retail_sales_yoy`<br>社会消费品零售额同比 | monthly / monthly | 2008-01-31 | 2026-10-31 | 196 | 否 | — |

## ageing

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.ageing.all.age_65_share`<br>65岁及以上人口占比 | annual / annual | 1982-12-31 | 2025-12-31 | 38 | 否 | — |
| `finance.ageing.all.gross_dependency_ratio`<br>总抚养比 | annual / annual | 1982-12-31 | 2025-12-31 | 38 | 否 | — |
| `finance.ageing.all.old_dependency_ratio`<br>老年抚养比 | annual / annual | 1982-12-31 | 2025-12-31 | 38 | 否 | — |

## bond

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.bond.all.spread`<br>国债期限利差 | daily / monthly | 2002-01-01 | 2026-12-01 | 300 | 是 | 汇总 |
| `finance.bond.all.y10`<br>中国国债 10年 | daily / monthly | 2002-01-01 | 2026-12-01 | 300 | 是 | 汇总 |
| `finance.bond.all.y2`<br>中国国债 2年 | daily / monthly | 2002-01-01 | 2026-12-01 | 300 | 是 | 汇总 |

## capacity

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.capacity.auto`<br>汽车产能利用率 | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 14 | 否 | — |
| `finance.kvcore.capacity.chemical`<br>化工产能利用率 | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 14 | 否 | — |
| `finance.kvcore.capacity.electronics`<br>电子设备产能利用率 | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 14 | 否 | — |
| `finance.kvcore.capacity.manufacturing`<br>制造业产能利用率 | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 14 | 否 | — |
| `finance.kvcore.capacity.nonmetal`<br>非金属矿物产能利用率 | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 14 | 否 | — |
| `finance.kvcore.capacity.steel`<br>钢铁产能利用率 | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 14 | 否 | — |
| `finance.kvcore.capacity.total`<br>工业产能利用率 | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 12 | 否 | — |

## commodity

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.commodity.all.close`<br>COMEX 黄金收盘价 | daily / monthly | 2016-07-01 | 2026-12-01 | 126 | 是 | 汇总 |

## commodityindex

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.commodityindex.all.index`<br>大宗商品价格指数 | daily / monthly | 2011-12-01 | 2026-12-01 | 181 | 是 | 汇总 |

## coreprices

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.coreprices.core_mom`<br>核心CPI环比 | monthly / monthly | 2021-12-31 | 2026-10-31 | 59 | 否 | — |
| `finance.kvcore.coreprices.core_yoy`<br>核心CPI同比 | monthly / monthly | 2021-12-31 | 2026-10-31 | 59 | 否 | — |
| `finance.kvcore.coreprices.food_mom`<br>食品CPI环比 | monthly / monthly | 2021-12-31 | 2026-10-31 | 59 | 否 | — |
| `finance.kvcore.coreprices.food_yoy`<br>食品CPI同比 | monthly / monthly | 2021-12-31 | 2026-10-31 | 59 | 否 | — |
| `finance.kvcore.coreprices.goods_mom`<br>消费品CPI环比 | monthly / monthly | 2021-12-31 | 2026-10-31 | 59 | 否 | — |
| `finance.kvcore.coreprices.goods_yoy`<br>消费品CPI同比 | monthly / monthly | 2021-12-31 | 2026-10-31 | 59 | 否 | — |
| `finance.kvcore.coreprices.nonfood_mom`<br>非食品CPI环比 | monthly / monthly | 2021-12-31 | 2026-10-31 | 59 | 否 | — |
| `finance.kvcore.coreprices.nonfood_yoy`<br>非食品CPI同比 | monthly / monthly | 2021-12-31 | 2026-10-31 | 59 | 否 | — |
| `finance.kvcore.coreprices.services_mom`<br>服务CPI环比 | monthly / monthly | 2021-12-31 | 2026-10-31 | 59 | 否 | — |
| `finance.kvcore.coreprices.services_yoy`<br>服务CPI同比 | monthly / monthly | 2021-12-31 | 2026-10-31 | 59 | 否 | — |

## cpi

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.cpi.all.cpi_m`<br>CPI 环比 | monthly / monthly | 2008-01-01 | 2026-10-01 | 226 | 否 | — |
| `finance.cpi.all.cpi_y`<br>CPI 同比 | monthly / monthly | 2008-01-01 | 2026-10-01 | 226 | 否 | — |

## creditstructure

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.creditstructure.corporate_bond_ytd`<br>企业债券净融资（年内累计） | monthly / monthly | 2026-03-31 | 2026-10-31 | 8 | 否 | — |
| `finance.kvcore.creditstructure.enterprise_long_ytd`<br>企业中长期贷款（年内新增） | monthly / monthly | 2026-03-31 | 2026-10-31 | 8 | 否 | — |
| `finance.kvcore.creditstructure.enterprise_short_ytd`<br>企业短期贷款（年内新增） | monthly / monthly | 2026-03-31 | 2026-10-31 | 8 | 否 | — |
| `finance.kvcore.creditstructure.government_bond_ytd`<br>政府债券净融资（年内累计） | monthly / monthly | 2026-03-31 | 2026-10-31 | 8 | 否 | — |
| `finance.kvcore.creditstructure.household_long_ytd`<br>住户中长期贷款（年内新增） | monthly / monthly | 2026-03-31 | 2026-10-31 | 8 | 否 | — |
| `finance.kvcore.creditstructure.household_short_ytd`<br>住户短期贷款（年内新增） | monthly / monthly | 2026-03-31 | 2026-10-31 | 8 | 否 | — |
| `finance.kvcore.creditstructure.paper_ytd`<br>票据融资（年内新增） | monthly / monthly | 2026-03-31 | 2026-10-31 | 8 | 否 | — |

## crossborder

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.crossborder.all.cn_10y`<br>中国国债十年期 | daily / monthly | 2002-01-01 | 2026-12-01 | 300 | 是 | 汇总 |
| `finance.crossborder.all.spread`<br>美债减中债利差 | daily / monthly | 2002-01-01 | 2026-12-01 | 300 | 是 | 汇总 |
| `finance.crossborder.all.us_10y`<br>美国国债十年期 | daily / monthly | 2002-01-01 | 2026-12-01 | 300 | 是 | 汇总 |

## demography

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.demography.all.birth_population`<br>出生人口（按官方出生率推算） | annual / annual | 1950-12-31 | 2025-12-31 | 76 | 否 | — |
| `finance.demography.all.birth_rate`<br>人口出生率 | annual / annual | 1949-12-31 | 2025-12-31 | 77 | 否 | — |
| `finance.demography.all.death_population`<br>死亡人口（按官方死亡率推算） | annual / annual | 1950-12-31 | 2025-12-31 | 76 | 否 | — |
| `finance.demography.all.death_rate`<br>人口死亡率 | annual / annual | 1949-12-31 | 2025-12-31 | 77 | 否 | — |
| `finance.demography.all.natural_growth_rate`<br>人口自然增长率 | annual / annual | 1949-12-31 | 2025-12-31 | 77 | 否 | — |

## dollarfunding

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.dollarfunding.sofr`<br>SOFR担保隔夜融资利率 | daily / daily | 2018-04-02 | 2026-12-01 | 2164 | 否 | — |
| `finance.kvcore.dollarfunding.volume`<br>SOFR成交量 | daily / daily | 2018-04-02 | 2026-12-01 | 2164 | 否 | — |

## electricity

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.electricity.all.cumulative`<br>全社会累计用电量 | monthly / monthly | 2003-12-31 | 2026-10-31 | 244 | 是 | — |
| `finance.electricity.all.electricity_cumulative_yoy`<br>累计用电同比 | monthly / monthly | 2003-12-31 | 2026-10-31 | 242 | 是 | — |
| `finance.electricity.all.electricity_monthly`<br>当月用电量 | monthly / monthly | 2004-10-31 | 2026-10-31 | 219 | 是 | — |

## energyindex

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.energyindex.all.index`<br>能源价格指数 | daily / monthly | 2011-12-01 | 2026-12-01 | 181 | 是 | 汇总 |

## energyphysical

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.energyphysical.brent_spot`<br>布伦特现货 | daily / daily | 1987-05-20 | 2026-12-01 | 9142 | 是 | — |
| `finance.kvcore.energyphysical.crude_stock`<br>美国商业原油库存（不含SPR） | weekly / weekly | 1982-08-20 | 2026-11-27 | 2305 | 是 | — |
| `finance.kvcore.energyphysical.wti_spot`<br>WTI库欣现货 | daily / daily | 1986-01-02 | 2026-12-01 | 9556 | 是 | — |

## fertility

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.fertility.all.birth_population_un_estimate`<br>出生人口（UN WPP估计） | annual / annual | 1950-12-31 | 2023-12-31 | 74 | 否 | — |
| `finance.fertility.all.total_fertility_rate`<br>总和生育率 | annual / annual | 1950-12-31 | 2023-12-31 | 74 | 否 | — |
| `finance.fertility.all.women_15_49`<br>15-49岁育龄妇女 | annual / annual | 1950-12-31 | 2023-12-31 | 74 | 否 | — |
| `finance.fertility.all.women_20_34`<br>20-34岁妇女 | annual / annual | 1950-12-31 | 2023-12-31 | 74 | 否 | — |

## fiscal

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.fiscal.all.expenditure`<br>全国财政支出 | annual / annual | 1950-12-31 | 2025-12-31 | 76 | 否 | — |
| `finance.fiscal.all.expenditure_growth`<br>财政支出增速 | annual / annual | 1951-12-31 | 2025-12-31 | 75 | 否 | — |
| `finance.fiscal.all.revenue`<br>全国财政收入 | annual / annual | 1950-12-31 | 2025-12-31 | 76 | 否 | — |
| `finance.fiscal.all.revenue_growth`<br>财政收入增速 | annual / annual | 1951-12-31 | 2025-12-31 | 75 | 否 | — |

## fiscalmonthly

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.fiscalmonthly.all.expenditure`<br>累计财政支出 | monthly / monthly | 2025-02-28 | 2025-12-31 | 11 | 否 | — |
| `finance.fiscalmonthly.all.expenditure_cumulative`<br>累计财政支出 | monthly / monthly | 2000-01-31 | 2026-10-31 | 303 | 是 | — |
| `finance.fiscalmonthly.all.expenditure_growth`<br>累计支出增速 | monthly / monthly | 2000-01-31 | 2026-10-31 | 302 | 是 | — |
| `finance.fiscalmonthly.all.expenditure_monthly`<br>当期财政支出 | monthly / monthly | 2000-01-31 | 2026-10-31 | 303 | 是 | — |
| `finance.fiscalmonthly.all.expenditure_monthly_yoy`<br>当期财政支出同比 | monthly / monthly | 2001-01-31 | 2026-10-31 | 283 | 是 | — |
| `finance.fiscalmonthly.all.revenue`<br>累计财政收入 | monthly / monthly | 2025-02-28 | 2025-12-31 | 11 | 否 | — |
| `finance.fiscalmonthly.all.revenue_cumulative`<br>累计财政收入 | monthly / monthly | 2000-02-29 | 2026-10-31 | 285 | 是 | — |
| `finance.fiscalmonthly.all.revenue_growth`<br>累计收入增速 | monthly / monthly | 2000-02-29 | 2026-10-31 | 285 | 是 | — |
| `finance.fiscalmonthly.all.revenue_monthly`<br>当期财政收入 | monthly / monthly | 2000-03-31 | 2026-10-31 | 267 | 是 | — |
| `finance.fiscalmonthly.all.revenue_monthly_yoy`<br>当期财政收入同比 | monthly / monthly | 2001-03-31 | 2026-10-31 | 251 | 是 | — |

## foodprices

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.foodprices.aquatic`<br>水产品批发价格指数 | daily / daily | 2026-12-01 | 2026-12-02 | 2 | 否 | — |
| `finance.kvcore.foodprices.basket`<br>菜篮子批发价格指数 | daily / daily | 2026-12-01 | 2026-12-02 | 2 | 否 | — |
| `finance.kvcore.foodprices.fruit`<br>水果批发价格指数 | daily / daily | 2026-12-01 | 2026-12-02 | 2 | 否 | — |
| `finance.kvcore.foodprices.grains`<br>粮食批发价格指数 | daily / daily | 2026-12-01 | 2026-12-02 | 2 | 否 | — |
| `finance.kvcore.foodprices.livestock`<br>畜产品批发价格指数 | daily / daily | 2026-12-01 | 2026-12-02 | 2 | 否 | — |
| `finance.kvcore.foodprices.oils`<br>食用油批发价格指数 | daily / daily | 2026-12-01 | 2026-12-02 | 2 | 否 | — |
| `finance.kvcore.foodprices.total`<br>农产品批发200批发价格指数 | daily / daily | 2026-12-01 | 2026-12-02 | 2 | 否 | — |
| `finance.kvcore.foodprices.vegetables`<br>蔬菜批发价格指数 | daily / daily | 2026-12-01 | 2026-12-02 | 2 | 否 | — |

## forex

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.forex.all.eur`<br>欧元兑人民币 | daily / monthly | 2002-04-01 | 2026-12-01 | 297 | 是 | 汇总 |
| `finance.forex.all.gbp`<br>英镑兑人民币 | daily / monthly | 2006-08-01 | 2026-12-01 | 245 | 是 | 汇总 |
| `finance.forex.all.jpy`<br>100日元兑人民币 | daily / monthly | 1994-01-01 | 2026-12-01 | 396 | 是 | 汇总 |
| `finance.forex.all.usd`<br>美元兑人民币 | daily / monthly | 1994-01-01 | 2026-12-01 | 396 | 是 | 汇总 |

## fundflow

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.fundflow.all.basket_aum`<br>8只宽基规模估算 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.basket_flow`<br>8只宽基净申购估算 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.basket_flow_20d`<br>20日累计 | daily / daily | 2023-11-13 | 2026-12-02 | 741 | 是 | — |
| `finance.fundflow.all.basket_flow_5d`<br>5日累计 | daily / daily | 2023-10-23 | 2026-12-02 | 756 | 是 | — |
| `finance.fundflow.all.basket_share_alert`<br>份额大变动待核验只数 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_159919_aum`<br>嘉实沪深300规模估算 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.etf_159919_flow`<br>净申购估算 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_159919_flow_20d`<br>20日累计 | daily / daily | 2023-11-13 | 2026-12-02 | 741 | 是 | — |
| `finance.fundflow.all.etf_159919_flow_5d`<br>5日累计 | daily / daily | 2023-10-23 | 2026-12-02 | 756 | 是 | — |
| `finance.fundflow.all.etf_159919_net_shares`<br>份额日增减 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_159919_share_alert`<br>份额变化待核验 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_159919_shares`<br>嘉实沪深300份额 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.etf_510050_aum`<br>华夏上证50规模估算 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.etf_510050_flow`<br>净申购估算 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_510050_flow_20d`<br>20日累计 | daily / daily | 2023-11-13 | 2026-12-02 | 741 | 是 | — |
| `finance.fundflow.all.etf_510050_flow_5d`<br>5日累计 | daily / daily | 2023-10-23 | 2026-12-02 | 756 | 是 | — |
| `finance.fundflow.all.etf_510050_net_shares`<br>份额日增减 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_510050_share_alert`<br>份额变化待核验 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_510050_shares`<br>华夏上证50份额 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.etf_510300_aum`<br>华泰柏瑞沪深300规模估算 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.etf_510300_flow`<br>净申购估算 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_510300_flow_20d`<br>20日累计 | daily / daily | 2023-11-13 | 2026-12-02 | 741 | 是 | — |
| `finance.fundflow.all.etf_510300_flow_5d`<br>5日累计 | daily / daily | 2023-10-23 | 2026-12-02 | 756 | 是 | — |
| `finance.fundflow.all.etf_510300_net_shares`<br>份额日增减 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_510300_share_alert`<br>份额变化待核验 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_510300_shares`<br>华泰柏瑞沪深300份额 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.etf_510310_aum`<br>易方达沪深300规模估算 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.etf_510310_flow`<br>净申购估算 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_510310_flow_20d`<br>20日累计 | daily / daily | 2023-11-13 | 2026-12-02 | 741 | 是 | — |
| `finance.fundflow.all.etf_510310_flow_5d`<br>5日累计 | daily / daily | 2023-10-23 | 2026-12-02 | 756 | 是 | — |
| `finance.fundflow.all.etf_510310_net_shares`<br>份额日增减 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_510310_share_alert`<br>份额变化待核验 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_510310_shares`<br>易方达沪深300份额 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.etf_510330_aum`<br>华夏沪深300规模估算 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.etf_510330_flow`<br>净申购估算 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_510330_flow_20d`<br>20日累计 | daily / daily | 2023-11-13 | 2026-12-02 | 741 | 是 | — |
| `finance.fundflow.all.etf_510330_flow_5d`<br>5日累计 | daily / daily | 2023-10-23 | 2026-12-02 | 756 | 是 | — |
| `finance.fundflow.all.etf_510330_net_shares`<br>份额日增减 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_510330_share_alert`<br>份额变化待核验 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_510330_shares`<br>华夏沪深300份额 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.etf_510500_aum`<br>南方中证500规模估算 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.etf_510500_flow`<br>净申购估算 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_510500_flow_20d`<br>20日累计 | daily / daily | 2023-11-13 | 2026-12-02 | 741 | 是 | — |
| `finance.fundflow.all.etf_510500_flow_5d`<br>5日累计 | daily / daily | 2023-10-23 | 2026-12-02 | 756 | 是 | — |
| `finance.fundflow.all.etf_510500_net_shares`<br>份额日增减 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_510500_share_alert`<br>份额变化待核验 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_510500_shares`<br>南方中证500份额 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.etf_512100_aum`<br>南方中证1000规模估算 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.etf_512100_flow`<br>净申购估算 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_512100_flow_20d`<br>20日累计 | daily / daily | 2023-11-13 | 2026-12-02 | 741 | 是 | — |
| `finance.fundflow.all.etf_512100_flow_5d`<br>5日累计 | daily / daily | 2023-10-23 | 2026-12-02 | 756 | 是 | — |
| `finance.fundflow.all.etf_512100_net_shares`<br>份额日增减 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_512100_share_alert`<br>份额变化待核验 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_512100_shares`<br>南方中证1000份额 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.etf_588000_aum`<br>华夏科创50规模估算 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.etf_588000_flow`<br>净申购估算 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_588000_flow_20d`<br>20日累计 | daily / daily | 2023-11-13 | 2026-12-02 | 741 | 是 | — |
| `finance.fundflow.all.etf_588000_flow_5d`<br>5日累计 | daily / daily | 2023-10-23 | 2026-12-02 | 756 | 是 | — |
| `finance.fundflow.all.etf_588000_net_shares`<br>份额日增减 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_588000_share_alert`<br>份额变化待核验 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.etf_588000_shares`<br>华夏科创50份额 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.margin_balance`<br>沪深融资余额 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.margin_buy`<br>沪深融资买入额 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.margin_net`<br>融资日增减 | daily / daily | 2023-10-17 | 2026-12-02 | 760 | 是 | — |
| `finance.fundflow.all.margin_net_20d`<br>20日累计 | daily / daily | 2023-11-13 | 2026-12-02 | 741 | 是 | — |
| `finance.fundflow.all.margin_net_5d`<br>5日累计 | daily / daily | 2023-10-23 | 2026-12-02 | 756 | 是 | — |
| `finance.fundflow.all.sse_activity`<br>成交额 / 流通市值 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.sse_float`<br>沪市流通市值 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.sse_total`<br>沪市总市值 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.sse_turnover`<br>沪市成交额 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |
| `finance.fundflow.all.trading_day`<br>有效交易日 | daily / daily | 2023-10-16 | 2026-12-02 | 761 | 是 | — |

## fxflows

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.fxflows.crossborder_balance`<br>代客涉外收付款差额 | monthly / monthly | 2010-01-31 | 2026-10-31 | 202 | 否 | — |
| `finance.kvcore.fxflows.crossborder_in`<br>代客涉外收入 | monthly / monthly | 2010-01-31 | 2026-10-31 | 202 | 否 | — |
| `finance.kvcore.fxflows.crossborder_out`<br>代客对外付款 | monthly / monthly | 2010-01-31 | 2026-10-31 | 202 | 否 | — |
| `finance.kvcore.fxflows.settlement_balance`<br>银行结售汇差额 | monthly / monthly | 2010-01-31 | 2026-10-31 | 202 | 否 | — |
| `finance.kvcore.fxflows.settlement_in`<br>银行结汇 | monthly / monthly | 2010-01-31 | 2026-10-31 | 202 | 否 | — |
| `finance.kvcore.fxflows.settlement_out`<br>银行售汇 | monthly / monthly | 2010-01-31 | 2026-10-31 | 202 | 否 | — |

## gdp

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.gdp.all.gdp_cumulative`<br>GDP 累计值 | quarterly / quarterly | 2006-03-31 | 2026-09-30 | 83 | 否 | — |
| `finance.gdp.all.gdp_growth`<br>GDP 同比增速 | quarterly / quarterly | 2006-03-31 | 2026-09-30 | 83 | 否 | — |
| `finance.gdp.all.gdp_single`<br>GDP 当季值 | quarterly / quarterly | 2006-03-31 | 2026-09-30 | 83 | 否 | — |
| `finance.gdp.all.quarter_yoy`<br>GDP 单季度同比 | quarterly / quarterly | 2016-03-31 | 2026-09-30 | 43 | 否 | — |

## globalagri

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.globalagri.corn`<br>玉米（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |
| `finance.kvcore.globalagri.palm`<br>棕榈油（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |
| `finance.kvcore.globalagri.soybeans`<br>大豆（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |
| `finance.kvcore.globalagri.soymeal`<br>豆粕（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |
| `finance.kvcore.globalagri.sugar`<br>国际食糖（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |
| `finance.kvcore.globalagri.wheat`<br>美国硬红冬小麦（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |

## globalenergy

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.globalenergy.brent`<br>布伦特原油（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |
| `finance.kvcore.globalenergy.coal_au`<br>澳洲煤炭（月均） | monthly / monthly | 1970-01-31 | 2026-11-30 | 683 | 是 | — |
| `finance.kvcore.globalenergy.gas_europe`<br>欧洲天然气（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |
| `finance.kvcore.globalenergy.gas_us`<br>美国天然气（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |
| `finance.kvcore.globalenergy.wti`<br>WTI原油（月均） | monthly / monthly | 1982-01-31 | 2026-11-30 | 539 | 是 | — |

## globalfertilizer

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.globalfertilizer.dap`<br>磷酸二铵（月均） | monthly / monthly | 1967-01-31 | 2026-11-30 | 719 | 是 | — |
| `finance.kvcore.globalfertilizer.phosphate`<br>磷矿石（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |
| `finance.kvcore.globalfertilizer.tsp`<br>重过磷酸钙（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |
| `finance.kvcore.globalfertilizer.urea`<br>尿素（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |

## globalmetals

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.globalmetals.aluminum`<br>铝（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |
| `finance.kvcore.globalmetals.copper`<br>铜（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |
| `finance.kvcore.globalmetals.gold`<br>黄金（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |
| `finance.kvcore.globalmetals.iron`<br>铁矿石（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |
| `finance.kvcore.globalmetals.silver`<br>白银（月均） | monthly / monthly | 1960-01-31 | 2026-11-30 | 803 | 是 | — |

## governmentdebt

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.governmentdebt.all.government_debt_ratio`<br>广义政府债务/GDP | quarterly / quarterly | 1995-12-31 | 2026-03-31 | 122 | 否 | — |

## householdincome

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.householdincome.business_ytd`<br>经营净收入（累计） | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 18 | 否 | — |
| `finance.kvcore.householdincome.business_ytd_yoy`<br>经营净收入（累计）名义同比 | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 18 | 否 | — |
| `finance.kvcore.householdincome.consumption_ytd`<br>人均消费支出（累计） | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 18 | 否 | — |
| `finance.kvcore.householdincome.consumption_ytd_real_yoy`<br>人均消费支出（累计）实际同比 | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 18 | 否 | — |
| `finance.kvcore.householdincome.consumption_ytd_yoy`<br>人均消费支出（累计）名义同比 | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 18 | 否 | — |
| `finance.kvcore.householdincome.income_ytd`<br>居民人均可支配收入（累计） | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 18 | 否 | — |
| `finance.kvcore.householdincome.income_ytd_real_yoy`<br>居民人均可支配收入（累计）实际同比 | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 18 | 否 | — |
| `finance.kvcore.householdincome.income_ytd_yoy`<br>居民人均可支配收入（累计）名义同比 | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 18 | 否 | — |
| `finance.kvcore.householdincome.median_ytd`<br>可支配收入中位数（累计） | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 15 | 否 | — |
| `finance.kvcore.householdincome.median_ytd_yoy`<br>可支配收入中位数（累计）名义同比 | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 15 | 否 | — |
| `finance.kvcore.householdincome.property_ytd`<br>财产净收入（累计） | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 18 | 否 | — |
| `finance.kvcore.householdincome.property_ytd_yoy`<br>财产净收入（累计）名义同比 | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 18 | 否 | — |
| `finance.kvcore.householdincome.transfer_ytd`<br>转移净收入（累计） | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 18 | 否 | — |
| `finance.kvcore.householdincome.transfer_ytd_yoy`<br>转移净收入（累计）名义同比 | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 18 | 否 | — |
| `finance.kvcore.householdincome.wage_ytd`<br>工资性收入（累计） | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 18 | 否 | — |
| `finance.kvcore.householdincome.wage_ytd_yoy`<br>工资性收入（累计）名义同比 | quarterly / quarterly | 2022-06-30 | 2026-09-30 | 18 | 否 | — |

## industryprofit

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.industryprofit.inventory`<br>产成品存货 | monthly / monthly | 2026-10-31 | 2026-10-31 | 1 | 否 | — |
| `finance.kvcore.industryprofit.inventory_days`<br>产成品存货周转天数 | monthly / monthly | 2026-10-31 | 2026-10-31 | 1 | 否 | — |
| `finance.kvcore.industryprofit.margin`<br>工业企业营业收入利润率 | monthly / monthly | 2026-10-31 | 2026-10-31 | 1 | 否 | — |
| `finance.kvcore.industryprofit.profit_yoy`<br>工业利润累计同比（可比口径） | monthly / monthly | 2026-10-31 | 2026-10-31 | 1 | 否 | — |
| `finance.kvcore.industryprofit.profit_ytd`<br>工业利润总额（年内累计） | monthly / monthly | 2026-10-31 | 2026-10-31 | 1 | 否 | — |
| `finance.kvcore.industryprofit.receivable_days`<br>应收账款平均回收期 | monthly / monthly | 2026-10-31 | 2026-10-31 | 1 | 否 | — |
| `finance.kvcore.industryprofit.receivables`<br>应收账款 | monthly / monthly | 2026-10-31 | 2026-10-31 | 1 | 否 | — |

## insurance

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.insurance.all.premium_cumulative`<br>累计原保险保费 | monthly / monthly | 2004-09-01 | 2026-10-01 | 266 | 是 | — |
| `finance.insurance.all.premium_cumulative_yoy`<br>累计保费同比 | monthly / monthly | 2005-09-01 | 2026-10-01 | 254 | 是 | — |
| `finance.insurance.all.premium_monthly`<br>当月原保险保费 | monthly / monthly | 2004-10-01 | 2026-10-01 | 265 | 是 | — |

## internationalrate

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.internationalrate.all.cn`<br>中国1年期LPR参考 | event / event | 2019-08-20 | 2026-11-20 | 88 | 否 | — |
| `finance.internationalrate.all.eur`<br>欧洲央行存款便利利率 | event / event | 1999-01-01 | 2026-12-02 | 65 | 是 | — |
| `finance.internationalrate.all.jpy`<br>日本隔夜拆借利率 | event / event | 1985-07-01 | 2026-10-01 | 430 | 是 | — |
| `finance.internationalrate.all.usa`<br>美联储目标区间上限 | event / event | 2008-12-16 | 2026-12-02 | 34 | 否 | — |

## labour

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.labour.all.active_population`<br>经济活动人口 | annual / annual | 2016-12-31 | 2024-12-31 | 9 | 否 | — |
| `finance.labour.all.registered_unemployed`<br>城镇登记失业人数 | annual / annual | 1978-12-31 | 2025-12-31 | 48 | 否 | — |

## lpr

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.lpr.all.lpr1y`<br>LPR 1年期 | monthly / monthly | 2019-08-20 | 2026-11-20 | 88 | 否 | — |
| `finance.lpr.all.lpr1y_unchanged_months`<br>LPR 1年期现值持续 | monthly / monthly | 2019-08-20 | 2026-11-20 | 88 | 否 | — |
| `finance.lpr.all.lpr5y`<br>LPR 5年期以上 | monthly / monthly | 2019-08-20 | 2026-11-20 | 88 | 否 | — |
| `finance.lpr.all.lpr5y_unchanged_months`<br>LPR 5年期现值持续 | monthly / monthly | 2019-08-20 | 2026-11-20 | 88 | 否 | — |
| `finance.lpr.all.unchanged_months`<br>当前报价持续 | monthly / monthly | 2019-08-20 | 2026-11-20 | 88 | 否 | — |

## m1m2gap

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.m1m2gap.all.gap`<br>M1-M2 同比增速差 | monthly / monthly | 1991-12-01 | 2026-10-01 | 364 | 是 | — |
| `finance.m1m2gap.all.m1_growth`<br>M1 同比 | monthly / monthly | 1991-12-01 | 2026-10-01 | 364 | 是 | — |
| `finance.m1m2gap.all.m2_growth`<br>M2 同比 | monthly / monthly | 1991-12-01 | 2026-10-01 | 364 | 是 | — |

## m2

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.m2.all.m2`<br>M2 余额 | monthly / monthly | 1990-12-01 | 2026-10-01 | 376 | 是 | — |
| `finance.m2.all.m2_growth`<br>M2 同比增速 | monthly / monthly | 1991-12-01 | 2026-10-01 | 364 | 是 | — |

## margin

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.margin.all.margin_balance`<br>融资余额 | daily / monthly | 2010-03-01 | 2026-11-01 | 194 | 是 | 汇总 |
| `finance.margin.all.margin_buy`<br>融资买入额 | daily / monthly | 2010-03-01 | 2026-11-01 | 194 | 是 | 汇总 |
| `finance.margin.all.sh_close`<br>上证指数收盘 | daily / monthly | 2010-03-01 | 2026-11-01 | 194 | 是 | 汇总 |

## marketpe

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.marketpe.all.pe`<br>上证平均市盈率 | daily / monthly | 1999-01-01 | 2026-12-01 | 336 | 是 | 汇总 |
| `finance.marketpe.all.sh_close`<br>上证指数收盘 | daily / monthly | 1999-01-01 | 2026-12-01 | 336 | 是 | 汇总 |

## marketreview

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.marketreview.all.bond_10y`<br>中国十年期国债收益率 | daily / monthly | 2005-04-01 | 2026-12-01 | 261 | 是 | 汇总 |
| `finance.marketreview.all.buffett_ratio`<br>巴菲特指标 | daily / monthly | 2008-01-01 | 2026-11-01 | 227 | 是 | 汇总 |
| `finance.marketreview.all.crowding_ratio`<br>月成交额占总市值 | daily / monthly | 2008-01-01 | 2026-11-01 | 227 | 是 | 汇总 |
| `finance.marketreview.all.csi300_close`<br>沪深300指数 | daily / monthly | 2005-04-01 | 2026-12-01 | 261 | 是 | 汇总 |
| `finance.marketreview.all.equity_yield_spread`<br>估值收益率减十年国债 | daily / monthly | 2005-04-01 | 2026-12-01 | 261 | 是 | 汇总 |
| `finance.marketreview.all.gdp_ttm`<br>GDP滚动四季度 | daily / monthly | 2008-01-01 | 2026-11-01 | 227 | 是 | 汇总 |
| `finance.marketreview.all.industry_801010`<br>农林牧渔近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801030`<br>基础化工近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801040`<br>钢铁近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801050`<br>有色金属近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801080`<br>电子近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801110`<br>家用电器近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801120`<br>食品饮料近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801130`<br>纺织服饰近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801140`<br>轻工制造近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801150`<br>医药生物近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801160`<br>公用事业近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801170`<br>交通运输近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801180`<br>房地产近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801200`<br>商贸零售近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801210`<br>社会服务近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801230`<br>综合近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801710`<br>建筑材料近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801720`<br>建筑装饰近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801730`<br>电力设备近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801740`<br>国防军工近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801750`<br>计算机近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801760`<br>传媒近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801770`<br>通信近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801780`<br>银行近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801790`<br>非银金融近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801880`<br>汽车近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801890`<br>机械设备近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801950`<br>煤炭近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801960`<br>石油石化近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801970`<br>环保近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.industry_801980`<br>美容护理近一年涨跌幅 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |
| `finance.marketreview.all.margin_balance`<br>融资余额月末值 | daily / monthly | 2010-03-01 | 2026-11-01 | 194 | 是 | 汇总 |
| `finance.marketreview.all.margin_leverage`<br>融资余额占总市值 | daily / monthly | 2010-03-01 | 2026-11-01 | 194 | 是 | 汇总 |
| `finance.marketreview.all.median_pe`<br>沪深300滚动市盈率中位数 | daily / monthly | 2005-04-01 | 2026-12-01 | 261 | 是 | 汇总 |
| `finance.marketreview.all.monthly_turnover`<br>沪深市场月成交额 | daily / monthly | 2008-01-01 | 2026-11-01 | 227 | 是 | 汇总 |
| `finance.marketreview.all.total_market_cap`<br>沪深市场总市值 | daily / monthly | 2008-01-01 | 2026-11-01 | 227 | 是 | 汇总 |
| `finance.marketreview.all.weighted_pe`<br>沪深300滚动市盈率 | daily / monthly | 2005-04-01 | 2026-12-01 | 261 | 是 | 汇总 |

## marriage

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.marriage.all.divorces`<br>离婚登记 | annual / annual | 2016-12-31 | 2024-12-31 | 9 | 否 | — |
| `finance.marriage.all.first_marriages`<br>初婚登记人数 | annual / annual | 2016-12-31 | 2024-12-31 | 9 | 否 | — |
| `finance.marriage.all.marriages`<br>内地结婚登记 | annual / annual | 2016-12-31 | 2024-12-31 | 9 | 否 | — |

## materialprices

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.materialprices.aluminum_a00`<br>铝锭 A00 | dekadal / dekadal | 2026-09-20 | 2026-11-20 | 6 | 否 | — |
| `finance.kvcore.materialprices.cement_po425`<br>水泥 P.O42.5散装 | dekadal / dekadal | 2026-09-20 | 2026-11-20 | 6 | 否 | — |
| `finance.kvcore.materialprices.coal_5500`<br>动力煤 5500大卡 | dekadal / dekadal | 2026-09-20 | 2026-11-20 | 6 | 否 | — |
| `finance.kvcore.materialprices.copper_1`<br>电解铜 1# | dekadal / dekadal | 2026-09-20 | 2026-11-20 | 6 | 否 | — |
| `finance.kvcore.materialprices.corn_grade2`<br>玉米 黄玉米二等 | dekadal / dekadal | 2026-09-20 | 2026-11-20 | 6 | 否 | — |
| `finance.kvcore.materialprices.glass_5_6`<br>浮法玻璃 5/6mm | dekadal / dekadal | 2026-09-20 | 2026-11-20 | 6 | 否 | — |
| `finance.kvcore.materialprices.lng`<br>液化天然气 | dekadal / dekadal | 2026-09-20 | 2026-11-20 | 6 | 否 | — |
| `finance.kvcore.materialprices.polysilicon_dense`<br>多晶硅 致密料 | dekadal / dekadal | 2026-09-20 | 2026-11-20 | 6 | 否 | — |
| `finance.kvcore.materialprices.rebar_hrb400e`<br>螺纹钢 HRB400E | dekadal / dekadal | 2026-09-20 | 2026-11-20 | 6 | 否 | — |
| `finance.kvcore.materialprices.soymeal_43`<br>豆粕 ≥43% | dekadal / dekadal | 2026-09-20 | 2026-11-20 | 6 | 否 | — |
| `finance.kvcore.materialprices.urea_small`<br>尿素 中小颗粒 | dekadal / dekadal | 2026-09-20 | 2026-11-20 | 6 | 否 | — |
| `finance.kvcore.materialprices.wheat_grade3`<br>小麦 国标三等 | dekadal / dekadal | 2026-09-20 | 2026-11-20 | 6 | 否 | — |
| `finance.kvcore.materialprices.zinc_0`<br>锌锭 0# | dekadal / dekadal | 2026-09-20 | 2026-11-20 | 6 | 否 | — |

## nevsale

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.nevsale.all.nev_retail_sales`<br>新能源乘用车零售销量 | monthly / monthly | 2025-01-01 | 2026-10-01 | 22 | 否 | — |
| `finance.nevsale.all.nev_retail_share`<br>新能源零售渗透率 | monthly / monthly | 2025-07-01 | 2026-10-01 | 16 | 否 | — |
| `finance.nevsale.all.nev_retail_yoy`<br>新能源零售同比 | monthly / monthly | 2026-01-01 | 2026-10-01 | 10 | 否 | — |

## news

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.news.all.news_count`<br>当期新闻条目 | daily / monthly | 2026-07-01 | 2026-12-01 | 6 | 是 | 汇总 |

## oil

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.oil.all.days_current`<br>本轮价格持续 | event / event | 2000-06-06 | 2026-11-27 | 333 | 是 | — |
| `finance.oil.all.diesel`<br>柴油基准价 | event / event | 2000-06-06 | 2026-11-27 | 333 | 是 | — |
| `finance.oil.all.diesel_liter_est`<br>柴油折算估值 | event / event | 2000-06-06 | 2026-11-27 | 333 | 是 | — |
| `finance.oil.all.gasoline`<br>汽油基准价 | event / event | 2000-06-06 | 2026-11-27 | 333 | 是 | — |
| `finance.oil.all.gasoline_liter_est`<br>汽油折算估值 | event / event | 2000-06-06 | 2026-11-27 | 333 | 是 | — |

## pig

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.pig.all.daily_price`<br>全国瘦肉型生猪日价 | daily / monthly | 2025-12-01 | 2026-12-01 | 13 | 是 | 汇总 |
| `finance.pig.all.futures_price`<br>大商所生猪主连收盘 | daily / monthly | 2021-01-01 | 2026-12-01 | 72 | 是 | 汇总 |
| `finance.pig.all.index`<br>生猪价格指数 | daily / monthly | 2015-01-01 | 2026-11-01 | 143 | 是 | 汇总 |
| `finance.pig.all.transaction_price`<br>生猪成交均价 | daily / monthly | 2015-01-01 | 2026-11-01 | 143 | 是 | 汇总 |

## pmi

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.pmi.all.manufacture`<br>制造业 PMI | monthly / monthly | 2008-01-01 | 2026-11-01 | 227 | 否 | — |
| `finance.pmi.all.non_manufacture`<br>非制造业 PMI | monthly / monthly | 2008-01-01 | 2026-11-01 | 227 | 否 | — |

## pmistructure

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.pmistructure.backlogs`<br>在手订单 | monthly / monthly | 2020-12-31 | 2026-11-30 | 72 | 否 | — |
| `finance.kvcore.pmistructure.delivery`<br>供应商配送 | monthly / monthly | 2020-12-31 | 2026-11-30 | 72 | 否 | — |
| `finance.kvcore.pmistructure.employment`<br>制造业从业人员 | monthly / monthly | 2020-12-31 | 2026-11-30 | 72 | 否 | — |
| `finance.kvcore.pmistructure.expectations`<br>生产经营预期 | monthly / monthly | 2020-12-31 | 2026-11-30 | 72 | 否 | — |
| `finance.kvcore.pmistructure.export_orders`<br>新出口订单 | monthly / monthly | 2020-12-31 | 2026-11-30 | 72 | 否 | — |
| `finance.kvcore.pmistructure.finished_inventory`<br>产成品库存 | monthly / monthly | 2020-12-31 | 2026-11-30 | 72 | 否 | — |
| `finance.kvcore.pmistructure.imports`<br>进口 | monthly / monthly | 2020-12-31 | 2026-11-30 | 72 | 否 | — |
| `finance.kvcore.pmistructure.input_prices`<br>购进价格 | monthly / monthly | 2020-12-31 | 2026-11-30 | 72 | 否 | — |
| `finance.kvcore.pmistructure.manufacturing`<br>制造业PMI | monthly / monthly | 2020-12-31 | 2026-11-30 | 72 | 否 | — |
| `finance.kvcore.pmistructure.new_orders`<br>新订单 | monthly / monthly | 2020-12-31 | 2026-11-30 | 72 | 否 | — |
| `finance.kvcore.pmistructure.output_prices`<br>出厂价格 | monthly / monthly | 2020-12-31 | 2026-11-30 | 72 | 否 | — |
| `finance.kvcore.pmistructure.production`<br>生产 | monthly / monthly | 2020-12-31 | 2026-11-30 | 72 | 否 | — |
| `finance.kvcore.pmistructure.purchases`<br>采购量 | monthly / monthly | 2020-12-31 | 2026-11-30 | 72 | 否 | — |
| `finance.kvcore.pmistructure.raw_inventory`<br>原料库存 | monthly / monthly | 2020-12-31 | 2026-11-30 | 72 | 否 | — |

## policyfunds

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.policyfunds.repo_1d_amount`<br>隔夜逆回购操作量 | daily / daily | 2026-11-24 | 2026-12-03 | 8 | 否 | — |
| `finance.kvcore.policyfunds.repo_1d_rate`<br>隔夜逆回购操作利率 | daily / daily | 2026-11-24 | 2026-12-03 | 8 | 否 | — |

## population

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.population.all.population`<br>年末总人口 | annual / annual | 1949-12-31 | 2025-12-31 | 77 | 否 | — |
| `finance.population.all.urban_population`<br>城镇人口 | annual / annual | 1949-12-31 | 2025-12-31 | 62 | 否 | — |
| `finance.population.all.urbanization_rate`<br>城镇化率 | annual / annual | 1949-12-31 | 2025-12-31 | 62 | 否 | — |

## ppi

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.ppi.all.ppi_growth`<br>PPI 同比 | monthly / monthly | 2006-01-01 | 2026-10-01 | 250 | 是 | — |
| `finance.ppi.all.ppi_index_yoy`<br>PPI 同比指数 | monthly / monthly | 2006-01-01 | 2026-10-01 | 250 | 是 | — |

## realestate

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.realestate.all.new_house_rise_share`<br>新房环比上涨城市占比 | monthly / monthly | 2016-07-01 | 2026-10-01 | 124 | 否 | — |
| `finance.realestate.all.new_house_yoy`<br>70城新房同比中位数 | monthly / monthly | 2016-07-01 | 2026-10-01 | 124 | 否 | — |
| `finance.realestate.all.second_house_rise_share`<br>二手房环比上涨城市占比 | monthly / monthly | 2016-07-01 | 2026-10-01 | 124 | 否 | — |
| `finance.realestate.all.second_house_yoy`<br>70城二手房同比中位数 | monthly / monthly | 2016-07-01 | 2026-10-01 | 124 | 否 | — |
| `finance.realestate.all.value`<br>全国房地产景气指数 | monthly / monthly | 1998-01-01 | 2025-12-01 | 326 | 是 | — |

## realinterestrate

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.realinterestrate.all.cpi`<br>CPI 同比 | monthly / monthly | 2008-01-31 | 2026-10-31 | 226 | 否 | — |
| `finance.realinterestrate.all.nominal`<br>十年国债月均收益率 | monthly / monthly | 2008-01-31 | 2026-10-31 | 226 | 否 | — |
| `finance.realinterestrate.all.real`<br>实际利率代理 | monthly / monthly | 2008-01-31 | 2026-10-31 | 226 | 否 | — |

## reporates

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.reporates.dr001`<br>DR001加权利率 | daily / daily | 2026-09-02 | 2026-12-03 | 63 | 否 | — |
| `finance.kvcore.reporates.dr007`<br>DR007加权利率 | daily / daily | 2026-09-02 | 2026-12-03 | 63 | 否 | — |

## scissorsgap

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.scissorsgap.all.cpi`<br>CPI 同比 | monthly / monthly | 2008-01-01 | 2026-10-01 | 226 | 否 | — |
| `finance.scissorsgap.all.gap`<br>CPI-PPI 同比增速差 | monthly / monthly | 2008-01-01 | 2026-10-01 | 226 | 否 | — |
| `finance.scissorsgap.all.ppi`<br>PPI 同比 | monthly / monthly | 2008-01-01 | 2026-10-01 | 226 | 否 | — |

## shibor

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.shibor.all.1y`<br>SHIBOR 1年 | daily / monthly | 2006-10-01 | 2026-12-01 | 243 | 是 | 汇总 |
| `finance.shibor.all.3m`<br>SHIBOR 3个月 | daily / monthly | 2006-10-01 | 2026-12-01 | 243 | 是 | 汇总 |
| `finance.shibor.all.on`<br>SHIBOR 隔夜 | daily / monthly | 2006-10-01 | 2026-12-01 | 243 | 是 | 汇总 |

## socialfinance

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.socialfinance.all.rmb_loan_increment`<br>人民币贷款增量 | monthly / monthly | 2015-01-31 | 2026-10-31 | 142 | 否 | — |
| `finance.socialfinance.all.social_finance_increment`<br>社融增量 | monthly / monthly | 2015-01-31 | 2026-10-31 | 142 | 否 | — |

## sox

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.sox.all.close`<br>费城半导体指数 | daily / monthly | 2014-01-01 | 2026-12-01 | 156 | 是 | 汇总 |

## sugar

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.sugar.all.price`<br>食糖综合价格 | daily / monthly | 2005-10-01 | 2026-12-01 | 255 | 是 | 汇总 |
| `finance.sugar.all.spot_price`<br>食糖现货价格 | daily / monthly | 2005-10-01 | 2026-12-01 | 255 | 是 | 汇总 |

## taxstructure

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.taxstructure.all.consumption_tax_share`<br>国内消费税占比 | annual / annual | 1994-12-31 | 2025-12-31 | 32 | 否 | — |
| `finance.taxstructure.all.corporate_tax_share`<br>企业所得税占比 | annual / annual | 1985-12-31 | 2025-12-31 | 41 | 否 | — |
| `finance.taxstructure.all.personal_tax_share`<br>个人所得税占比 | annual / annual | 1999-12-31 | 2025-12-31 | 27 | 否 | — |
| `finance.taxstructure.all.tax_revenue`<br>税收收入 | annual / annual | 1950-12-31 | 2025-12-31 | 76 | 否 | — |
| `finance.taxstructure.all.vat_share`<br>国内增值税占比 | annual / annual | 1985-12-31 | 2025-12-31 | 41 | 否 | — |

## trade

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.trade.all.export_amount`<br>出口额 | monthly / monthly | 2008-01-31 | 2026-10-31 | 226 | 否 | — |
| `finance.trade.all.export_yoy`<br>出口同比 | monthly / monthly | 2008-01-31 | 2026-10-31 | 226 | 否 | — |
| `finance.trade.all.import_amount`<br>进口额 | monthly / monthly | 2008-01-31 | 2026-10-31 | 226 | 否 | — |
| `finance.trade.all.import_yoy`<br>进口同比 | monthly / monthly | 2008-01-31 | 2026-10-31 | 226 | 否 | — |
| `finance.trade.all.trade_balance`<br>贸易差额 | monthly / monthly | 2008-01-31 | 2026-10-31 | 226 | 否 | — |

## unemployment

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.unemployment.all.age_25_29_rate`<br>25-29岁失业率（不含在校生） | monthly / monthly | 2023-12-31 | 2026-10-31 | 35 | 否 | — |
| `finance.unemployment.all.age_30_59_rate`<br>30-59岁失业率（不含在校生） | monthly / monthly | 2023-12-31 | 2026-10-31 | 35 | 否 | — |
| `finance.unemployment.all.major_city_rate`<br>31个大城市调查失业率 | monthly / monthly | 2018-01-31 | 2026-10-31 | 106 | 否 | — |
| `finance.unemployment.all.urban_rate`<br>全国城镇调查失业率 | monthly / monthly | 2018-01-31 | 2026-10-31 | 106 | 否 | — |
| `finance.unemployment.all.youth_rate`<br>16-24岁失业率（不含在校生） | monthly / monthly | 2018-01-31 | 2026-10-31 | 101 | 否 | — |

## usrealrates

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `finance.kvcore.usrealrates.real_10y`<br>美债10 YR实际收益率 | daily / daily | 2003-01-02 | 2026-12-02 | 5983 | 是 | — |
| `finance.kvcore.usrealrates.real_30y`<br>美债30 YR实际收益率 | daily / daily | 2010-02-22 | 2026-12-02 | 4198 | 否 | — |
| `finance.kvcore.usrealrates.real_5y`<br>美债5 YR实际收益率 | daily / daily | 2003-01-02 | 2026-12-02 | 5983 | 是 | — |

