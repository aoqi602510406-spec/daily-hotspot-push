"""数据模型定义：NewsItem 与 SourceStatus。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


CATEGORY_META: Dict[str, Dict[str, str]] = {
    "ai": {
        "title": "AI 前沿热点",
        "emoji": "🤖",
        "accent": "#2563EB",
        "bg_soft": "#EFF6FF",
        "desc": "全球大模型、Agent 与前沿研究动态",
    },
    "github": {
        "title": "每日 GitHub 推荐",
        "emoji": "⭐",
        "accent": "#7C3AED",
        "bg_soft": "#F5F3FF",
        "desc": "Trending 飙升榜 & 近 7 天高星开源黑马",
    },
    "world": {
        "title": "国际大新闻",
        "emoji": "🌍",
        "accent": "#0F766E",
        "bg_soft": "#F0FDFA",
        "desc": "全球政经、科技与宏观要闻精选",
    },
    "china": {
        "title": "国内热点要闻",
        "emoji": "🇨🇳",
        "accent": "#DC2626",
        "bg_soft": "#FEF2F2",
        "desc": "主流财经科技媒体与全网综合热榜共振",
    },
}

CATEGORY_ORDER: List[str] = ["ai", "github", "world", "china"]


@dataclass
class NewsItem:
    """统一的资讯条目模型。"""

    id: str
    title: str
    url: str
    source: str
    category: str  # ai | github | world | china
    title_zh: str = ""
    summary: str = ""
    summary_zh: str = ""
    published_at: Optional[datetime] = None
    score: float = 0.0
    cluster_size: int = 1
    related_sources: List[str] = field(default_factory=list)
    source_weight: float = 7.5
    lang: str = "zh"
    extra: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.related_sources and self.source:
            self.related_sources = [self.source]
        if self.published_at is not None and self.published_at.tzinfo is None:
            self.published_at = self.published_at.replace(tzinfo=timezone.utc)

    @property
    def display_title(self) -> str:
        """优先返回中文译文标题（若存在），否则返回原标题。"""
        return (self.title_zh or self.title).strip()

    @property
    def display_summary(self) -> str:
        """优先返回中文摘要（若存在），否则返回原摘要。"""
        return (self.summary_zh or self.summary).strip()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "title_zh": self.title_zh,
            "url": self.url,
            "source": self.source,
            "category": self.category,
            "summary": self.summary,
            "summary_zh": self.summary_zh,
            "published_at": self.published_at.isoformat() if self.published_at else None,
            "score": round(self.score, 2),
            "cluster_size": self.cluster_size,
            "related_sources": self.related_sources,
            "source_weight": self.source_weight,
            "lang": self.lang,
            "extra": self.extra,
        }


@dataclass
class SourceStatus:
    """单个信源的抓取健康状态记录。"""

    name: str
    category: str
    kind: str  # rss | hotlist | github
    ok: bool
    count: int = 0
    elapsed_ms: int = 0
    error: str = ""
    endpoint: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "category": self.category,
            "kind": self.kind,
            "ok": self.ok,
            "count": self.count,
            "elapsed_ms": self.elapsed_ms,
            "error": self.error,
            "endpoint": self.endpoint,
        }
