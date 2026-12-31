"""零 Key 免费英文→中文多引擎批量翻译器（Google 批量 / Bing Web 批量 / Google gtx / MyMemory 兜底）。"""

from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Tuple
from urllib.parse import urlparse

import requests

from src.models import NewsItem

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
ALPHA_RE = re.compile(r"[a-zA-Z]")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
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


def _clean_single_line(text: str, max_len: int = 400) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())[:max_len]


def _is_valid_zh(src: str, dst: str) -> bool:
    d = (dst or "").strip()
    if not d:
        return False
    if d.lower() == (src or "").strip().lower():
        return False
    if "MYMEMORY WARNING" in d.upper():
        return False
    return True


def _parse_google_t_response(data: Any, expected: int) -> List[str]:
    if not isinstance(data, list) or len(data) != expected:
        return []
    out: List[str] = []
    for item in data:
        if isinstance(item, str):
            out.append(item.strip())
        elif isinstance(item, list) and item and isinstance(item[0], str):
            out.append(item[0].strip())
        else:
            out.append("")
    return out


def _translate_google_t_batch(
    texts: List[str],
    endpoint: str,
    timeout: int = 10,
    batch_size: int = 12,
) -> Tuple[Dict[str, str], str]:
    """Google translate_a/t 原生数组批量翻译，64 条只需 ~6 次请求，大幅降低限流概率。"""
    results: Dict[str, str] = {}
    last_err = ""
    session = requests.Session()
    session.headers.update(HEADERS)

    for idx in range(0, len(texts), batch_size):
        chunk = texts[idx : idx + batch_size]
        cleaned_chunk = [_clean_single_line(t, 450) for t in chunk]
        try:
            resp = session.post(
                endpoint,
                params={"client": "dict-chrome-ex", "sl": "en", "tl": "zh-CN"},
                data=[("q", t) for t in cleaned_chunk],
                timeout=timeout,
            )
            resp.raise_for_status()
            parsed = _parse_google_t_response(resp.json(), len(chunk))
            if not parsed:
                last_err = "unexpected json shape"
                break
            for orig, src_c, zh in zip(chunk, cleaned_chunk, parsed):
                if _is_valid_zh(src_c, zh):
                    results[orig] = zh
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {str(exc)[:80]}"
            break
        if idx + batch_size < len(texts):
            time.sleep(0.2)

    return results, last_err


