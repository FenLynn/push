# 宏观历史逐条审计

只读核查时间（UTC）：2026-12-03T17:01:19.802558+00:00。共 49 条序列、10 个分组。

有效 49；错误 0；空序列 0；默认请求截短 0；旧原始频率保留期损失 0。

这是逐条接口覆盖审计，不把月度汇总称为原始日价；不把缺期计为零，也不把来源提供的估计序列改称实测。

表内首尾日期是实际观测，不是查询参数或界面时间选项。`汇总` 表示早期原始频率已压缩；该问题与请求截短分别记录。

## city_price_index

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `estate.city_price_index.chengdu.new_home_mom`<br>新房价格环比指数 | monthly / monthly | 2011-01-01 | 2026-10-01 | 190 | 否 | — |
| `estate.city_price_index.chengdu.new_home_yoy`<br>新房价格同比指数 | monthly / monthly | 2011-01-01 | 2026-10-01 | 190 | 否 | — |
| `estate.city_price_index.chengdu.second_hand_mom`<br>二手房价格环比指数 | monthly / monthly | 2011-01-01 | 2026-10-01 | 190 | 否 | — |
| `estate.city_price_index.chengdu.second_hand_yoy`<br>二手房价格同比指数 | monthly / monthly | 2011-01-01 | 2026-10-01 | 190 | 否 | — |
| `estate.city_price_index.xian.new_home_mom`<br>新房价格环比指数 | monthly / monthly | 2011-01-01 | 2026-10-01 | 190 | 否 | — |
| `estate.city_price_index.xian.new_home_yoy`<br>新房价格同比指数 | monthly / monthly | 2011-01-01 | 2026-10-01 | 190 | 否 | — |
| `estate.city_price_index.xian.second_hand_mom`<br>二手房价格环比指数 | monthly / monthly | 2011-01-01 | 2026-10-01 | 190 | 否 | — |
| `estate.city_price_index.xian.second_hand_yoy`<br>二手房价格同比指数 | monthly / monthly | 2011-01-01 | 2026-10-01 | 190 | 否 | — |

## estate_chengdu_price

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `estate.kvcore.estate_chengdu_price.new_home_mom`<br>成都new_homemom指数 | monthly / monthly | 2023-01-31 | 2026-10-31 | 46 | 否 | — |
| `estate.kvcore.estate_chengdu_price.new_home_yoy`<br>成都new_homeyoy指数 | monthly / monthly | 2023-01-31 | 2026-10-31 | 46 | 否 | — |
| `estate.kvcore.estate_chengdu_price.second_hand_mom`<br>成都second_handmom指数 | monthly / monthly | 2023-01-31 | 2026-10-31 | 46 | 否 | — |
| `estate.kvcore.estate_chengdu_price.second_hand_yoy`<br>成都second_handyoy指数 | monthly / monthly | 2023-01-31 | 2026-10-31 | 46 | 否 | — |

## estate_chengdu_transactions

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `estate.kvcore.estate_chengdu_transactions.newhome_area`<br>新房住宅成交面积 | daily / daily | 2026-12-02 | 2026-12-03 | 2 | 否 | — |
| `estate.kvcore.estate_chengdu_transactions.newhome_count`<br>新房住宅成交套数 | daily / daily | 2026-12-02 | 2026-12-03 | 2 | 否 | — |
| `estate.kvcore.estate_chengdu_transactions.secondhand_area`<br>二手住宅成交面积 | daily / daily | 2026-12-02 | 2026-12-03 | 2 | 否 | — |
| `estate.kvcore.estate_chengdu_transactions.secondhand_count`<br>二手住宅成交套数 | daily / daily | 2026-12-02 | 2026-12-03 | 2 | 否 | — |

## estate_credit

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `estate.kvcore.estate_credit.developer_balance`<br>房地产开发贷款余额 | quarterly / quarterly | 2023-03-31 | 2026-09-30 | 15 | 否 | — |
| `estate.kvcore.estate_credit.developer_balance_yoy`<br>房地产开发贷款余额同比 | quarterly / quarterly | 2023-03-31 | 2026-09-30 | 15 | 否 | — |
| `estate.kvcore.estate_credit.housing_balance`<br>个人住房贷款余额 | quarterly / quarterly | 2023-03-31 | 2026-09-30 | 15 | 否 | — |
| `estate.kvcore.estate_credit.housing_balance_yoy`<br>个人住房贷款余额同比 | quarterly / quarterly | 2023-03-31 | 2026-09-30 | 15 | 否 | — |
| `estate.kvcore.estate_credit.new_mortgage_rate`<br>新发放房贷利率（季末月） | quarterly / quarterly | 2023-03-31 | 2026-09-30 | 15 | 否 | — |

