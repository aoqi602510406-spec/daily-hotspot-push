"""GitHub Trending（总榜/Python/TypeScript）与近 7 天高星黑马并发抓取器。"""

from __future__ import annotations

import hashlib
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

from src.models import NewsItem, SourceStatus

HTML_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def _parse_int(text: str) -> int:
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits) if digits else 0


def _make_id(repo: str) -> str:
    return hashlib.md5(f"github|{repo.lower()}".encode("utf-8")).hexdigest()[:16]


def _fetch_trending_board(
    board_cfg: Dict[str, Any],
    timeout: int = 12,
    weight: float = 9.0,
) -> Tuple[List[NewsItem], SourceStatus]:
    name = str(board_cfg.get("name", "GitHub Trending"))
    language = str(board_cfg.get("language", "")).strip()
    since = str(board_cfg.get("since", "daily")).strip() or "daily"
    max_items = int(board_cfg.get("max_items", 15))

    lang_part = f"/{quote(language)}" if language else ""
    url = f"https://github.com/trending{lang_part}?since={quote(since)}"

    t0 = time.perf_counter()
    last_err = ""
    conn_to = min(4, max(2, timeout // 2))
    for attempt in range(2):
        try:
            resp = requests.get(url, headers=HTML_HEADERS, timeout=(conn_to, timeout))
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "lxml")
            articles = soup.select("article.Box-row")
            if not articles:
                last_err = "未解析到 Trending 仓库列表"
                continue

            items: List[NewsItem] = []
            for rank, art in enumerate(articles, 1):
                h2_a = art.select_one("h2 a")
                if not h2_a:
                    continue
                href = (h2_a.get("href") or "").strip()
                repo = href.strip("/")
                if not repo or "/" not in repo:
                    continue
                repo_url = f"https://github.com/{repo}"

                desc_el = art.select_one("p")
                desc = re.sub(r"\s+", " ", desc_el.get_text(" ", strip=True)) if desc_el else ""

                lang_el = art.select_one('span[itemprop="programmingLanguage"]')
                prog_lang = lang_el.get_text(strip=True) if lang_el else (language.capitalize() if language else "")

                stars_total = 0
                forks_total = 0
                for a in art.select("a.Link--muted"):
                    a_href = a.get("href") or ""
                    if a_href.endswith("/stargazers"):
                        stars_total = _parse_int(a.get_text(strip=True))
                    elif a_href.endswith("/forks"):
                        forks_total = _parse_int(a.get_text(strip=True))

                today_el = art.select_one("span.d-inline-block.float-sm-right")
                stars_today = _parse_int(today_el.get_text(strip=True)) if today_el else 0

                items.append(
                    NewsItem(
                        id=_make_id(repo),
                        title=repo,
                        url=repo_url,
                        source=name,
                        category="github",
                        summary=desc or "GitHub 每日飙升开源项目",
                        published_at=datetime.now(timezone.utc),
                        source_weight=weight,
                        lang="en",
                        extra={
                            "repo": repo,
                            "language": prog_lang,
                            "stars": stars_total,
                            "forks": forks_total,
                            "stars_today": stars_today,
                            "trending_rank": rank,
                            "github_type": "trending",
                        },
                    )
                )
                if len(items) >= max_items:
                    break

            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            return items, SourceStatus(
                name=name,
                category="github",
                kind="github",
                ok=True,
                count=len(items),
                elapsed_ms=elapsed_ms,
                endpoint=url,
            )
        except (requests.exceptions.ConnectTimeout, requests.exceptions.ConnectionError, requests.exceptions.SSLError) as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            break
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            if attempt == 0:
                time.sleep(0.5)

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return [], SourceStatus(
        name=name,
        category="github",
        kind="github",
        ok=False,
        count=0,
        elapsed_ms=elapsed_ms,
        error=last_err[:180],
        endpoint=url,
    )


def _fetch_dark_horses(
    search_cfg: Dict[str, Any],
    timeout: int = 12,
    weight: float = 8.8,
) -> Tuple[List[NewsItem], SourceStatus]:
    name = str(search_cfg.get("name", "GitHub 近7天黑马"))
    days = int(search_cfg.get("days", 7))
    max_items = int(search_cfg.get("max_items", 12))
    queries = list(search_cfg.get("queries") or ["stars:>=200"])

    since_date = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "DailyHotspotBot/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    t0 = time.perf_counter()
    seen_repos = set()
    items: List[NewsItem] = []
    last_err = ""
    endpoint = "https://api.github.com/search/repositories"

    for q_expr in queries:
        full_q = f"{q_expr} created:>={since_date}"
        params = {
            "q": full_q,
            "sort": "stars",
            "order": "desc",
            "per_page": min(max_items, 20),
        }
        try:
            resp = requests.get(endpoint, headers=headers, params=params, timeout=(min(4, timeout), timeout))
            resp.raise_for_status()
            payload = resp.json()
            for repo_obj in payload.get("items", []) or []:
                repo = repo_obj.get("full_name") or ""
                if not repo or repo.lower() in seen_repos:
                    continue
                seen_repos.add(repo.lower())

                created_raw = repo_obj.get("created_at") or ""
                created_dt: Optional[datetime] = None
                try:
                    created_dt = datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
                except Exception:
                    created_dt = datetime.now(timezone.utc)

                stars_total = int(repo_obj.get("stargazers_count") or 0)
                age_days = max(1.0, (datetime.now(timezone.utc) - created_dt).total_seconds() / 86400.0)
                est_daily_stars = max(1, int(stars_total / age_days))

                items.append(
                    NewsItem(
                        id=_make_id(repo),
                        title=repo,
                        url=repo_obj.get("html_url") or f"https://github.com/{repo}",
                        source=name,
                        category="github",
                        summary=re.sub(r"\s+", " ", str(repo_obj.get("description") or "")).strip()
                        or "近 7 天快速蹿红的开源新项目",
                        published_at=created_dt,
                        source_weight=weight,
                        lang="en",
                        extra={
                            "repo": repo,
                            "language": repo_obj.get("language") or "",
                            "stars": stars_total,
                            "forks": int(repo_obj.get("forks_count") or 0),
                            "stars_today": est_daily_stars,
                            "stars_today_estimated": True,
                            "topics": (repo_obj.get("topics") or [])[:5],
                            "github_type": "dark_horse",
                        },
                    )
                )
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"

    items.sort(key=lambda x: x.extra.get("stars", 0), reverse=True)
    items = items[:max_items]
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    return items, SourceStatus(
        name=name,
        category="github",
        kind="github",
        ok=len(items) > 0,
        count=len(items),
        elapsed_ms=elapsed_ms,
        error="" if items else (last_err[:180] or "未检索到符合条件的黑马仓库"),
        endpoint=endpoint,
    )


def _fetch_github_newsnow_fallback(
    newsnow_id: str = "github-trending-today",
    timeout: int = 12,
    weight: float = 9.0,
) -> Tuple[List[NewsItem], SourceStatus]:
    """当直连 GitHub 受限时，使用公开 Trending 镜像接口兜底，确保本地预览可用。"""
    name = "GitHub Trending 镜像"
    url = f"https://newsnow.busiyi.world/api/s?id={quote(newsnow_id)}"
    headers = {
        "User-Agent": HTML_HEADERS["User-Agent"],
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://newsnow.busiyi.world/",
    }
    t0 = time.perf_counter()
    try:
        resp = requests.get(url, headers=headers, timeout=(min(5, timeout), timeout))
        resp.raise_for_status()
        payload = resp.json()
        rows = payload.get("items", []) or []
        items: List[NewsItem] = []
        for rank, row in enumerate(rows, 1):
            raw_id = str(row.get("id") or "").strip("/")
            raw_title = re.sub(r"\s+", "", str(row.get("title") or ""))
            repo = raw_id if "/" in raw_id else raw_title
            if not repo or "/" not in repo:
                continue
            repo_url = str(row.get("url") or f"https://github.com/{repo}")
            extra = row.get("extra") or {}
            stars_total = _parse_int(str(extra.get("info") or ""))
            desc = re.sub(r"\s+", " ", str(extra.get("hover") or "")).strip() or "GitHub 今日热门飙升开源项目"
            items.append(
                NewsItem(
                    id=_make_id(repo),
                    title=repo,
                    url=repo_url,
                    source=name,
                    category="github",
                    summary=desc,
                    published_at=datetime.now(timezone.utc),
                    source_weight=weight,
                    lang="en",
                    extra={
                        "repo": repo,
                        "language": "",
                        "stars": stars_total,
                        "forks": 0,
                        "stars_today": 0,
                        "trending_rank": rank,
                        "github_type": "trending",
                    },
                )
            )
            if len(items) >= 20:
                break
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return items, SourceStatus(
            name=name,
            category="github",
            kind="github",
            ok=len(items) > 0,
            count=len(items),
            elapsed_ms=elapsed_ms,
            error="" if items else "镜像返回空列表",
            endpoint=url,
        )
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return [], SourceStatus(
            name=name,
            category="github",
            kind="github",
            ok=False,
            count=0,
            elapsed_ms=elapsed_ms,
            error=f"{type(exc).__name__}: {exc}"[:180],
            endpoint=url,
        )


def fetch_all_github(
    github_cfg: Dict[str, Any],
    timeout: int = 12,
    default_weight: float = 9.0,
) -> Tuple[List[NewsItem], List[SourceStatus]]:
    if not github_cfg or not github_cfg.get("enabled", True):
        return [], []

    weight = float(github_cfg.get("weight", default_weight))
    tasks = []
    for board in github_cfg.get("trending") or []:
        if board.get("enabled", True):
            tasks.append((_fetch_trending_board, board, timeout, weight))

    dark_cfg = github_cfg.get("search_dark_horses") or {}
    if dark_cfg.get("enabled", True):
        tasks.append((_fetch_dark_horses, dark_cfg, timeout, weight - 0.2))

    raw_items: List[NewsItem] = []
    statuses: List[SourceStatus] = []

    with ThreadPoolExecutor(max_workers=max(1, min(4, len(tasks)))) as pool:
        futs = [pool.submit(fn, cfg, to, w) for fn, cfg, to, w in tasks]
        for fut in as_completed(futs):
            try:
                items, st = fut.result()
                raw_items.extend(items)
                statuses.append(st)
            except Exception as exc:
                statuses.append(
                    SourceStatus(
                        name="GitHub",
                        category="github",
                        kind="github",
                        ok=False,
                        error=str(exc)[:180],
                    )
                )

    # 若直连 GitHub 全部受限（如国内本地无代理测试），自动回退到公开 Trending 镜像接口
    fallback_id = str(github_cfg.get("fallback_newsnow_id") or "github-trending-today").strip()
    if not raw_items and fallback_id:
        fb_items, fb_status = _fetch_github_newsnow_fallback(fallback_id, timeout=timeout, weight=weight)
        raw_items.extend(fb_items)
        statuses.append(fb_status)

    # 合并同一仓库在总榜/语言榜/黑马榜中的重复条目，保留更丰富的指标
    merged: Dict[str, NewsItem] = {}
    for item in raw_items:
        key = str(item.extra.get("repo") or item.title).lower()
        if key not in merged:
            merged[key] = item
        else:
            existing = merged[key]
            if item.source not in existing.related_sources:
                existing.related_sources.append(item.source)
                existing.cluster_size = len(existing.related_sources)
            # 优先保留真实 Trending 的今日新增 Star（非估算值）
            if existing.extra.get("stars_today_estimated") and not item.extra.get("stars_today_estimated"):
                existing.extra["stars_today"] = item.extra.get("stars_today", 0)
                existing.extra["stars_today_estimated"] = False
                existing.source = item.source
            else:
                existing.extra["stars_today"] = max(
                    int(existing.extra.get("stars_today", 0)),
                    int(item.extra.get("stars_today", 0)),
                )
            existing.extra["stars"] = max(
                int(existing.extra.get("stars", 0)),
                int(item.extra.get("stars", 0)),
            )
            if not existing.extra.get("language") and item.extra.get("language"):
                existing.extra["language"] = item.extra["language"]
            if len(item.summary) > len(existing.summary):
                existing.summary = item.summary

    return list(merged.values()), statuses
