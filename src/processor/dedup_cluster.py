"""零额度核心处理流水线：时间窗过滤、历史去重、跨平台聚簇与规则打分。"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple
from urllib.parse import urlparse, urlunparse

from src.models import CATEGORY_ORDER, NewsItem

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
NON_WORD_RE = re.compile(r"[^\u4e00-\u9fffa-zA-Z0-9]+")
EN_TOKEN_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9\-\+\.]{1,}")

EN_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "you", "your", "our", "its", "into",
    "about", "over", "after", "new", "how", "why", "what", "when", "who",
    "says", "said", "will", "can", "may", "out", "off", "more", "than",
}


def has_cjk(text: str) -> bool:
    return bool(CJK_RE.search(text or ""))


def normalize_url(url: str) -> str:
    try:
        parsed = urlparse((url or "").strip())
        clean = parsed._replace(fragment="", query="")
        return urlunparse(clean).rstrip("/").lower()
    except Exception:
        return (url or "").strip().lower()


def normalize_title(title: str) -> str:
    text = (title or "").lower()
    text = re.sub(r"\[[^\]]*\]|【[^】]*】", " ", text)
    text = NON_WORD_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def title_fingerprint(title: str) -> str:
    norm = normalize_title(title)
    return hashlib.md5(norm.encode("utf-8")).hexdigest()[:16]


def _extract_tokens(text: str) -> Set[str]:
    norm = normalize_title(text)
    tokens: Set[str] = set()
    # 英文与数字词元
    for tok in EN_TOKEN_RE.findall(norm):
        if len(tok) >= 2 and tok not in EN_STOPWORDS:
            tokens.add(tok)
    # 中文字符 bigram + 连续汉字块
    cjk_runs = re.findall(r"[\u4e00-\u9fff]+", norm)
    for run in cjk_runs:
        if len(run) == 1:
            tokens.add(run)
        else:
            for i in range(len(run) - 1):
                tokens.add(run[i : i + 2])
    return tokens


def _title_similarity(norm_a: str, toks_a: Set[str], norm_b: str, toks_b: Set[str]) -> float:
    if not norm_a or not norm_b:
        return 0.0
    if norm_a == norm_b:
        return 1.0
    jaccard = (len(toks_a & toks_b) / len(toks_a | toks_b)) if (toks_a and toks_b) else 0.0
    # 快速剪枝，加速大批量比对
    if jaccard < 0.14 and abs(len(norm_a) - len(norm_b)) > 24:
        return jaccard
    seq = SequenceMatcher(None, norm_a, norm_b).ratio()
    return 0.65 * jaccard + 0.35 * seq


BJT = timezone(timedelta(hours=8))


def get_last_pushed_bjt_date(history_path: Path) -> str:
    """读取最近一次成功推送对应的北京时间日期 (YYYY-MM-DD)，无记录返回空串。"""
    if not history_path.exists():
        return ""
    try:
        data = json.loads(history_path.read_text(encoding="utf-8"))
        last_date = str(data.get("last_pushed_bjt_date") or "").strip()
        if last_date:
            return last_date
        updated_at = str(data.get("updated_at") or "").strip()
        if updated_at:
            dt = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(BJT).strftime("%Y-%m-%d")
    except Exception:
        pass
    return ""


def load_history(history_path: Path, keep_days: int = 7) -> Tuple[Set[str], Set[str], List[Dict[str, Any]]]:
    if not history_path.exists():
        return set(), set(), []
    try:
        data = json.loads(history_path.read_text(encoding="utf-8"))
        cutoff = datetime.now(timezone.utc) - timedelta(days=keep_days)
        valid_entries: List[Dict[str, Any]] = []
        seen_urls: Set[str] = set()
        seen_fps: Set[str] = set()
        for entry in data.get("items", []) or []:
            ts_str = entry.get("pushed_at", "")
            try:
                dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
            except Exception:
                dt = datetime.now(timezone.utc)
            if dt >= cutoff:
                valid_entries.append(entry)
                if entry.get("url_norm"):
                    seen_urls.add(entry["url_norm"])
                if entry.get("title_fp"):
                    seen_fps.add(entry["title_fp"])
        return seen_urls, seen_fps, valid_entries
    except Exception:
        return set(), set(), []


def save_history(
    history_path: Path,
    existing_entries: List[Dict[str, Any]],
    new_items: List[NewsItem],
    keep_days: int = 7,
    pushed_bjt_date: str | None = None,
) -> None:
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=keep_days)
    by_url: Dict[str, Dict[str, Any]] = {}

    for entry in existing_entries:
        try:
            dt = datetime.fromisoformat(str(entry.get("pushed_at", "")).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt < cutoff:
                continue
        except Exception:
            pass
        key = entry.get("url_norm") or entry.get("title_fp")
        if key:
            by_url[key] = entry

    now_iso = now.isoformat()
    bjt_date = pushed_bjt_date or now.astimezone(BJT).strftime("%Y-%m-%d")
    for item in new_items:
        u_norm = normalize_url(item.url)
        t_fp = title_fingerprint(item.title)
        by_url[u_norm or t_fp] = {
            "url_norm": u_norm,
            "title_fp": t_fp,
            "title": item.title[:80],
            "category": item.category,
            "pushed_at": now_iso,
        }

    history_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": now_iso,
        "last_pushed_bjt_date": bjt_date,
        "items": list(by_url.values()),
    }
    history_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _cluster_category_items(items: List[NewsItem], threshold: float) -> List[NewsItem]:
    if len(items) <= 1:
        return items

    # 预处理归一化标题与词元
    prepped = []
    for item in items:
        norm = normalize_title(item.title)
        toks = _extract_tokens(item.title)
        prepped.append((item, norm, toks))

    clusters: List[List[Tuple[NewsItem, str, Set[str]]]] = []
    for entry in prepped:
        item, norm, toks = entry
        matched_cluster = None
        best_sim = 0.0
        for cluster in clusters:
            rep_item, rep_norm, rep_toks = cluster[0]
            # 同一仓库直接归并；不同语言跨源靠英文专有名词也有机会命中
            sim = _title_similarity(norm, toks, rep_norm, rep_toks)
            if sim >= threshold and sim > best_sim:
                best_sim = sim
                matched_cluster = cluster
        if matched_cluster is not None:
            matched_cluster.append(entry)
        else:
            clusters.append([entry])

    merged_items: List[NewsItem] = []
    for cluster in clusters:
        members = [m[0] for m in cluster]
        # 选代表条：中文优先，其次高权重、带摘要、标题长度适中
        def rep_key(it: NewsItem) -> Tuple[int, float, int, int]:
            is_zh = 1 if has_cjk(it.title) else 0
            has_sum = 1 if len(it.summary) >= 20 else 0
            ideal_len = -abs(len(it.title) - 32)
            return (is_zh, it.source_weight, has_sum, ideal_len)

        members.sort(key=rep_key, reverse=True)
        rep = members[0]

        sources_order: List[str] = []
        for m in members:
            for src in m.related_sources or [m.source]:
                if src and src not in sources_order:
                    sources_order.append(src)

        rep.related_sources = sources_order
        rep.cluster_size = max(rep.cluster_size, len(sources_order))

        # 若代表条缺摘要，从同簇其他条目借用最优摘要
        if len(rep.summary) < 20:
            for m in members[1:]:
                if len(m.summary) > len(rep.summary):
                    rep.summary = m.summary
                    break

        # 保留最新时间与更高热榜排名
        latest_times = [m.published_at for m in members if m.published_at is not None]
        if latest_times:
            rep.published_at = max(latest_times)
        best_rank = min(
            (int(m.extra.get("hotlist_rank", 999)) for m in members),
            default=999,
        )
        if best_rank < 999:
            rep.extra["hotlist_rank"] = best_rank

        merged_items.append(rep)

    return merged_items


def _score_item(item: NewsItem, rules: Dict[str, Any], now: datetime) -> float:
    scoring = rules.get("scoring") or {}
    boost_kw: Dict[str, float] = rules.get("boost_keywords") or {}
    penalty_kw: Dict[str, float] = rules.get("penalty_keywords") or {}

    score = float(item.source_weight)

    # 1. 多源共振加分（上限 18 分）
    cluster_bonus = float(scoring.get("cluster_bonus_per_source", 4.5))
    score += min(18.0, max(0, item.cluster_size - 1) * cluster_bonus)

    # 2. 发布时效加分
    recency_max = float(scoring.get("recency_max_bonus", 4.0))
    if item.published_at is not None:
        age_hours = max(0.0, (now - item.published_at).total_seconds() / 3600.0)
        if age_hours <= 36.0:
            score += recency_max * max(0.0, 1.0 - age_hours / 36.0)
    elif item.extra.get("is_hotlist"):
        score += recency_max * 0.65

    # 3. 热榜排名加分
    if "hotlist_rank" in item.extra:
        rank = max(1, int(item.extra["hotlist_rank"]))
        rank_max = float(scoring.get("hotlist_rank_max_bonus", 3.5))
        score += rank_max * max(0.0, 1.0 - (rank - 1) / 20.0)

    # 4. GitHub 专项增量与总 Star 加分
    if item.category == "github":
        stars_today = max(0, int(item.extra.get("stars_today", 0)))
        stars_total = max(0, int(item.extra.get("stars", 0)))
        w_today = float(scoring.get("github_stars_today_weight", 2.2))
        w_total = float(scoring.get("github_stars_total_weight", 0.6))
        score += w_today * math.log10(stars_today + 1)
        score += w_total * math.log10(stars_total + 1)
        if item.extra.get("github_type") == "trending":
            score += 1.2

    # 5. 关键词加权与降权
    title_low = (item.title + " " + item.title_zh).lower()
    summary_low = (item.summary + " " + item.summary_zh).lower()

    kw_boost = 0.0
    for kw, pts in boost_kw.items():
        kw_low = str(kw).lower()
        if not kw_low:
            continue
        if kw_low in title_low:
            kw_boost += float(pts)
        elif kw_low in summary_low:
            kw_boost += float(pts) * 0.4
    score += min(10.0, kw_boost)

    for kw, pts in penalty_kw.items():
        kw_low = str(kw).lower()
        if kw_low and (kw_low in title_low or kw_low in summary_low):
            score += float(pts)

    return round(score, 2)


def process_items(
    raw_items: List[NewsItem],
    keywords_cfg: Dict[str, Any],
    history_path: Path,
    write_history: bool = True,
) -> Dict[str, Any]:
    """执行完整零额度处理流水线，返回精选卡片列表、完整榜单列表与统计指标。"""
    now = datetime.now(timezone.utc)
    pipeline_cfg = keywords_cfg.get("pipeline") or {}
    max_age_hours = float(pipeline_cfg.get("max_age_hours", 36))
    history_days = int(pipeline_cfg.get("history_days", 7))
    cluster_threshold = float(pipeline_cfg.get("cluster_threshold", 0.42))
    max_per_source_card = int(pipeline_cfg.get("max_per_source_in_card", 2))

    block_keywords = [str(k).lower() for k in (keywords_cfg.get("block_keywords") or []) if k]
    card_limits: Dict[str, int] = keywords_cfg.get("card_limits") or {
        "ai": 6,
        "github": 5,
        "world": 5,
        "china": 5,
    }
    full_limit = int(keywords_cfg.get("full_report_limit", 80))
    full_cat_min: Dict[str, int] = keywords_cfg.get("full_report_category_min") or {
        "ai": 22,
        "github": 16,
        "world": 18,
        "china": 24,
    }

    seen_hist_urls, seen_hist_fps, existing_hist = load_history(history_path, keep_days=history_days)

    # 1. 基础去重（精确 URL）+ 屏蔽词过滤 + 历史去重 + 时间窗
    by_category_fresh: Dict[str, List[NewsItem]] = {c: [] for c in CATEGORY_ORDER}
    by_category_older: Dict[str, List[NewsItem]] = {c: [] for c in CATEGORY_ORDER}
    seen_batch_urls: Set[str] = set()
    stats = {
        "raw_count": len(raw_items),
        "blocked_count": 0,
        "history_dedup_count": 0,
        "url_dedup_count": 0,
        "expired_count": 0,
    }

    for item in raw_items:
        cat = item.category if item.category in by_category_fresh else "world"
        title_low = item.title.lower()
        if any(bk in title_low for bk in block_keywords):
            stats["blocked_count"] += 1
            continue

        u_norm = normalize_url(item.url)
        t_fp = title_fingerprint(item.title)

        if u_norm in seen_batch_urls:
            stats["url_dedup_count"] += 1
            continue
        seen_batch_urls.add(u_norm)

        if u_norm in seen_hist_urls or t_fp in seen_hist_fps:
            stats["history_dedup_count"] += 1
            continue

        # 时间窗判断（GitHub 与无时间戳热榜直接放行）
        is_fresh = True
        if item.published_at is not None and item.category != "github":
            age_h = (now - item.published_at).total_seconds() / 3600.0
            if age_h > max_age_hours:
                is_fresh = False

        if is_fresh:
            by_category_fresh[cat].append(item)
        else:
            stats["expired_count"] += 1
            by_category_older[cat].append(item)

    # 若某个板块在 36h 内条目不足卡片目标数的 2 倍，平滑补入近 72h 较新条目防开天窗
    for cat in CATEGORY_ORDER:
        target_min = card_limits.get(cat, 5) * 2
        if len(by_category_fresh[cat]) < target_min and by_category_older[cat]:
            by_category_older[cat].sort(
                key=lambda x: x.published_at or datetime(1970, 1, 1, tzinfo=timezone.utc),
                reverse=True,
            )
            needed = target_min - len(by_category_fresh[cat])
            by_category_fresh[cat].extend(by_category_older[cat][:needed])

    # 2. 按板块跨平台聚簇 + 规则打分
    clustered_by_cat: Dict[str, List[NewsItem]] = {}
    total_clustered = 0
    for cat in CATEGORY_ORDER:
        if cat == "github":
            # GitHub 已按 repo 精确合并，不再做模糊标题合并
            clustered = by_category_fresh[cat]
        else:
            clustered = _cluster_category_items(by_category_fresh[cat], threshold=cluster_threshold)

        for item in clustered:
            item.score = _score_item(item, keywords_cfg, now)
        clustered.sort(key=lambda x: (x.score, x.cluster_size), reverse=True)
        clustered_by_cat[cat] = clustered
        total_clustered += len(clustered)

    stats["clustered_count"] = total_clustered

    # 3. 精选微信卡片（21 条），兼顾信源多样性
    card_by_cat: Dict[str, List[NewsItem]] = {c: [] for c in CATEGORY_ORDER}
    card_items: List[NewsItem] = []

    for cat in CATEGORY_ORDER:
        limit = int(card_limits.get(cat, 5))
        source_counter: Dict[str, int] = {}
        selected: List[NewsItem] = []
        overflow: List[NewsItem] = []

        for item in clustered_by_cat[cat]:
            if len(selected) >= limit:
                break
            if cat != "github" and source_counter.get(item.source, 0) >= max_per_source_card:
                overflow.append(item)
                continue
            selected.append(item)
            source_counter[item.source] = source_counter.get(item.source, 0) + 1

        # 如果因单源限制未凑满，则从顺延列表补足
        if len(selected) < limit and overflow:
            selected.extend(overflow[: limit - len(selected)])

        card_by_cat[cat] = selected
        card_items.extend(selected)

    # 4. 完整榜单页（约 60~80 条，保证各板块均衡展示）
    full_by_cat: Dict[str, List[NewsItem]] = {c: [] for c in CATEGORY_ORDER}
    selected_ids: Set[str] = set()
    full_items: List[NewsItem] = []

    for cat in CATEGORY_ORDER:
        cap = int(full_cat_min.get(cat, 20))
        picks = clustered_by_cat[cat][:cap]
        full_by_cat[cat] = list(picks)
        for it in picks:
            selected_ids.add(it.id)
            full_items.append(it)

    if len(full_items) < full_limit:
        remaining = [
            it
            for cat in CATEGORY_ORDER
            for it in clustered_by_cat[cat]
            if it.id not in selected_ids
        ]
        remaining.sort(key=lambda x: x.score, reverse=True)
        for it in remaining[: full_limit - len(full_items)]:
            full_by_cat[it.category].append(it)
            full_items.append(it)
    elif len(full_items) > full_limit:
        # 优先保留全部微信卡片入选条目，再按得分截断
        card_id_set = {it.id for it in card_items}
        extras = [it for it in full_items if it.id not in card_id_set]
        extras.sort(key=lambda x: x.score, reverse=True)
        keep_ids = card_id_set | {it.id for it in extras[: max(0, full_limit - len(card_id_set))]}
        full_items = [it for it in full_items if it.id in keep_ids]
        for cat in CATEGORY_ORDER:
            full_by_cat[cat] = [it for it in full_by_cat[cat] if it.id in keep_ids]

    stats["card_count"] = len(card_items)
    stats["full_count"] = len(full_items)

    # 5. 非 dry-run 时回写历史记录
    if write_history and card_items:
        save_history(history_path, existing_hist, card_items, keep_days=history_days)

    return {
        "card_items": card_items,
        "card_by_category": card_by_cat,
        "full_items": full_items,
        "full_by_category": full_by_cat,
        "stats": stats,
        "existing_history": existing_hist,
        "history_days": history_days,
    }
