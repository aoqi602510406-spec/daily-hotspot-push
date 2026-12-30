# 每日国内外 & AI 热点微信推送系统

零额度、零服务器费用的个人每日资讯自动推送系统：每天北京时间 **08:30** 依托 GitHub Actions 免费节点并发抓取 25+ 国内外科技/AI/国际/国内信源及 GitHub Trending，经纯 Python 跨平台聚簇与规则打分精选 **21 条高密度资讯**，生成手机端精简微信卡片推送至个人微信，并同步生成完整榜单静态页。

## 核心特性

- **严格零额度**：不调用任何付费大模型 API，0 Token 消耗。
- **四合一精选卡片（21 条）**：
  - 🤖 **AI 前沿热点**（6 条）：OpenAI / Anthropic / DeepMind / Hugging Face / TechCrunch / The Verge / Hacker News / Reddit / 机器之心 / 量子位 / 36氪 AI / 少数派
  - ⭐ **每日 GitHub 推荐**（5 条）：GitHub Trending（总榜 + Python + TypeScript）+ 近 7 天高星开源黑马
  - 🌍 **国际大新闻**（5 条）：BBC 中文 / FT 中文 / 联合早报 / 华尔街见闻 / Guardian / NYT / NPR / Al Jazeera
  - 🇨🇳 **国内热点要闻**（5 条）：财联社电报 / 澎湃热榜 / 36氪 / IT之家 / 虎嗅 / 知乎热榜 / 百度热搜 / 微博热搜 / B站热门 / 今日头条热榜
- **跨平台事件聚簇**：同事件自动归并，保留中文优先代表标题并标注 `🔥 N源热议`。
- **零 Key 英文自动翻译**：英文标题与 GitHub 仓库简介免费顺手译成中文，限流自动回退原文不阻断。
- **三通道免费微信推送**：支持 PushPlus / WxPusher / 企业微信群机器人，按环境变量自动启用。

## 本地快速运行与预览

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 本地干跑（抓取真实数据、生成 HTML 预览，不发微信、不污染历史记录）
python src/main.py --dry-run
```

运行完成后，用浏览器直接打开以下文件即可预览：
- `dist/card.html`：微信精简卡片预览（640px 手机卡片样式）
- `dist/index.html`：完整榜单交互页（含板块筛选、关键词搜索与信源健康报告）

### 常用命令行参数

| 参数 | 说明 |
| :--- | :--- |
| `--dry-run` | 仅抓取并渲染 HTML，跳过微信推送且不写入 `data/history.json` |
| `--no-translate` | 关闭英文免费翻译（断网或追求极速测试时可用） |
| `--timeout 15` | 自定义单源超时时间（默认 12 秒） |
| `--write-history` | 在 `--dry-run` 下强制写入近 7 天去重历史 |

## 微信推送通道配置

复制 `.env.example` 为 `.env`（本地测试），或在 GitHub 仓库的 `Settings -> Secrets and variables -> Actions -> Secrets` 中配置任意一个通道：

1. **PushPlus（最省事，推荐）**
   - 微信扫码登录 [PushPlus 官网](https://www.pushplus.plus/) 获取个人 `token`。
   - 设置 Secret：`PUSHPLUS_TOKEN`
2. **WxPusher（免费 HTML 富文本卡片）**
   - 在 WxPusher 后台创建应用获得 `appToken`，微信扫码关注应用获得个人 `UID`。
   - 设置 Secrets：`WXPUSHER_APP_TOKEN`、`WXPUSHER_UID`
3. **企业微信群机器人**
   - 在企业微信群添加自定义机器人复制 Webhook URL。
   - 设置 Secret：`WECOM_WEBHOOK`

## GitHub Actions 自动每日推送 & 可选 GitHub Pages

1. 将本项目推送至你的 GitHub 仓库（私有仓库每月含 2,000 分钟免费额度，每天仅耗时约 30~60 秒）。
2. 在仓库 `Settings -> Secrets and variables -> Actions` 中添加上述微信推送 Secrets。
3. 如需在微信卡片底部附带「查看今日完整榜单 →」公网链接：
   - 在仓库 `Settings -> Pages` 中将 Source 设为 **GitHub Actions**；
   - 在 `Actions -> Variables` 中新增变量 `ENABLE_PAGES = true`；
   - 在 `Actions -> Secrets` 中添加 `FULL_REPORT_URL = https://<你的用户名>.github.io/<仓库名>/`。
4. 在 `Actions -> Daily Hotspot WeChat Push` 点击 **Run workflow** 即可立即手动触发一次测试！

## 自定义信源与打分规则

- 增删 RSS / 热榜 / GitHub 榜单：编辑 [config/sources.yaml](config/sources.yaml)
- 调整加权词、降权词、硬屏蔽词或各板块条数：编辑 [config/keywords.yaml](config/keywords.yaml)