## estate_funding

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `estate.kvcore.estate_funding.deposits_ytd`<br>定金及预收款（累计） | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |
| `estate.kvcore.estate_funding.deposits_ytd_yoy`<br>定金及预收款（累计）同比（可比口径） | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |
| `estate.kvcore.estate_funding.funds_ytd`<br>到位资金（累计） | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |
| `estate.kvcore.estate_funding.funds_ytd_yoy`<br>到位资金（累计）同比（可比口径） | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |
| `estate.kvcore.estate_funding.mortgage_receipts_ytd`<br>房企收到按揭款（累计） | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |
| `estate.kvcore.estate_funding.mortgage_receipts_ytd_yoy`<br>房企收到按揭款（累计）同比（可比口径） | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |

## estate_land

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `estate.kvcore.estate_land.land_revenue_yoy`<br>土地出让收入同比 | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |
| `estate.kvcore.estate_land.land_revenue_ytd`<br>土地出让收入（累计） | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |

## estate_sales

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `estate.kvcore.estate_sales.new_sales_ytd`<br>新房销售面积（累计） | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |
| `estate.kvcore.estate_sales.new_sales_ytd_yoy`<br>新房销售面积（累计）同比（可比口径） | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |
| `estate.kvcore.estate_sales.new_value_ytd`<br>新房销售额（累计） | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |
| `estate.kvcore.estate_sales.new_value_ytd_yoy`<br>新房销售额（累计）同比（可比口径） | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |
| `estate.kvcore.estate_sales.used_sales_ytd`<br>二手房网签面积（累计） | monthly / monthly | 2026-08-31 | 2026-10-31 | 3 | 否 | — |
| `estate.kvcore.estate_sales.used_sales_ytd_yoy`<br>二手房网签面积（累计）同比（可比口径） | monthly / monthly | 2026-08-31 | 2026-10-31 | 3 | 否 | — |

## estate_supply

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `estate.kvcore.estate_supply.completions_ytd`<br>竣工面积（累计） | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |
| `estate.kvcore.estate_supply.completions_ytd_yoy`<br>竣工面积（累计）同比（可比口径） | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |
| `estate.kvcore.estate_supply.inventory`<br>期末待售面积 | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |
| `estate.kvcore.estate_supply.inventory_yoy`<br>期末待售面积同比（可比口径） | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |
| `estate.kvcore.estate_supply.starts_ytd`<br>新开工面积（累计） | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |
| `estate.kvcore.estate_supply.starts_ytd_yoy`<br>新开工面积（累计）同比（可比口径） | monthly / monthly | 2023-02-28 | 2026-10-31 | 42 | 否 | — |

## estate_xian_price

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `estate.kvcore.estate_xian_price.new_home_mom`<br>西安new_homemom指数 | monthly / monthly | 2023-01-31 | 2026-10-31 | 46 | 否 | — |
| `estate.kvcore.estate_xian_price.new_home_yoy`<br>西安new_homeyoy指数 | monthly / monthly | 2023-01-31 | 2026-10-31 | 46 | 否 | — |
| `estate.kvcore.estate_xian_price.second_hand_mom`<br>西安second_handmom指数 | monthly / monthly | 2023-01-31 | 2026-10-31 | 46 | 否 | — |
| `estate.kvcore.estate_xian_price.second_hand_yoy`<br>西安second_handyoy指数 | monthly / monthly | 2023-01-31 | 2026-10-31 | 46 | 否 | — |

## realestate

| 序列 ID / 名称 | 声明频率 / 实际返回 | 已存首日 | 已存末日 | 观测数 | 请求截短 | 原始频率压缩 |
| --- | --- | --- | --- | ---: | --- | --- |
| `estate.kvcore.realestate.new_house_rise_share`<br>新房环比上涨城市占比 | monthly / monthly | 2023-01-31 | 2026-10-31 | 46 | 否 | — |
| `estate.kvcore.realestate.new_house_yoy`<br>新房同比中位数 | monthly / monthly | 2023-01-31 | 2026-10-31 | 46 | 否 | — |
| `estate.kvcore.realestate.second_house_rise_share`<br>二手房环比上涨城市占比 | monthly / monthly | 2023-01-31 | 2026-10-31 | 46 | 否 | — |
| `estate.kvcore.realestate.second_house_yoy`<br>二手房同比中位数 | monthly / monthly | 2023-01-31 | 2026-10-31 | 46 | 否 | — |

