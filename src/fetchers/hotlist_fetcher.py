"""国内综合热榜与实时快讯并发抓取器（官方公开接口优先 + 多镜像兜底）。"""

from __future__ import annotations

import hashlib
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import requests

from src.models import NewsItem, SourceStatus

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def _clean_text(text: str, max_len: int = 200) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        return text[: max_len - 1].rstrip() + "…"
    return text


def _make_id(source: str, url: str, title: str) -> str:
    raw = f"{source}|{url}|{title}".encode("utf-8", errors="ignore")
    return hashlib.md5(raw).hexdigest()[:16]


def _ts_to_dt(ts: Any) -> Optional[datetime]:
    try:
        val = float(ts)
        if val > 1e12:
            val /= 1000.0
        if val > 1e9:
            return datetime.fromtimestamp(val, tz=timezone.utc)
    except Exception:
        pass
    return None


def _get_json(url: str, timeout: int, headers: Optional[Dict[str, str]] = None) -> Any:
    merged = dict(DEFAULT_HEADERS)
    if headers:
        merged.update(headers)
    conn_to = min(5, max(3, timeout // 2))
    resp = requests.get(url, headers=merged, timeout=(conn_to, timeout))
    resp.raise_for_status()
    return resp.json()


def _fetch_wallstreetcn(timeout: int, max_items: int) -> Tuple[List[Dict[str, Any]], str]:
    url = "https://api-one-wscn.awtmt.com/apiv1/content/lives?channel=global-channel&limit=25"
    data = _get_json(url, timeout=timeout)
    rows = data.get("data", {}).get("items", []) or []
    results: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows, 1):
        title = _clean_text(row.get("title") or row.get("content_text") or "", 120)
        summary = _clean_text(row.get("content_text") or "", 200)
        if not title:
            continue
        link = row.get("uri") or f"https://wallstreetcn.com/livenews/{row.get('id', '')}"
        results.append(
            {
                "title": title,
                "url": link,
                "summary": summary if summary != title else "",
                "published_at": _ts_to_dt(row.get("display_time")),
                "rank": idx,
            }
        )
        if len(results) >= max_items:
            break
    return results, url


def _fetch_cls(timeout: int, max_items: int) -> Tuple[List[Dict[str, Any]], str]:
    url = "https://www.cls.cn/nodeapi/updateTelegraphList?app=CailianpressWeb&os=web&rn=25"
    data = _get_json(url, timeout=timeout, headers={"Referer": "https://www.cls.cn/telegraph"})
    rows = data.get("data", {}).get("roll_data", []) or []
    results: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows, 1):
        raw_title = row.get("title") or ""
        raw_content = row.get("content") or row.get("brief") or ""
        if not raw_title and raw_content:
            m = re.match(r"【([^】]+)】(.*)", raw_content)
            if m and len(m.group(1)) >= 8:
                raw_title = m.group(1)
            else:
                body = re.sub(r"^【[^】]+】", "", raw_content).strip()
                first_clause = re.split(r"[。；\n]", body)[0].strip()
                raw_title = first_clause[:48] if first_clause else body[:48]
        title = _clean_text(raw_title, 56)
        summary = _clean_text(raw_content, 200)
        if not title:
            continue
        item_id = row.get("id", "")
        link = row.get("shareurl") or f"https://www.cls.cn/detail/{item_id}"
        results.append(
            {
                "title": title,
                "url": link,
                "summary": summary,
                "published_at": _ts_to_dt(row.get("ctime")),
                "rank": idx,
            }
        )
        if len(results) >= max_items:
            break
    return results, url


def _fetch_thepaper(timeout: int, max_items: int) -> Tuple[List[Dict[str, Any]], str]:
    url = "https://cache.thepaper.cn/contentapi/wwwIndex/rightSidebar"
    data = _get_json(url, timeout=timeout, headers={"Referer": "https://www.thepaper.cn/"})
    rows = data.get("data", {}).get("hotNews", []) or []
    results: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows, 1):
        title = _clean_text(row.get("name") or "", 120)
        cont_id = row.get("contId") or ""
        if not title or not cont_id:
            continue
        results.append(
            {
                "title": title,
                "url": f"https://www.thepaper.cn/newsDetail_forward_{cont_id}",
                "summary": _clean_text(row.get("nodeInfo", {}).get("name", ""), 80),
                "published_at": _ts_to_dt(row.get("pubTimeLong")),
                "rank": idx,
            }
        )
        if len(results) >= max_items:
            break
    return results, url


