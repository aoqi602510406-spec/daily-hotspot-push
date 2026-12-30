"""国内外 RSS/Atom 并发抓取器。

特性：
- ThreadPoolExecutor 并发抓取
- 单源超时控制 + 自动重试 1 次 + fallback_urls 降级
- 真实浏览器 User-Agent，降低反爬拦截
- 单源异常完全隔离，输出详细的 SourceStatus 报告
"""

from __future__ import annotations

import hashlib
import html
import re
import time
from calendar import timegm
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List, Optional, Tuple

import feedparser
import requests
from bs4 import BeautifulSoup

from src.models import NewsItem, SourceStatus

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def _clean_html_text(raw: str, max_len: int = 240) -> str:
    """去除 HTML 标签并压缩空白字符。"""
    if not raw:
        return ""
    unescaped = html.unescape(raw)
    soup = BeautifulSoup(unescaped, "lxml")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = soup.get_text(" ", strip=True)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def _parse_entry_time(entry: Any) -> Optional[datetime]:
    """尽力从 feedparser entry 解析 UTC 时间。"""
    for attr in ("published_parsed", "updated_parsed", "created_parsed"):
        val = getattr(entry, attr, None)
        if val is not None:
            try:
                ts = timegm(val)
                return datetime.fromtimestamp(ts, tz=timezone.utc)
            except Exception:
                pass

    for attr in ("published", "updated", "created"):
        raw = getattr(entry, attr, None)
        if not raw or not isinstance(raw, str):
            continue
        raw_s = raw.strip()
        try:
            dt = parsedate_to_datetime(raw_s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:
            pass
        try:
            iso = raw_s.replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:
            pass
    return None


def _make_item_id(source: str, url: str, title: str) -> str:
    raw = f"{source}|{url}|{title}".encode("utf-8", errors="ignore")
    return hashlib.sha1(raw).hexdigest()[:16]


def _matches_keywords(title: str, summary: str, keywords: List[str]) -> bool:
    if not keywords:
        return True
    haystack = f"{title} {summary}".lower()
    for kw in keywords:
        if kw and kw.lower() in haystack:
            return True
    return False


def _fetch_single_url(url: str, timeout: int) -> bytes:
    """拉取单个 URL，临时读取错误自动重试 1 次，连接超时/SSL 失败快速降级。"""
    last_exc: Optional[Exception] = None
    connect_timeout = min(5, max(3, timeout // 2))
    for attempt in range(2):
        try:
            resp = requests.get(
                url,
                headers=DEFAULT_HEADERS,
                timeout=(connect_timeout, timeout),
                allow_redirects=True,
            )
            resp.raise_for_status()
            if not resp.content:
                raise ValueError("Empty response body")
            return resp.content
        except (requests.exceptions.ConnectTimeout, requests.exceptions.SSLError) as exc:
            last_exc = exc
            break
        except Exception as exc:
            last_exc = exc
            if attempt == 0:
                time.sleep(0.5)
    assert last_exc is not None
    raise last_exc


def fetch_single_rss(
    source_cfg: Dict[str, Any],
    timeout: int = 12,
    default_weight: float = 7.5,
) -> Tuple[List[NewsItem], SourceStatus]:
    """抓取单个 RSS 信源，支持 fallback_urls 自动降级。"""
    name = str(source_cfg.get("name", "Unknown RSS"))
    category = str(source_cfg.get("category", "world"))
    primary_url = str(source_cfg.get("url", "")).strip()
    fallback_urls = [str(u).strip() for u in (source_cfg.get("fallback_urls") or []) if u]
    urls = [u for u in [primary_url, *fallback_urls] if u]

    weight = float(source_cfg.get("weight", default_weight))
    lang = str(source_cfg.get("lang", "zh"))
    max_items = int(source_cfg.get("max_items", 20))
    filter_keywords = list(source_cfg.get("filter_keywords") or [])

    t0 = time.perf_counter()
    last_err = ""
    used_url = primary_url

    for candidate_url in urls:
        used_url = candidate_url
        try:
            raw_bytes = _fetch_single_url(candidate_url, timeout=timeout)
            parsed = feedparser.parse(raw_bytes)
            entries = getattr(parsed, "entries", None) or []
            if not entries:
                bozo_exc = getattr(parsed, "bozo_exception", None)
                last_err = f"空列表 ({bozo_exc})" if bozo_exc else "RSS 无有效条目"
                continue

            items: List[NewsItem] = []
            for entry in entries:
                title = _clean_html_text(str(getattr(entry, "title", "") or ""), max_len=200)
                link = str(getattr(entry, "link", "") or "").strip()
                if not title or not link:
                    continue

                raw_summary = (
                    getattr(entry, "summary", None)
                    or getattr(entry, "description", None)
                    or ""
                )
                if not raw_summary and getattr(entry, "content", None):
                    try:
                        raw_summary = entry.content[0].get("value", "")
                    except Exception:
                        raw_summary = ""
                summary = _clean_html_text(str(raw_summary), max_len=240)

                if filter_keywords and not _matches_keywords(title, summary, filter_keywords):
                    continue

                published_at = _parse_entry_time(entry)
                item = NewsItem(
                    id=_make_item_id(name, link, title),
                    title=title,
                    url=link,
                    source=name,
                    category=category,
                    summary=summary,
                    published_at=published_at,
                    source_weight=weight,
                    lang=lang,
                    extra={"feed_url": candidate_url},
                )
                items.append(item)
                if len(items) >= max_items:
                    break

            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            return items, SourceStatus(
                name=name,
                category=category,
                kind="rss",
                ok=True,
                count=len(items),
                elapsed_ms=elapsed_ms,
                endpoint=used_url,
            )
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return [], SourceStatus(
        name=name,
        category=category,
        kind="rss",
        ok=False,
        count=0,
        elapsed_ms=elapsed_ms,
        error=last_err[:180],
        endpoint=used_url,
    )


def fetch_all_rss(
    rss_configs: List[Dict[str, Any]],
    timeout: int = 12,
    default_weight: float = 7.5,
    max_workers: int = 10,
) -> Tuple[List[NewsItem], List[SourceStatus]]:
    """并发抓取全部已启用的 RSS 信源。"""
    enabled = [cfg for cfg in (rss_configs or []) if cfg.get("enabled", True)]
    if not enabled:
        return [], []

    all_items: List[NewsItem] = []
    statuses: List[SourceStatus] = []

    with ThreadPoolExecutor(max_workers=min(max_workers, len(enabled))) as pool:
        future_map = {
            pool.submit(fetch_single_rss, cfg, timeout, default_weight): cfg
            for cfg in enabled
        }
        for fut in as_completed(future_map):
            cfg = future_map[fut]
            try:
                items, status = fut.result()
                all_items.extend(items)
                statuses.append(status)
            except Exception as exc:
                statuses.append(
                    SourceStatus(
                        name=str(cfg.get("name", "Unknown")),
                        category=str(cfg.get("category", "world")),
                        kind="rss",
                        ok=False,
                        error=f"{type(exc).__name__}: {exc}"[:180],
                        endpoint=str(cfg.get("url", "")),
                    )
                )

    return all_items, statuses