class _BingWebBatchTranslator:
    """Microsoft Bing Web 官方免费翻译（Azure/GitHub Actions 同云网络，抗 Google 429 限流）。"""

    def __init__(self, timeout: int = 10) -> None:
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.origin = "https://www.bing.com"
        self.ig = ""
        self.iid_base = "translator.5028"
        self.key = ""
        self.token = ""
        self.req_seq = 0
        self._ready = False

    def _init_session(self) -> Tuple[bool, str]:
        if self._ready:
            return True, ""
        try:
            resp = self.session.get("https://www.bing.com/translator", timeout=self.timeout)
            resp.raise_for_status()
            parsed = urlparse(resp.url)
            if parsed.scheme and parsed.netloc:
                self.origin = f"{parsed.scheme}://{parsed.netloc}"

            ig_m = re.search(r'IG:"([^"]+)"', resp.text)
            iid_m = re.search(r'data-iid="([^"]+)"', resp.text)
            abuse_m = re.search(r'params_AbusePreventionHelper\s*=\s*\[(\d+),"([^"]+)"', resp.text)
            if not (ig_m and abuse_m):
                return False, "failed to extract Bing translator token"

            self.ig = ig_m.group(1)
            if iid_m:
                self.iid_base = iid_m.group(1)
            self.key = abuse_m.group(1)
            self.token = abuse_m.group(2)
            self._ready = True
            return True, ""
        except Exception as exc:
            return False, f"{type(exc).__name__}: {str(exc)[:80]}"

    def _post_text(self, text: str) -> Tuple[str, str]:
        self.req_seq += 1
        url = f"{self.origin}/ttranslatev3?isVertical=1&&IG={self.ig}&IID={self.iid_base}.{self.req_seq}"
        resp = self.session.post(
            url,
            data={
                "fromLang": "en",
                "to": "zh-Hans",
                "text": text,
                "token": self.token,
                "key": self.key,
                "tryFetchingGenderDebiasedTranslations": "true",
            },
            headers={"Referer": f"{self.origin}/translator"},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list) and data and isinstance(data[0], dict):
            translations = data[0].get("translations") or []
            if translations and isinstance(translations[0], dict):
                return str(translations[0].get("text") or ""), ""
        return "", f"unexpected bing response: {str(data)[:80]}"

    def translate_batch(self, texts: List[str], max_items: int = 8, max_chars: int = 820) -> Tuple[Dict[str, str], str]:
        ok, err = self._init_session()
        if not ok:
            return {}, err

        results: Dict[str, str] = {}
        last_err = ""

        # 按字符数（<=820，严格低于 Bing 1000 字符上限）与条数切批
        batches: List[List[Tuple[str, str]]] = []
        cur: List[Tuple[str, str]] = []
        cur_len = 0
        for orig in texts:
            cleaned = _clean_single_line(orig, 400)
            add_len = len(cleaned) + (1 if cur else 0)
            if cur and (len(cur) >= max_items or cur_len + add_len > max_chars):
                batches.append(cur)
                cur = []
                cur_len = 0
            cur.append((orig, cleaned))
            cur_len += len(cleaned) + 1
        if cur:
            batches.append(cur)

        for b_idx, batch in enumerate(batches):
            joined = "\n".join(c for _, c in batch)
            try:
                translated_text, post_err = self._post_text(joined)
                if post_err:
                    last_err = post_err
                    break
                lines = [ln.strip() for ln in translated_text.splitlines() if ln.strip()]
                if len(lines) == len(batch):
                    for (orig, cleaned), zh in zip(batch, lines):
                        if _is_valid_zh(cleaned, zh):
                            results[orig] = zh
                else:
                    # 若整批换行数不一致，逐条回退（仅该小批）
                    for orig, cleaned in batch:
                        zh_one, err_one = self._post_text(cleaned)
                        if err_one:
                            last_err = err_one
                            break
                        if _is_valid_zh(cleaned, zh_one):
                            results[orig] = zh_one.strip()
                        time.sleep(0.1)
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {str(exc)[:80]}"
                break
            if b_idx + 1 < len(batches):
                time.sleep(0.25)

        return results, last_err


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
        if _is_valid_zh(text, translated):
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
        if _is_valid_zh(text, translated):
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
    timeout: int = 8,
    max_workers: int = 4,
    priority_ids: set[str] | None = None,
) -> Dict[str, Any]:
    """多引擎批量并发翻译英文条目（优先保障微信卡片条目，GitHub 仅译仓库简介）。"""
    stats: Dict[str, Any] = {
        "attempted": 0,
        "translated": 0,
        "failed": 0,
        "engines": {},
        "errors": [],
    }
    if not enabled or not items:
        return stats

    # 优先将微信卡片条目排在前面，确保卡片条目第一时间翻译完成
    ordered_items = list(items)
    if priority_ids:
        ordered_items.sort(key=lambda it: 0 if it.id in priority_ids else 1)

    tasks: List[Tuple[NewsItem, str, str]] = []
    unique_texts: List[str] = []
    seen_texts = set()

    for item in ordered_items:
        # GitHub 仓库名保持 owner/repo 原貌，仅翻译英文简介
        if item.category != "github" and not item.title_zh and needs_translation(item.title):
            src = item.title
            tasks.append((item, "title", src))
            if src not in seen_texts:
                seen_texts.add(src)
                unique_texts.append(src)
        if not item.summary_zh and needs_translation(item.summary):
            src = item.summary[:220]
            tasks.append((item, "summary", src))
            if src not in seen_texts:
                seen_texts.add(src)
                unique_texts.append(src)

    stats["attempted"] = len(tasks)
    if not tasks:
        return stats

    cache: Dict[str, str] = {}
    engine_hits: Dict[str, int] = {}
    errors: List[str] = []

    def _run_batch_engine(name: str, fn) -> None:
        pending = [t for t in unique_texts if t not in cache]
        if not pending:
            return
        res, err = fn(pending)
        if res:
            cache.update(res)
            engine_hits[name] = engine_hits.get(name, 0) + len(res)
        if err:
            errors.append(f"{name}: {err}")

    # 1. Google clients5 批量（1-to-1 JSON 数组，最快最准）
    _run_batch_engine(
        "google_clients5",
        lambda pending: _translate_google_t_batch(
            pending,
            "https://clients5.google.com/translate_a/t",
            timeout=max(timeout, 8),
            batch_size=12,
        ),
    )

    # 2. Microsoft Bing Web 批量（与 Google 独立网络/配额，GitHub Actions Azure 节点直连稳定）
    _run_batch_engine(
        "bing_web",
        lambda pending: _BingWebBatchTranslator(timeout=max(timeout, 10)).translate_batch(
            pending,
            max_items=8,
            max_chars=820,
        ),
    )

    # 3. Google translate.googleapis.com/translate_a/t 批量兜底
    _run_batch_engine(
        "google_api_t",
        lambda pending: _translate_google_t_batch(
            pending,
            "https://translate.googleapis.com/translate_a/t",
            timeout=max(timeout, 8),
            batch_size=10,
        ),
    )

    # 4. 少量漏网条目走单条兜底（Google gtx + MyMemory，低并发防触发限流）
    remaining = [t for t in unique_texts if t not in cache]
    if remaining:
        lock = threading.Lock()
        single_hits = 0

        def _fallback_one(src_text: str) -> None:
            nonlocal single_hits
            zh = translate_en_to_zh(src_text, timeout=timeout)
            if zh:
                with lock:
                    cache[src_text] = zh
                    single_hits += 1

        with ThreadPoolExecutor(max_workers=min(max_workers, len(remaining))) as pool:
            futs = [pool.submit(_fallback_one, t) for t in remaining]
            for fut in as_completed(futs):
                try:
                    fut.result()
                except Exception:
                    pass
        if single_hits:
            engine_hits["single_fallback"] = single_hits

    # 回填结果到条目
    for item, field_name, src_text in tasks:
        zh = cache.get(src_text, "")
        if zh:
            if field_name == "title":
                item.title_zh = zh
            else:
                item.summary_zh = zh
            stats["translated"] += 1
        else:
            stats["failed"] += 1

    stats["engines"] = engine_hits
    stats["errors"] = errors[:6]
    return stats
