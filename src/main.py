"""每日国内外 & AI 热点微信推送系统 · 主流程入口。"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

import yaml
from dotenv import load_dotenv

# 确保从项目根目录或任意目录调用 `python src/main.py` 都能正常 import `src.*`
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.fetchers import fetch_all_github, fetch_all_hotlists, fetch_all_rss
from src.models import CATEGORY_META, CATEGORY_ORDER, NewsItem, SourceStatus
from src.notifier import push_all_channels
from src.processor import get_last_pushed_bjt_date, process_items, save_history, translate_items
from src.renderer import render_card_html, render_index_html

BJT = timezone(timedelta(hours=8))


def _ensure_utf8_stdout() -> None:
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")


def _load_yaml(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _print_source_report(statuses: List[SourceStatus]) -> None:
    ok_list = [s for s in statuses if s.ok]
    fail_list = [s for s in statuses if not s.ok]
    print(f"\n[信源连通体检] 成功 {len(ok_list)}/{len(statuses)}，跳过 {len(fail_list)}")
    print("-" * 78)
    for st in sorted(statuses, key=lambda x: (not x.ok, x.category, x.name)):
        flag = "OK  " if st.ok else "FAIL"
        tail = f"{st.count:>2d} 条 ({st.elapsed_ms:>4d}ms)" if st.ok else f"跳过: {st.error[:45]}"
        print(f"  [{flag}] [{st.category:<6}] [{st.kind:<7}] {st.name:<22} | {tail}")
    print("-" * 78)


def _print_card_preview(card_by_category: Dict[str, List[NewsItem]]) -> None:
    print("\n[微信卡片精选预览]")
    for cat in CATEGORY_ORDER:
        items = card_by_category.get(cat) or []
        meta = CATEGORY_META[cat]
        print(f"\n  {meta['emoji']} {meta['title']} ({len(items)} 条)")
        for idx, it in enumerate(items, 1):
            hot = f" [🔥{it.cluster_size}源]" if it.cluster_size >= 2 else ""
            gh = ""
            if it.category == "github":
                gh = f" ({it.extra.get('language') or 'Other'}, ★{it.extra.get('stars', 0)}, +{it.extra.get('stars_today', 0)})"
            print(f"    {idx}. {it.display_title}{gh}{hot}  —— {it.source} (score={it.score})")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="每日国内外 & AI 热点微信推送系统（零额度纯规则）")
    parser.add_argument("--dry-run", action="store_true", help="本地测试模式：抓取并生成 HTML，不推送微信、不写 history.json")
    parser.add_argument("--no-translate", action="store_true", help="关闭英文标题/简介自动免费翻译")
    parser.add_argument("--write-history", action="store_true", help="即使在 --dry-run 下也更新 data/history.json")
    parser.add_argument("--skip-if-pushed-today", action="store_true", help="若今日(北京时间)已成功推送则直接跳过（供定时兜底防重使用）")
    parser.add_argument("--timeout", type=int, default=12, help="单源请求超时时间（秒，默认 12）")
    parser.add_argument("--output-dir", type=str, default="dist", help="HTML 产物输出目录（默认 dist）")
    return parser.parse_args()


def main() -> int:
    _ensure_utf8_stdout()
    load_dotenv(ROOT_DIR / ".env")
    args = parse_args()

    t_start = time.perf_counter()
    history_path = ROOT_DIR / "data" / "history.json"
    today_bjt = datetime.now(BJT).strftime("%Y-%m-%d")
    if args.skip_if_pushed_today and not args.dry_run:
        last_pushed_date = get_last_pushed_bjt_date(history_path)
        if last_pushed_date == today_bjt:
            print(f"[幂等跳过] 今日 ({today_bjt} BJT) 已完成推送，跳过重复抓取与发送。")
            return 0

    sources_cfg = _load_yaml(ROOT_DIR / "config" / "sources.yaml")
    keywords_cfg = _load_yaml(ROOT_DIR / "config" / "keywords.yaml")
    default_weight = float(keywords_cfg.get("default_source_weight", 7.5))

    print("=" * 78)
    print(f"每日国内外 & AI 热点系统启动 | 模式: {'DRY-RUN 本地预览' if args.dry_run else '正式推送'}")
    print("=" * 78)

    # 1. 三大类信源全并行抓取（显著缩短整体耗时）
    all_items: List[NewsItem] = []
    all_statuses: List[SourceStatus] = []

    with ThreadPoolExecutor(max_workers=3) as pool:
        f_rss = pool.submit(
            fetch_all_rss,
            sources_cfg.get("rss") or [],
            args.timeout,
            default_weight,
        )
        f_hot = pool.submit(
            fetch_all_hotlists,
            sources_cfg.get("hotlists") or [],
            args.timeout,
            default_weight,
        )
        f_gh = pool.submit(
            fetch_all_github,
            sources_cfg.get("github") or {},
            args.timeout,
            max(8.5, default_weight),
        )
        for fut in (f_rss, f_hot, f_gh):
            items_part, st_part = fut.result()
            all_items.extend(items_part)
            all_statuses.extend(st_part)

    _print_source_report(all_statuses)

    if not all_items:
        print("[ERROR] 所有信源均未抓取到任何有效条目，请检查网络或代理设置。")
        return 1

    # 2. 去重 + 跨平台聚簇 + 规则打分（历史文件留待推送确认后再写入）
    result = process_items(
        raw_items=all_items,
        keywords_cfg=keywords_cfg,
        history_path=history_path,
        write_history=False,
    )

    card_items: List[NewsItem] = result["card_items"]
    card_by_cat: Dict[str, List[NewsItem]] = result["card_by_category"]
    full_items: List[NewsItem] = result["full_items"]
    stats: Dict[str, Any] = result["stats"]
    existing_history = result["existing_history"]
    history_days = int(result["history_days"])

    # 3. 零 Key 英文免费顺手翻译（仅翻译进入完整榜单的条目，优先保障微信卡片条目）
    env_translate = os.getenv("ENABLE_TRANSLATE", "true").strip().lower() not in ("0", "false", "no")
    enable_translate = env_translate and (not args.no_translate)
    card_id_set = {it.id for it in card_items}
    trans_stats = translate_items(
        full_items,
        enabled=enable_translate,
        timeout=8,
        priority_ids=card_id_set,
    )
    engine_summary = ", ".join(f"{k}:{v}" for k, v in (trans_stats.get("engines") or {}).items()) or "无"
    print(
        f"\n[免费翻译] 状态={'开启' if enable_translate else '关闭'} | "
        f"待译={trans_stats['attempted']} | 成功={trans_stats['translated']} | "
        f"回退原文={trans_stats['failed']} | 引擎={engine_summary}"
    )
    if trans_stats.get("errors"):
        print(f"  [翻译降级日志] {' ; '.join(trans_stats['errors'])}")

    # 4. 渲染微信卡片 HTML 与完整榜单静态页
    now_utc = datetime.now(timezone.utc)
    now_bjt = now_utc.astimezone(BJT)
    full_report_url = os.getenv("FULL_REPORT_URL", "").strip()

    card_html = render_card_html(
        card_by_category=card_by_cat,
        source_statuses=all_statuses,
        stats=stats,
        full_report_url=full_report_url,
        generated_at=now_utc,
        for_wechat_push=False,
    )
    push_card_html = render_card_html(
        card_by_category=card_by_cat,
        source_statuses=all_statuses,
        stats=stats,
        full_report_url=full_report_url,
        generated_at=now_utc,
        for_wechat_push=True,
    )
    index_html = render_index_html(
        full_items=full_items,
        card_items=card_items,
        source_statuses=all_statuses,
        stats=stats,
        generated_at=now_utc,
    )

    out_dir = Path(args.output_dir)
    if not out_dir.is_absolute():
        out_dir = ROOT_DIR / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    card_path = out_dir / "card.html"
    index_path = out_dir / "index.html"
    summary_json_path = out_dir / "latest.json"

    card_path.write_text(card_html, encoding="utf-8")
    index_path.write_text(index_html, encoding="utf-8")
    summary_json_path.write_text(
        json.dumps(
            {
                "generated_at_bjt": now_bjt.isoformat(),
                "stats": stats,
                "translate": trans_stats,
                "sources": [s.to_dict() for s in all_statuses],
                "card_items": [it.to_dict() for it in card_items],
                "full_items": [it.to_dict() for it in full_items],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    _print_card_preview(card_by_cat)

    # 5. 推送微信（--dry-run 跳过），推送成功后回写历史，失败则不标记今日已推以便兜底重试
    push_title = f"每日国内外 & AI 热点 · {now_bjt.strftime('%m月%d日')}（精选{len(card_items)}条）"
    exit_code = 0
    if args.dry_run:
        print("\n[推送状态] --dry-run 模式已跳过微信发送。")
        if args.write_history and card_items:
            save_history(
                history_path,
                existing_history,
                card_items,
                keep_days=history_days,
                pushed_bjt_date=now_bjt.strftime("%Y-%m-%d"),
            )
    else:
        push_results = push_all_channels(
            title=push_title,
            html_content=push_card_html,
            card_by_category=card_by_cat,
            full_report_url=full_report_url,
        )
        if not push_results:
            print("\n[推送状态] 未检测到 PUSHPLUS_TOKEN / WXPUSHER_SPT / WXPUSHER_APP_TOKEN / WECOM_WEBHOOK，已跳过发送。")
            if card_items:
                save_history(
                    history_path,
                    existing_history,
                    card_items,
                    keep_days=history_days,
                    pushed_bjt_date=now_bjt.strftime("%Y-%m-%d"),
                )
        else:
            for r in push_results:
                mark = "成功" if r["ok"] else "失败"
                print(f"\n[推送状态] {r['channel']}: {mark} ({r['message']})")
            if any(r["ok"] for r in push_results):
                if card_items:
                    save_history(
                        history_path,
                        existing_history,
                        card_items,
                        keep_days=history_days,
                        pushed_bjt_date=now_bjt.strftime("%Y-%m-%d"),
                    )
            else:
                print("\n[ERROR] 所有已配置的微信推送通道均失败，本次不更新 history.json 以便后续兜底任务重试。")
                exit_code = 1

    elapsed_total = time.perf_counter() - t_start
    print(f"\n[产物输出]")
    print(f"  - 微信精简卡片: {card_path}")
    print(f"  - 完整榜单网页: {index_path}")
    print(f"  - 结构化数据  : {summary_json_path}")
    print(f"  - 总耗时      : {elapsed_total:.1f}s")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
