# 生活榜单与影视指标

核实日期：2026-12-06。

新增五份已验证的豆瓣公开榜单，每份最多十项：一周口碑电影（movie_weekly_best）、华语口碑剧集（tv_chinese_best_weekly）、全球口碑剧集（tv_global_best_weekly）、热门国产剧（tv_domestic）、虚构类图书（book_fiction）。沿用列表选择器，不增加页面面板。

指标放在详情内，每条记录包含来源、日期/采集时间和单位：

- 电影当日及累计票房：复用产学研创新服务平台日榜及现有 AKShare 回退。明确区分万元和亿元；当日榜未匹配到影片时不伪造零票房。
- 剧集热度：复用猫眼专业版网播榜。JSON 接口暂不可用时读取同一官方页面公开表格。热度不是播放量，也不是收视率。
- 国产剧电视收视：猫眼电视收视页面的实时收视率快照。只关联完整剧名和频道，允许剥离页面附加的集数；多次播出不擅自取最大值。不能将该值称为 CSM 或 CVB 收视率。
- 韩剧收视：Nielsen Korea 官方网页所调用的公开 ratings.asp 接口，全国、家庭、收视率、日榜；无线台/综合编成/有线台分类分别注明。剔除重播，原文剧名和频道严格对应；不把第二季的收视率挂到第一季，不把所有频道合成统一比较榜。
- 豆瓣评分：以条目 ID 对应，不用 TVmaze 用户评分冒充豆瓣。榜单已存在的评分可直接复用；已核实的剧集 ID 每天最多重读一次详情，缺失或失败保留原始时间。

中文名称、简介、主演、导演等逐字段优先；无中文资料时保留原文，不自动翻译。只有唯一别名及年份能对应的条目才跨榜单复用信息，同名或版本不确定时保持原数据。

资源：新增榜单最多五次请求，CN 收视一次，KR 收视三次；20 小时内复用缓存。已匹配的剧集评分直接查已知 ID，不重复搜索。所有采集在 Push 完成，前端本地切换，无额外轮询或 AI 调用。

公开来源：

2026-12-06 列表评分补充：热映和热门电影清单直接显示当日/累计票房；电视剧、Netflix 列表区分豆瓣与 IMDb 评分。IMDb 使用官方非商业每日 ratings 数据，流式解压，仅保留本次已核实 ID 的评分与评价人数（最多 200 个），不下载 title.basics。压缩下载上限 16 MB、展开上限 100 MB、读取上限 40 秒，正常约 8.8 MB。20 小时内复用评分缓存，失败保留原时间、最多七天。

Netflix 条目年份来自官方页面结构化信息，缓存 30 天；结合类型、标题和年份匹配，排除同名重拍。豆瓣按季核对，IMDb 明确标为全剧/影片评分，不能将 IMDb 全剧分当作 Netflix 某一季的分数。单次最多补查 32 个条目，首次最多 64 个，共用 85 秒预算、三个请求线程；未处理的条目优先补齐。无法核实或未评分时列表为“—”，不使用热度、观看次数或 TVmaze 评分替代。

IMDb 数据仅用于个人非商业 Dashboard；说明与数据来源：https://data.imdb.com/non-commercial-datasets/ 。

- https://m.douban.com/subject_collection/movie_weekly_best
- https://m.douban.com/subject_collection/tv_chinese_best_weekly
- https://m.douban.com/subject_collection/tv_global_best_weekly
- https://m.douban.com/subject_collection/tv_domestic
- https://m.douban.com/subject_collection/book_fiction
- https://m.sme-gov.cn/dataset/movie.html
- https://piaofang.maoyan.com/web-heat
- https://piaofang.maoyan.com/tv-viewing
- https://www.nielsenkorea.co.kr/ratings/
