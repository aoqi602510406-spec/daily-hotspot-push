"""零 Key 免费英文→中文顺手翻译器（Google gtx 优先 + MyMemory 兜底，失败自动回退原文）。"""

from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List

import requests

from src.models import NewsItem

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
ALPHA_RE = re.compile(r"[a-zA-Z]")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    )
}


def needs_translation(text: str) -> bool:
    """判断文本是否主要为英文且需要翻译。"""
    s = (text or "").strip()
    if len(s) < 4:
        return False
    cjk_count = len(CJK_RE.findall(s))
    alpha_count = len(ALPHA_RE.findall(s))
    if alpha_count < 4:
        return False
    # 若已包含一定比例中文则不重复翻译
    if cjk_count >= 4 and cjk_count / max(1, cjk_count + alpha_count) > 0.15:
        return False
    return True


def _translate_google_gtx(text: str, timeout: int = 6) -> str:
    url = "https://translate.googleapis.com/translate_a/single"
    params = {
        "client": "gtx",
        "sl": "en",
        "tl": "zh-CN",
        "dt": "t",
        "q": text[:450],
    }
    resp = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, list) and data and isinstance(data[0], list):
        parts = [seg[0] for seg in data[0] if isinstance(seg, list) and seg and seg[0]]
        translated = "".join(parts).strip()
        if translated and translated.lower() != text.strip().lower():
            return translated
    return ""


def _translate_mymemory(text: str, timeout: int = 6) -> str:
    url = "https://api.mymemory.translated.net/get"
    params = {"q": text[:400], "langpair": "en|zh-CN"}
    resp = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    if int(data.get("responseStatus", 0)) == 200:
        translated = str((data.get("responseData") or {}).get("translatedText") or "").strip()
        if translated and "MYMEMORY WARNING" not in translated.upper():
            if translated.lower() != text.strip().lower():
                return translated
    return ""


def translate_en_to_zh(text: str, timeout: int = 6, cache: Dict[str, str] | None = None) -> str:
    """将英文短文本翻译为简体中文；超时或限流时返回空字符串以回退原文。"""
    cleaned = (text or "").strip()
    if not needs_translation(cleaned):
        return ""

    if cache is not None and cleaned in cache:
        return cache[cleaned]

    for fn in (_translate_google_gtx, _translate_mymemory):
        try:
            result = fn(cleaned, timeout=timeout)
            if result:
                if cache is not None:
                    cache[cleaned] = result
                return result
        except Exception:
            continue

    if cache is not None:
        cache[cleaned] = ""
    return ""


def translate_items(
    items: List[NewsItem],
    enabled: bool = True,
    timeout: int = 6,
    max_workers: int = 8,
) -> Dict[str, int]:
    """并发翻译英文条目（GitHub 翻译仓库简介，其他板块翻译英文标题与摘要）。"""
    stats = {"attempted": 0, "translated": 0, "failed": 0}
    if not enabled or not items:
        return stats

    cache: Dict[str, str] = {}
    lock = threading.Lock()
    tasks = []

    for item in items:
        # GitHub 仓库名保持 owner/repo 原貌，仅翻译英文简介
        if item.category != "github" and not item.title_zh and needs_translation(item.title):
            tasks.append((item, "title"))
        if not item.summary_zh and needs_translation(item.summary):
            # 仅翻译前 220 字符的摘要
            tasks.append((item, "summary"))

    stats["attempted"] = len(tasks)
    if not tasks:
        return stats

    def _worker(item: NewsItem, field_name: str) -> bool:
        src_text = item.title if field_name == "title" else item.summary[:220]
        with lock:
            if src_text in cache:
                zh = cache[src_text]
            else:
                zh = None
        if zh is None:
            zh = translate_en_to_zh(src_text, timeout=timeout)
            with lock:
                cache[src_text] = zh
        if zh:
            if field_name == "title":
                item.title_zh = zh
            else:
                item.summary_zh = zh
            return True
        return False

    with ThreadPoolExecutor(max_workers=min(max_workers, len(tasks))) as pool:
        futs = [pool.submit(_worker, item, field_name) for item, field_name in tasks]
        for fut in as_completed(futs):
            try:
                if fut.result():
                    stats["translated"] += 1
                else:
                    stats["failed"] += 1
            except Exception:
                stats["failed"] += 1

    return stats