def _fetch_zhihu(timeout: int, max_items: int) -> Tuple[List[Dict[str, Any]], str]:
    url = "https://www.zhihu.com/api/v3/feed/topstory/hot-lists/total?limit=30"
    data = _get_json(url, timeout=timeout, headers={"Referer": "https://www.zhihu.com/hot"})
    rows = data.get("data", []) or []
    results: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows, 1):
        target = row.get("target") or {}
        title = _clean_text(target.get("title") or "", 120)
        qid = target.get("id") or ""
        if not title:
            continue
        link = f"https://www.zhihu.com/question/{qid}" if qid else "https://www.zhihu.com/hot"
        summary = _clean_text(target.get("excerpt") or row.get("detail_text") or "", 180)
        results.append(
            {
                "title": title,
                "url": link,
                "summary": summary,
                "published_at": _ts_to_dt(target.get("created")),
                "rank": idx,
                "hot_text": row.get("detail_text", ""),
            }
        )
        if len(results) >= max_items:
            break
    return results, url


def _fetch_baidu(timeout: int, max_items: int) -> Tuple[List[Dict[str, Any]], str]:
    url = "https://top.baidu.com/api/board?platform=wise&tab=realtime"
    data = _get_json(url, timeout=timeout, headers={"Referer": "https://top.baidu.com/board?tab=realtime"})
    cards = data.get("data", {}).get("cards", []) or []
    rows = []
    for card in cards:
        content = card.get("content") or []
        if content and isinstance(content[0], dict) and "content" in content[0]:
            rows.extend(content[0].get("content") or [])
        else:
            rows.extend(content)
    results: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows, 1):
        if row.get("isTop"):
            continue
        title = _clean_text(row.get("word") or row.get("query") or "", 120)
        if not title:
            continue
        link = row.get("url") or row.get("rawUrl") or f"https://www.baidu.com/s?wd={quote(title)}"
        summary = _clean_text(row.get("desc") or "", 180)
        results.append(
            {
                "title": title,
                "url": link,
                "summary": summary,
                "published_at": None,
                "rank": idx,
                "hot_text": str(row.get("hotScore", "")),
            }
        )
        if len(results) >= max_items:
            break
    return results, url


def _fetch_weibo(timeout: int, max_items: int) -> Tuple[List[Dict[str, Any]], str]:
    url = "https://weibo.com/ajax/side/hotSearch"
    data = _get_json(url, timeout=timeout, headers={"Referer": "https://weibo.com/"})
    rows = data.get("data", {}).get("realtime", []) or []
    results: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows, 1):
        if row.get("is_ad") or row.get("ad_channel"):
            continue
        word = _clean_text(row.get("note") or row.get("word") or "", 120)
        if not word:
            continue
        query = row.get("word_scheme") or f"#{word}#"
        link = f"https://s.weibo.com/weibo?q={quote(query)}"
        cat = row.get("category") or ""
        hot_num = row.get("num") or ""
        summary = f"分类：{cat} | 热度：{hot_num}" if cat else (f"热度：{hot_num}" if hot_num else "")
        results.append(
            {
                "title": word,
                "url": link,
                "summary": summary,
                "published_at": None,
                "rank": idx,
            }
        )
        if len(results) >= max_items:
            break
    return results, url


def _fetch_bilibili(timeout: int, max_items: int) -> Tuple[List[Dict[str, Any]], str]:
    url = "https://api.bilibili.com/x/web-interface/popular?ps=25&pn=1"
    data = _get_json(url, timeout=timeout, headers={"Referer": "https://www.bilibili.com/"})
    rows = data.get("data", {}).get("list", []) or []
    results: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows, 1):
        title = _clean_text(row.get("title") or "", 120)
        bvid = row.get("bvid") or ""
        if not title or not bvid:
            continue
        owner = (row.get("owner") or {}).get("name", "")
        stat = row.get("stat") or {}
        view = stat.get("view", 0)
        view_str = f"{view / 10000:.1f}万播放" if isinstance(view, (int, float)) and view >= 10000 else f"{view}播放"
        rcmd = (row.get("rcmd_reason") or {}).get("content", "")
        desc = _clean_text(row.get("desc") or "", 120)
        prefix = f"UP主：{owner} · {view_str}" + (f" · {rcmd}" if rcmd else "")
        summary = f"{prefix}。{desc}" if desc and desc != "-" else prefix
        results.append(
            {
                "title": title,
                "url": f"https://www.bilibili.com/video/{bvid}",
                "summary": _clean_text(summary, 180),
                "published_at": _ts_to_dt(row.get("pubdate")),
                "rank": idx,
            }
        )
        if len(results) >= max_items:
            break
    return results, url


def _fetch_toutiao(timeout: int, max_items: int) -> Tuple[List[Dict[str, Any]], str]:
    url = "https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc"
    data = _get_json(url, timeout=timeout, headers={"Referer": "https://www.toutiao.com/"})
    rows = data.get("data", []) or []
    results: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows, 1):
        title = _clean_text(row.get("Title") or "", 120)
        link = row.get("Url") or ""
        if not title or not link:
            continue
        hot = row.get("HotValue") or ""
        label = row.get("LabelDesc") or ""
        summary = f"头条热度：{hot}" + (f" · {label}" if label else "") if hot else label
        results.append(
            {
                "title": title,
                "url": link,
                "summary": summary,
                "published_at": None,
                "rank": idx,
            }
        )
        if len(results) >= max_items:
            break
    return results, url


