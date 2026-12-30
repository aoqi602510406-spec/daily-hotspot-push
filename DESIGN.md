# 每日国内外 & AI 热点微信推送系统 · 设计方案

> 本文档整理自前期需求对齐，可直接用于新对话开工实现。

## 1. 核心目标与硬约束

- **定位**：个人自用的每日资讯自动推送工具，每天打开微信看一张精选汇总卡片，3 分钟掌握全天最重要动态。
- **零额度 / 零费用（硬约束）**：
  - **不调用任何付费大模型 API**，全程 0 Token 消耗。
  - **不买服务器**：依托 **GitHub Actions** 免费额度每日自动运行（私有仓库每月 2,000 分钟免费，每天仅消耗约 30~60 秒）。
  - **免费微信推送**：支持 PushPlus / WxPusher / 企业微信等免费通道，直接推送到个人微信。
- **推送频率**：每天自动推送 1 次，默认北京时间 **08:30**（GitHub Actions `cron: '30 0 * * *'`），同时支持 `workflow_dispatch` 手动触发测试。
- **国内外全覆盖**：聚合 **25+ 个国内外平台**（利用 GitHub Actions 海外节点免代理直连海外媒体与 GitHub，同时兼容国内 RSS 与热榜接口）。

---

## 2. 内容板块规划（四合一精选汇总卡片）

单次抓取 25+ 平台（约 300~500 条候选），经去重、跨源聚簇与规则打分后，微信卡片精选 **21 条**高密度资讯，并同步生成完整版静态网页（前 60~80 条，可部署到 GitHub Pages）。

| 板块 | 卡片精选条数 | 核心聚合数据源（均可写入 `config/sources.yaml` 自由增删） |
| :--- | :---: | :--- |
| **🤖 AI 前沿热点** | 6 条 | **国外**：OpenAI Blog、Anthropic News、Google DeepMind Blog、Hugging Face Blog、TechCrunch AI、The Verge AI、Hacker News（AI 相关高赞）、Reddit (`r/LocalLLaMA`, `r/MachineLearning`)<br>**国内**：机器之心、量子位、36氪 AI、少数派 |
| **⭐ 每日 GitHub 推荐** | 5 条 | 1. **GitHub Trending 每日飙升榜**（总榜 + Python / TypeScript），提取语言、总 Star、**今日新增 Star**<br>2. **GitHub Search API 近 7 天高星黑马**（聚焦 AI / Agent / 效率工具，使用 Actions 内置免费 `GITHUB_TOKEN`） |
| **🌍 国际大新闻** | 5 条 | **中文国际源**：BBC 中文、联合早报、FT 中文、华尔街见闻（全球）<br>**英文权威源**：Reuters / AP / The Guardian World / NYT World |
| **🇨🇳 国内热点要闻** | 5 条 | **主流媒体/财经**：澎湃新闻、财联社、界面新闻、36氪快讯<br>**综合热榜**：知乎热榜、微博热搜、百度热搜、B站热门、今日头条热榜（接入稳定公开热榜聚合接口或 RSS） |

---

## 3. 零额度核心处理流水线（纯 Python 规则）

1. **并发抓取与容错隔离**
   - 统一异步/并发拉取各 RSS、热榜接口与 GitHub 页面，单源设置超时（如 10~15s）与重试；
   - **任意单个或几个源失败自动跳过并记录日志，不影响当天正常生成与推送**。
2. **时间窗过滤 & 跨天历史去重**
   - 优先保留近 24~36 小时内发布的新内容；
   - 维护轻量历史记录 `data/history.json`（保留近 7 天已推送 URL / 标题指纹），避免同一热点连续多天重复推送。
3. **跨平台事件聚簇（防刷屏关键）**
   - 基于中文分词/英文词干与标题相似度（Jaccard / SequenceMatcher）将多家平台报道的同一事件聚成 1 条；
   - 保留最清晰/中文优先的代表标题，并标注 **「🔥 N 源热议」**。
4. **多源共振 + 兴趣关键词打分**
   - 综合得分 = 多源报道次数权重 + 平台权威度 + 发布时效 + 关键词加权（如 `AI / 大模型 / Agent / 开源 / 芯片 / 重磅 / 发布`） - 降权/屏蔽词（营销软文、娱乐八卦等）；
   - 所有关键词规则外置到 `config/keywords.yaml`，随时可调。
