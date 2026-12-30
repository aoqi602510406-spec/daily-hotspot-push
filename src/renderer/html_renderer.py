"""HTML 渲染器：生成微信手机精简卡片 (card.html) 与完整榜单静态页 (index.html)。"""

from __future__ import annotations

import html
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from src.models import CATEGORY_META, CATEGORY_ORDER, NewsItem, SourceStatus

BJT = timezone(timedelta(hours=8))
WEEKDAYS_ZH = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def _truncate(text: str, max_len: int = 80) -> str:
    s = " ".join((text or "").split())
    if len(s) <= max_len:
        return s
    return s[: max_len - 1].rstrip("，。；、,.;: ") + "…"


def _format_num(n: int) -> str:
    if n >= 10000:
        return f"{n / 1000:.1f}k"
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return str(n)


def _format_time_tag(dt: Optional[datetime], now_bjt: datetime) -> str:
    if dt is None:
        return "实时热榜"
    dt_bjt = dt.astimezone(BJT)
    diff_sec = (now_bjt - dt_bjt).total_seconds()
    if diff_sec < 0:
        return dt_bjt.strftime("%m-%d %H:%M")
    if diff_sec < 3600:
        mins = max(1, int(diff_sec // 60))
        return f"{mins}分钟前"
    if diff_sec < 86400:
        hours = int(diff_sec // 3600)
        return f"{hours}小时前"
    return dt_bjt.strftime("%m-%d %H:%M")


def _render_card_item_html(idx: int, item: NewsItem, accent: str, now_bjt: datetime) -> str:
    title_main = _esc(item.display_title)
    has_en_sub = bool(item.title_zh and item.title_zh.strip() != item.title.strip() and item.category != "github")
    url = _esc(item.url)
    summary = _esc(_truncate(item.display_summary, 80))
    time_tag = _esc(_format_time_tag(item.published_at, now_bjt))

    # 多源热议标签
    hot_badge = ""
    if item.cluster_size >= 2:
        hot_badge = (
            f'<span style="display:inline-block;margin-left:6px;padding:1px 6px;'
            f'font-size:11px;font-weight:600;color:#C2410C;background:#FFF7ED;'
            f'border:1px solid #FDBA74;border-radius:999px;vertical-align:middle;">'
            f'🔥 {item.cluster_size}源热议</span>'
        )

    # 英文原题副标（若已翻译）
    en_sub_html = ""
    if has_en_sub:
        en_sub_html = (
            f'<div style="margin-top:3px;font-size:12px;line-height:1.4;color:#64748B;">'
            f'{_esc(_truncate(item.title, 110))}</div>'
        )

    # GitHub 专属指标胶囊
    gh_meta_html = ""
    if item.category == "github":
        lang = str(item.extra.get("language") or "").strip()
        stars = int(item.extra.get("stars") or 0)
        stars_today = int(item.extra.get("stars_today") or 0)
        is_est = bool(item.extra.get("stars_today_estimated"))
        pills = []
        if lang:
            pills.append(
                f'<span style="display:inline-block;padding:1px 7px;margin-right:5px;'
                f'font-size:11px;color:#4C1D95;background:#EDE9FE;border-radius:4px;'
                f'font-weight:600;">{_esc(lang)}</span>'
            )
        if stars > 0:
            pills.append(
                f'<span style="display:inline-block;padding:1px 7px;margin-right:5px;'
                f'font-size:11px;color:#334155;background:#F1F5F9;border-radius:4px;">'
                f'★ {_format_num(stars)}</span>'
            )
        if stars_today > 0:
            label = "日均" if is_est else "今日"
            pills.append(
                f'<span style="display:inline-block;padding:1px 7px;margin-right:5px;'
                f'font-size:11px;color:#047857;background:#ECFDF5;border:1px solid #A7F3D0;'
                f'border-radius:4px;font-weight:600;">📈 {label} +{stars_today}</span>'
            )
        if pills:
            gh_meta_html = f'<div style="margin-top:5px;">{"".join(pills)}</div>'

    # 摘要块
    summary_html = ""
    if summary and summary != title_main:
        summary_html = (
            f'<div style="margin-top:5px;font-size:13px;line-height:1.55;color:#475569;">'
            f'{summary}</div>'
        )

    # 来源与多源提示
    extra_sources = ""
    if len(item.related_sources) > 1:
        others = " / ".join(item.related_sources[1:3])
        extra_sources = f" · 含 {_esc(others)}"

    return f"""
    <div style="padding:12px 0;border-bottom:1px solid #EEF2F6;">
      <div style="font-size:15px;line-height:1.45;font-weight:600;color:#0F172A;">
        <span style="display:inline-block;min-width:20px;height:20px;line-height:20px;text-align:center;margin-right:6px;font-size:11px;font-weight:700;color:#FFFFFF;background:{accent};border-radius:5px;vertical-align:text-top;">{idx}</span>
        <a href="{url}" target="_blank" rel="noopener noreferrer" style="color:#0F172A;text-decoration:none;">{title_main}</a>{hot_badge}
      </div>
      {en_sub_html}
      {gh_meta_html}
      {summary_html}
      <div style="margin-top:6px;font-size:11.5px;color:#94A3B8;line-height:1.4;">
        <span style="display:inline-block;padding:1px 6px;color:#475569;background:#F1F5F9;border-radius:4px;margin-right:6px;">{_esc(item.source)}</span>{extra_sources}
        <span style="margin-left:4px;">· {time_tag}</span>
        <a href="{url}" target="_blank" rel="noopener noreferrer" style="float:right;color:{accent};text-decoration:none;font-weight:500;">查看原文 →</a>
      </div>
    </div>
    """


def render_card_html(
    card_by_category: Dict[str, List[NewsItem]],
    source_statuses: List[SourceStatus],
    stats: Dict[str, Any],
    full_report_url: str = "",
    generated_at: Optional[datetime] = None,
    for_wechat_push: bool = False,
) -> str:
    """生成微信端阅读友好的全内联样式精简 HTML 卡片。"""
    now_bjt = (generated_at or datetime.now(timezone.utc)).astimezone(BJT)
    date_str = now_bjt.strftime("%Y年%m月%d日")
    weekday_str = WEEKDAYS_ZH[now_bjt.weekday()]
    time_str = now_bjt.strftime("%H:%M")

    ok_sources = sum(1 for s in source_statuses if s.ok)
    total_sources = len(source_statuses)
    total_selected = sum(len(card_by_category.get(c, [])) for c in CATEGORY_ORDER)
    raw_count = int(stats.get("raw_count", 0))

    sections_html: List[str] = []
    for cat in CATEGORY_ORDER:
        meta = CATEGORY_META[cat]
        items = card_by_category.get(cat) or []
        if not items:
            continue
        accent = meta["accent"]
        bg_soft = meta["bg_soft"]
        items_html = "".join(
            _render_card_item_html(i, it, accent, now_bjt)
            for i, it in enumerate(items, 1)
        )
        sections_html.append(
            f"""
            <div style="margin-top:16px;background:#FFFFFF;border-radius:14px;border:1px solid #E2E8F0;overflow:hidden;box-shadow:0 1px 3px rgba(15,23,42,0.04);">
              <div style="padding:12px 16px;background:{bg_soft};border-bottom:1px solid #E2E8F0;">
                <span style="font-size:15px;font-weight:700;color:#0F172A;">{meta['emoji']} {_esc(meta['title'])}</span>
                <span style="float:right;font-size:12px;font-weight:600;color:{accent};background:#FFFFFF;padding:2px 9px;border-radius:999px;border:1px solid #E2E8F0;">精选 {len(items)} 条</span>
              </div>
              <div style="padding:2px 16px 6px 16px;">
                {items_html}
              </div>
            </div>
            """
        )

    clean_report_url = full_report_url.strip()
    if clean_report_url.startswith(("http://", "https://")):
        footer_cta = (
            f'<a href="{_esc(clean_report_url)}" target="_blank" rel="noopener noreferrer" '
            f'style="display:inline-block;padding:10px 22px;background:#0F172A;color:#FFFFFF;'
            f'font-size:13.5px;font-weight:600;text-decoration:none;border-radius:999px;">'
            f'查看今日完整榜单（{int(stats.get("full_count", 0))} 条）→</a>'
        )
    elif not for_wechat_push:
        footer_cta = (
            f'<a href="./index.html" target="_blank" rel="noopener noreferrer" '
            f'style="display:inline-block;padding:10px 22px;background:#0F172A;color:#FFFFFF;'
            f'font-size:13.5px;font-weight:600;text-decoration:none;border-radius:999px;">'
            f'查看今日完整榜单（{int(stats.get("full_count", 0))} 条）→</a>'
        )
    else:
        footer_cta = (
            '<div style="display:inline-block;padding:7px 14px;background:#F8FAFC;color:#64748B;'
            'font-size:12px;border-radius:999px;border:1px solid #E2E8F0;">'
            '提示：开启 GitHub Pages 并配置 FULL_REPORT_URL 后即可在此直达完整榜单</div>'
        )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>每日热点简报 · {date_str}</title>
</head>
<body style="margin:0;padding:16px 12px 28px 12px;background:#F1F5F9;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Hiragino Sans GB','Microsoft YaHei',sans-serif;color:#0F172A;">
  <div style="max-width:640px;margin:0 auto;">
    <!-- 顶部头图卡片 -->
    <div style="background:linear-gradient(135deg,#0F172A 0%,#1E3A8A 100%);color:#FFFFFF;border-radius:16px;padding:20px 20px 18px 20px;box-shadow:0 6px 20px rgba(15,23,42,0.14);">
      <div style="font-size:12px;letter-spacing:0.6px;color:#93C5FD;font-weight:600;">DAILY BRIEFING · 零额度纯规则聚合</div>
      <div style="margin-top:6px;font-size:21px;font-weight:800;line-height:1.3;">每日国内外 &amp; AI 热点速览</div>
      <div style="margin-top:6px;font-size:13px;color:#CBD5E1;">{date_str} · {weekday_str} · 北京时间 {time_str}</div>
      <div style="margin-top:12px;font-size:12px;color:#E2E8F0;">
        <span style="display:inline-block;margin-right:8px;margin-bottom:4px;padding:3px 9px;background:rgba(255,255,255,0.14);border-radius:999px;">📌 精选 {total_selected} 条</span>
        <span style="display:inline-block;margin-right:8px;margin-bottom:4px;padding:3px 9px;background:rgba(255,255,255,0.14);border-radius:999px;">📡 连通 {ok_sources}/{total_sources} 源</span>
        <span style="display:inline-block;margin-bottom:4px;padding:3px 9px;background:rgba(255,255,255,0.14);border-radius:999px;">🗂️ 原始抓取 {raw_count} 条</span>
      </div>
    </div>

    <!-- 四大板块 -->
    {"".join(sections_html)}

    <!-- 底部操作与说明 -->
    <div style="margin-top:18px;padding:18px 16px;text-align:center;background:#FFFFFF;border-radius:14px;border:1px solid #E2E8F0;">
      {footer_cta}
      <div style="margin-top:12px;font-size:11.5px;line-height:1.6;color:#94A3B8;">
        由 GitHub Actions + 纯 Python 跨源聚簇打分自动生成 · 0 Token 消耗<br/>
        今日已剔除重复/屏蔽条目 {int(stats.get("blocked_count", 0)) + int(stats.get("url_dedup_count", 0)) + int(stats.get("history_dedup_count", 0))} 条，去重聚簇为 {int(stats.get("clustered_count", 0))} 个独立事件
      </div>
    </div>
  </div>
</body>
</html>
"""


def render_index_html(
    full_items: List[NewsItem],
    card_items: List[NewsItem],
    source_statuses: List[SourceStatus],
    stats: Dict[str, Any],
    generated_at: Optional[datetime] = None,
) -> str:
    """生成高颜值、可交互筛选与搜索的完整榜单静态网页 (dist/index.html)。"""
    now_bjt = (generated_at or datetime.now(timezone.utc)).astimezone(BJT)
    date_str = now_bjt.strftime("%Y年%m月%d日")
    weekday_str = WEEKDAYS_ZH[now_bjt.weekday()]
    time_str = now_bjt.strftime("%H:%M")

    card_id_set = {it.id for it in card_items}
    ok_sources = sum(1 for s in source_statuses if s.ok)
    total_sources = len(source_statuses)

    # 构建前端内嵌 JSON 数据（零外部依赖，离线秒开）
    items_payload = []
    for it in full_items:
        items_payload.append(
            {
                "id": it.id,
                "category": it.category,
                "title": it.display_title,
                "title_orig": it.title if (it.title_zh and it.title_zh != it.title and it.category != "github") else "",
                "summary": _truncate(it.display_summary, 140),
                "url": it.url,
                "source": it.source,
                "related_sources": it.related_sources,
                "cluster_size": it.cluster_size,
                "score": round(it.score, 1),
                "time_tag": _format_time_tag(it.published_at, now_bjt),
                "in_card": it.id in card_id_set,
                "language": it.extra.get("language", ""),
                "stars": int(it.extra.get("stars") or 0),
                "stars_today": int(it.extra.get("stars_today") or 0),
                "stars_today_estimated": bool(it.extra.get("stars_today_estimated")),
            }
        )

    cat_counts = {c: sum(1 for x in full_items if x.category == c) for c in CATEGORY_ORDER}

    # 信源健康表格行
    sorted_statuses = sorted(source_statuses, key=lambda s: (not s.ok, CATEGORY_ORDER.index(s.category) if s.category in CATEGORY_ORDER else 99, s.name))
    source_rows = []
    for st in sorted_statuses:
        badge = (
            '<span class="st-pill ok">正常</span>'
            if st.ok
            else '<span class="st-pill fail">跳过</span>'
        )
        cat_label = CATEGORY_META.get(st.category, {}).get("title", st.category)
        err_note = _esc(st.error) if not st.ok else "—"
        source_rows.append(
            f"<tr>"
            f"<td>{_esc(st.name)}</td>"
            f"<td>{_esc(cat_label)}</td>"
            f"<td>{_esc(st.kind.upper())}</td>"
            f"<td>{badge}</td>"
            f"<td>{st.count}</td>"
            f"<td>{st.elapsed_ms} ms</td>"
            f"<td class='err-cell'>{err_note}</td>"
            f"</tr>"
        )

    safe_json = json.dumps(items_payload, ensure_ascii=False).replace("</", "<\\/")
    safe_meta = json.dumps(CATEGORY_META, ensure_ascii=False).replace("</", "<\\/")

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>每日国内外 &amp; AI 热点完整榜单 · {date_str}</title>
  <style>
    :root {{
      --bg: #F4F6F9;
      --surface: #FFFFFF;
      --ink: #0F172A;
      --muted: #64748B;
      --border: #E2E8F0;
      --accent: #2563EB;
      --radius: 14px;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--ink);
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
      line-height: 1.55;
    }}
    .wrap {{ max-width: 1120px; margin: 0 auto; padding: 20px 16px 48px; }}
    .hero {{
      background: linear-gradient(135deg, #0F172A 0%, #1E293B 55%, #1D4ED8 100%);
      color: #fff;
      border-radius: 18px;
      padding: 26px 28px;
      box-shadow: 0 12px 28px rgba(15, 23, 42, 0.14);
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 16px;
    }}
    .hero-eyebrow {{ font-size: 12px; letter-spacing: 0.8px; color: #93C5FD; font-weight: 600; }}
    .hero h1 {{ margin: 6px 0 4px; font-size: 26px; font-weight: 800; }}
    .hero-sub {{ color: #CBD5E1; font-size: 14px; }}
    .hero-actions {{ display: flex; gap: 10px; flex-wrap: wrap; }}
    .btn-light {{
      display: inline-flex; align-items: center; gap: 6px;
      padding: 9px 16px; border-radius: 999px;
      background: rgba(255,255,255,0.14); color: #fff;
      border: 1px solid rgba(255,255,255,0.24);
      text-decoration: none; font-size: 13px; font-weight: 600;
    }}
    .btn-light:hover {{ background: rgba(255,255,255,0.22); }}
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 12px;
      margin-top: 16px;
    }}
    .kpi {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 14px 16px;
    }}
    .kpi-label {{ font-size: 12px; color: var(--muted); }}
    .kpi-val {{ font-size: 22px; font-weight: 800; margin-top: 4px; color: var(--ink); }}
    .toolbar {{
      margin-top: 18px;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 14px 16px;
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      align-items: center;
      justify-content: space-between;
      position: sticky;
      top: 10px;
      z-index: 20;
      box-shadow: 0 4px 14px rgba(15, 23, 42, 0.05);
    }}
    .tabs {{ display: flex; flex-wrap: wrap; gap: 8px; }}
    .tab {{
      border: 1px solid var(--border);
      background: #F8FAFC;
      color: #334155;
      padding: 7px 13px;
      border-radius: 999px;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      transition: all .15s;
    }}
    .tab.active {{
      background: #0F172A;
      color: #fff;
      border-color: #0F172A;
    }}
    .controls {{ display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }}
    .search-box {{
      padding: 8px 12px;
      border: 1px solid var(--border);
      border-radius: 999px;
      font-size: 13px;
      width: 220px;
      outline: none;
    }}
    .search-box:focus {{ border-color: var(--accent); }}
    .toggle-card {{
      display: inline-flex; align-items: center; gap: 6px;
      font-size: 13px; color: #334155; cursor: pointer; user-select: none;
    }}
    .grid {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 14px;
      margin-top: 18px;
    }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 16px 18px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      transition: transform .12s, box-shadow .12s;
    }}
    .card:hover {{
      transform: translateY(-2px);
      box-shadow: 0 8px 20px rgba(15, 23, 42, 0.06);
    }}
    .card-top {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 8px; }}
    .cat-tag {{
      font-size: 11.5px; font-weight: 700; padding: 2px 9px; border-radius: 999px;
    }}
    .badges {{ display: flex; gap: 5px; flex-wrap: wrap; align-items: center; }}
    .pill-card {{ font-size: 11px; font-weight: 600; color: #1D4ED8; background: #DBEAFE; padding: 2px 7px; border-radius: 999px; }}
    .pill-hot {{ font-size: 11px; font-weight: 600; color: #C2410C; background: #FFF7ED; border: 1px solid #FDBA74; padding: 1px 7px; border-radius: 999px; }}
    .card-title {{
      font-size: 15.5px; font-weight: 700; color: var(--ink);
      text-decoration: none; line-height: 1.45; display: block;
    }}
    .card-title:hover {{ color: var(--accent); }}
    .card-orig {{ font-size: 12px; color: var(--muted); margin-top: 3px; }}
    .card-summary {{ font-size: 13px; color: #475569; margin-top: 8px; }}
    .gh-bar {{ display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px; }}
    .gh-pill {{ font-size: 11.5px; padding: 2px 8px; border-radius: 6px; font-weight: 600; }}
    .gh-lang {{ color: #4C1D95; background: #EDE9FE; }}
    .gh-star {{ color: #334155; background: #F1F5F9; }}
    .gh-today {{ color: #047857; background: #ECFDF5; border: 1px solid #A7F3D0; }}
    .card-foot {{
      margin-top: 12px; padding-top: 10px; border-top: 1px solid #F1F5F9;
      display: flex; justify-content: space-between; align-items: center;
      font-size: 12px; color: var(--muted);
    }}
    .src-tag {{ background: #F1F5F9; color: #334155; padding: 2px 8px; border-radius: 5px; font-weight: 500; }}
    .empty {{ grid-column: 1 / -1; text-align: center; padding: 48px; color: var(--muted); background: var(--surface); border-radius: var(--radius); border: 1px dashed var(--border); }}
    details.health {{
      margin-top: 26px;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 14px 18px;
    }}
    details.health summary {{ cursor: pointer; font-weight: 700; font-size: 14px; color: var(--ink); }}
    .health-table-wrap {{ overflow-x: auto; margin-top: 12px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
    th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid #F1F5F9; }}
    th {{ color: var(--muted); font-weight: 600; background: #F8FAFC; }}
    .st-pill {{ display: inline-block; padding: 1px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; }}
    .st-pill.ok {{ color: #047857; background: #ECFDF5; }}
    .st-pill.fail {{ color: #B91C1C; background: #FEF2F2; }}
    .err-cell {{ color: #94A3B8; max-width: 300px; word-break: break-all; }}
    @media (max-width: 820px) {{
      .kpi-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
      .grid {{ grid-template-columns: 1fr; }}
      .search-box {{ width: 100%; }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="hero">
      <div>
        <div class="hero-eyebrow">DAILY HOTSPOT DASHBOARD · 零额度纯规则驱动</div>
        <h1>每日国内外 &amp; AI 热点完整榜单</h1>
        <div class="hero-sub">{date_str} · {weekday_str} · 北京时间 {time_str} 生成</div>
      </div>
      <div class="hero-actions">
        <a class="btn-light" href="./card.html" target="_blank">📱 预览微信精简卡片</a>
      </div>
    </header>

    <section class="kpi-grid">
      <div class="kpi"><div class="kpi-label">信源连通率</div><div class="kpi-val">{ok_sources} / {total_sources}</div></div>
      <div class="kpi"><div class="kpi-label">原始抓取条目</div><div class="kpi-val">{int(stats.get("raw_count", 0))}</div></div>
      <div class="kpi"><div class="kpi-label">跨源聚簇事件</div><div class="kpi-val">{int(stats.get("clustered_count", 0))}</div></div>
      <div class="kpi"><div class="kpi-label">完整榜单 / 微信精选</div><div class="kpi-val">{len(full_items)} / {len(card_items)}</div></div>
    </section>

    <section class="toolbar">
      <div class="tabs" id="tabs">
        <button class="tab active" data-cat="all">全部 ({len(full_items)})</button>
        <button class="tab" data-cat="ai">🤖 AI 前沿 ({cat_counts['ai']})</button>
        <button class="tab" data-cat="github">⭐ GitHub ({cat_counts['github']})</button>
        <button class="tab" data-cat="world">🌍 国际 ({cat_counts['world']})</button>
        <button class="tab" data-cat="china">🇨🇳 国内 ({cat_counts['china']})</button>
      </div>
      <div class="controls">
        <label class="toggle-card"><input type="checkbox" id="onlyCard" /> 只看微信精选 {len(card_items)} 条</label>
        <input class="search-box" id="searchInput" type="search" placeholder="搜索标题、关键词或来源…" />
      </div>
    </section>

    <main class="grid" id="grid"></main>

    <details class="health">
      <summary>📡 信源抓取健康报告（成功 {ok_sources} / 跳过 {total_sources - ok_sources}，点击展开详情）</summary>
      <div class="health-table-wrap">
        <table>
          <thead>
            <tr><th>信源名称</th><th>板块</th><th>类型</th><th>状态</th><th>条数</th><th>耗时</th><th>备注</th></tr>
          </thead>
          <tbody>
            {"".join(source_rows)}
          </tbody>
        </table>
      </div>
    </details>
  </div>

  <script>
    const ITEMS = {safe_json};
    const META = {safe_meta};
    let activeCat = "all";
    let onlyCard = false;
    let keyword = "";

    function esc(s) {{
      return String(s || "").replace(/[&<>"']/g, c => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}}[c]));
    }}
    function fmtNum(n) {{
      return n >= 1000 ? (n / 1000).toFixed(1) + "k" : String(n);
    }}

    function render() {{
      const grid = document.getElementById("grid");
      const kw = keyword.trim().toLowerCase();
      const filtered = ITEMS.filter(it => {{
        if (activeCat !== "all" && it.category !== activeCat) return false;
        if (onlyCard && !it.in_card) return false;
        if (kw) {{
          const hay = (it.title + " " + it.title_orig + " " + it.summary + " " + it.source + " " + (it.language || "")).toLowerCase();
          if (!hay.includes(kw)) return false;
        }}
        return true;
      }});

      if (!filtered.length) {{
        grid.innerHTML = '<div class="empty">没有匹配当前筛选条件的资讯条目</div>';
        return;
      }}

      grid.innerHTML = filtered.map(it => {{
        const m = META[it.category] || {{ title: it.category, emoji: "📰", accent: "#2563EB", bg_soft: "#EFF6FF" }};
        const ghBar = it.category === "github" ? `<div class="gh-bar">
          ${{it.language ? `<span class="gh-pill gh-lang">${{esc(it.language)}}</span>` : ""}}
          ${{it.stars ? `<span class="gh-pill gh-star">★ ${{fmtNum(it.stars)}}</span>` : ""}}
          ${{it.stars_today ? `<span class="gh-pill gh-today">📈 ${{it.stars_today_estimated ? "日均" : "今日"}} +${{it.stars_today}}</span>` : ""}}
        </div>` : "";
        const hotBadge = it.cluster_size >= 2 ? `<span class="pill-hot">🔥 ${{it.cluster_size}}源热议</span>` : "";
        const cardBadge = it.in_card ? `<span class="pill-card">微信精选</span>` : "";
        const origHtml = it.title_orig ? `<div class="card-orig">${{esc(it.title_orig)}}</div>` : "";
        const summaryHtml = it.summary && it.summary !== it.title ? `<div class="card-summary">${{esc(it.summary)}}</div>` : "";
        const otherSrc = it.related_sources && it.related_sources.length > 1
          ? ` · +${{it.related_sources.length - 1}}源`
          : "";

        return `<article class="card">
          <div>
            <div class="card-top">
              <span class="cat-tag" style="color:${{m.accent}};background:${{m.bg_soft}};">${{m.emoji}} ${{esc(m.title)}}</span>
              <div class="badges">${{hotBadge}}${{cardBadge}}</div>
            </div>
            <a class="card-title" href="${{esc(it.url)}}" target="_blank" rel="noopener noreferrer">${{esc(it.title)}}</a>
            ${{origHtml}}
            ${{ghBar}}
            ${{summaryHtml}}
          </div>
          <div class="card-foot">
            <span><span class="src-tag">${{esc(it.source)}}</span>${{otherSrc}} · ${{esc(it.time_tag)}}</span>
            <span>分值 ${{it.score}}</span>
          </div>
        </article>`;
      }}).join("");
    }}

    document.getElementById("tabs").addEventListener("click", e => {{
      const btn = e.target.closest(".tab");
      if (!btn) return;
      document.querySelectorAll(".tab").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      activeCat = btn.dataset.cat;
      render();
    }});
    document.getElementById("onlyCard").addEventListener("change", e => {{
      onlyCard = e.target.checked;
      render();
    }});
    document.getElementById("searchInput").addEventListener("input", e => {{
      keyword = e.target.value;
      render();
    }});
    render();
  </script>
</body>
</html>
"""