def _fetch_newsnow_fallback(newsnow_id: str, timeout: int, max_items: int) -> Tuple[List[Dict[str, Any]], str]:
    url = f"https://newsnow.busiyi.world/api/s?id={quote(newsnow_id)}"
    data = _get_json(url, timeout=timeout, headers={"Referer": "https://newsnow.busiyi.world/"})
    rows = data.get("items", []) or []
    results: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows, 1):
        title = _clean_text(row.get("title") or "", 120)
        link = row.get("url") or row.get("mobileUrl") or ""
        if not title or not link:
            continue
        extra = row.get("extra") or {}
        summary = _clean_text(extra.get("hover") or extra.get("info") or "", 180)
        results.append(
            {
                "title": title,
                "url": link,
                "summary": summary,
                "published_at": _ts_to_dt(row.get("pubDate")),
                "rank": idx,
            }
        )
        if len(results) >= max_items:
            break
    return results, url


PROVIDER_MAP = {
    "wallstreetcn": _fetch_wallstreetcn,
    "cls": _fetch_cls,
    "thepaper": _fetch_thepaper,
    "zhihu": _fetch_zhihu,
    "baidu": _fetch_baidu,
    "weibo": _fetch_weibo,
    "bilibili": _fetch_bilibili,
    "toutiao": _fetch_toutiao,
}


def fetch_single_hotlist(
    cfg: Dict[str, Any],
    timeout: int = 12,
    default_weight: float = 7.5,
) -> Tuple[List[NewsItem], SourceStatus]:
    name = str(cfg.get("name", "Unknown Hotlist"))
    category = str(cfg.get("category", "china"))
    provider = str(cfg.get("provider", "")).strip().lower()
    newsnow_id = str(cfg.get("newsnow_id", "")).strip()
    weight = float(cfg.get("weight", default_weight))
    lang = str(cfg.get("lang", "zh"))
    max_items = int(cfg.get("max_items", 15))

    t0 = time.perf_counter()
    last_err = ""
    endpoint = ""

    attempts = []
    if provider in PROVIDER_MAP:
        attempts.append(("direct", lambda: PROVIDER_MAP[provider](timeout, max_items)))
    if newsnow_id:
        attempts.append(("newsnow", lambda: _fetch_newsnow_fallback(newsnow_id, timeout, max_items)))

    for _, fn in attempts:
        try:
            raw_rows, used_url = fn()
            endpoint = used_url
            if not raw_rows:
                last_err = "接口返回空列表"
                continue

            items: List[NewsItem] = []
            for row in raw_rows[:max_items]:
                title = row["title"]
                link = row["url"]
                items.append(
                    NewsItem(
                        id=_make_id(name, link, title),
                        title=title,
                        url=link,
                        source=name,
                        category=category,
                        summary=row.get("summary", ""),
                        published_at=row.get("published_at"),
                        source_weight=weight,
                        lang=lang,
                        extra={
                            "hotlist_rank": row.get("rank", 99),
                            "hot_text": row.get("hot_text", ""),
                            "is_hotlist": True,
                        },
                    )
                )

            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            return items, SourceStatus(
                name=name,
                category=category,
                kind="hotlist",
                ok=True,
                count=len(items),
                elapsed_ms=elapsed_ms,
                endpoint=endpoint,
            )
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return [], SourceStatus(
        name=name,
        category=category,
        kind="hotlist",
        ok=False,
        count=0,
        elapsed_ms=elapsed_ms,
        error=last_err[:180],
        endpoint=endpoint,
    )


def fetch_all_hotlists(
    hotlist_configs: List[Dict[str, Any]],
    timeout: int = 12,
    default_weight: float = 7.5,
    max_workers: int = 8,
) -> Tuple[List[NewsItem], List[SourceStatus]]:
    enabled = [cfg for cfg in (hotlist_configs or []) if cfg.get("enabled", True)]
    if not enabled:
        return [], []

    all_items: List[NewsItem] = []
    statuses: List[SourceStatus] = []

    with ThreadPoolExecutor(max_workers=min(max_workers, len(enabled))) as pool:
        future_map = {
            pool.submit(fetch_single_hotlist, cfg, timeout, default_weight): cfg
            for cfg in enabled
        }
        for fut in as_completed(future_map):
            try:
                items, st = fut.result()
                all_items.extend(items)
                statuses.append(st)
            except Exception as exc:
                cfg = future_map[fut]
                statuses.append(
                    SourceStatus(
                        name=str(cfg.get("name", "Unknown")),
                        category=str(cfg.get("category", "china")),
                        kind="hotlist",
                        ok=False,
                        error=str(exc)[:180],
                    )
                )

    return all_items, statuses