5. **英文零额度顺手翻译（可选开关，默认开启）**
   - 对英文标题及 GitHub 仓库一句话简介调用零 Key 免费翻译接口补一行中文；
   - 翻译接口限流或超时自动回退英文原文，不阻断整体任务。
6. **卡片与完整页双输出**
   - **微信卡片 HTML**（`dist/card.html`）：专为手机微信阅读优化的简洁卡片排版，含 4 大板块、来源标签、摘要前 80 字、GitHub Star 增量与原文链接；
   - **完整榜单页**（`dist/index.html`）：展示当日更多候选条目与抓取统计，本地可直接浏览器打开预览，亦可一键开启 GitHub Pages，在微信卡片底部附「查看今日完整榜单 →」链接。

---

## 4. 微信推送通道（内置 3 种免费方案，按环境变量自动启用）

在 `.env`（本地测试）或 GitHub Repository Secrets（云端运行）里配置任意一个或多个通道即可自动推送：

- **PushPlus（推荐，个人微信扫码即得 Token）**：`PUSHPLUS_TOKEN`
- **WxPusher（免费 HTML 富文本卡片）**：`WXPUSHER_APP_TOKEN` + `WXPUSHER_UID`
- **企业微信（自建应用/群机器人）**：`WECOM_WEBHOOK`

---

## 5. 建议项目目录结构

```text
热点推送/
├── DESIGN.md                        # 本设计文档
├── README.md                        # 本地运行、Token 获取与 GitHub Actions 部署说明
├── requirements.txt                 # feedparser, requests, beautifulsoup4, pyyaml 等轻量依赖
├── .env.example                     # 本地测试环境变量模板
├── config/
│   ├── sources.yaml                 # 25+ 国内外 RSS / 热榜 / GitHub 信源配置
│   └── keywords.yaml                # 加权词、屏蔽词与各板块条数配置
├── src/
│   ├── main.py                      # 主流程入口（支持 --dry-run 本地预览不推送）
│   ├── fetchers/
│   │   ├── rss_fetcher.py           # 国内外 RSS 并发抓取
│   │   ├── hotlist_fetcher.py       # 国内综合热榜抓取
│   │   └── github_fetcher.py        # GitHub Trending + 近7天高星黑马抓取
│   ├── processor/
│   │   ├── dedup_cluster.py         # 历史去重 + 跨平台事件聚簇 + 规则打分
│   │   └── translator.py            # 零 Key 英文标题/简介免费翻译（带兜底）
│   ├── renderer/
│   │   └── html_renderer.py         # 微信精简卡片 HTML + 完整榜单页 HTML 渲染
│   └── notifier/
│       └── wechat_pusher.py         # PushPlus / WxPusher / 企业微信统一推送封装
├── data/
│   └── history.json                 # 近 7 天已推送记录（防重复）
├── dist/                            # 生成产物（card.html / index.html，本地可直接预览）
└── .github/
    └── workflows/
        └── daily_push.yml           # 每天北京时间 08:30 自动运行 + 可选发布 GitHub Pages
```

---

## 6. 参考开源项目

- `sansan0/TrendRadar`（多平台热榜 + RSS + 关键词权重 + 每日汇总推送思路）
- `KKKKhazix/AIHOT`（跨源事件聚簇与打分精选流水线思路）
- `imsyy/DailyHotApi` / `ourongxing/newsnow`（国内主流热榜数据源参考）
- `tonngw/daily-news-bot` / `wudengyao/news`（轻量 Python + GitHub Actions + 微信推送模板）

---

## 7. 新对话开工与验收顺序

1. 搭建项目骨架与 `config/sources.yaml`、`config/keywords.yaml`，实测验证 25+ 国内外信源与 GitHub Trending 的实际连通性（剔除或替换失效源）。
2. 完成抓取、跨源聚簇去重、规则打分、免费翻译与 HTML 卡片渲染。
3. 执行 `python src/main.py --dry-run` 本地跑通真实数据抓取，生成 `dist/card.html` 与 `dist/index.html` 供浏览器直接预览验收。
4. 配置好 `.github/workflows/daily_push.yml` 与微信 Token 测试实际推送效果。
