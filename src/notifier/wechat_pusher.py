"""微信免费推送通道统一封装：PushPlus / WxPusher / 企业微信 Webhook。"""

from __future__ import annotations

import os
from typing import Any, Dict, List

import requests

from src.models import CATEGORY_META, CATEGORY_ORDER, NewsItem


def _push_pushplus(title: str, html_content: str, token: str, timeout: int = 15) -> Dict[str, Any]:
    url = "https://www.pushplus.plus/send"
    payload = {
        "token": token,
        "title": title,
        "content": html_content,
        "template": "html",
    }
    resp = requests.post(url, json=payload, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    ok = int(data.get("code", -1)) == 200
    return {
        "channel": "PushPlus",
        "ok": ok,
        "message": str(data.get("msg") or data),
    }


def _push_wxpusher(
    title: str,
    html_content: str,
    app_token: str,
    uids: List[str],
    full_report_url: str = "",
    timeout: int = 15,
) -> Dict[str, Any]:
    url = "https://wxpusher.zjiecode.com/api/send/message"
    payload: Dict[str, Any] = {
        "appToken": app_token,
        "content": html_content,
        "summary": title[:96],
        "contentType": 2,  # 2 = HTML
        "uids": uids,
    }
    if full_report_url:
        payload["url"] = full_report_url
    resp = requests.post(url, json=payload, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    ok = bool(data.get("success")) or int(data.get("code", -1)) == 1000
    return {
        "channel": "WxPusher",
        "ok": ok,
        "message": str(data.get("msg") or data),
    }


def _push_wxpusher_spt(
    title: str,
    html_content: str,
    spt: str,
    full_report_url: str = "",
    timeout: int = 15,
) -> Dict[str, Any]:
    url = "https://wxpusher.zjiecode.com/api/send/message/simple-push"
    payload: Dict[str, Any] = {
        "spt": spt,
        "content": html_content,
        "summary": title[:96],
        "contentType": 2,  # 2 = HTML
    }
    if full_report_url:
        payload["url"] = full_report_url
    resp = requests.post(url, json=payload, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    ok = bool(data.get("success")) or int(data.get("code", -1)) == 1000
    return {
        "channel": "WxPusher-SPT",
        "ok": ok,
        "message": str(data.get("msg") or data),
    }


def _build_wecom_markdown(
    title: str,
    card_by_category: Dict[str, List[NewsItem]],
    full_report_url: str = "",
) -> str:
    """企业微信机器人不支持复杂 HTML，自动拼装精简 Markdown 卡片（严控 4096 字节以内）。"""
    lines: List[str] = [f"### {title}\n"]
    for cat in CATEGORY_ORDER:
        items = card_by_category.get(cat) or []
        if not items:
            continue
        meta = CATEGORY_META[cat]
        lines.append(f"\n**{meta['emoji']} {meta['title']}**")
        for idx, it in enumerate(items, 1):
            hot = f" 🔥{it.cluster_size}源" if it.cluster_size >= 2 else ""
            gh_extra = ""
            if it.category == "github":
                st = int(it.extra.get("stars_today") or 0)
                if st > 0:
                    gh_extra = f" (+{st}★)"
            lines.append(f"{idx}. [{it.display_title}]({it.url}){gh_extra}{hot} `{it.source}`")

    if full_report_url:
        lines.append(f"\n> [查看今日完整榜单 →]({full_report_url})")

    text = "\n".join(lines)
    # 企业微信 markdown 限制 4096 字节
    while len(text.encode("utf-8")) > 3950 and len(lines) > 4:
        lines.pop(-2 if full_report_url else -1)
        text = "\n".join(lines)
    return text


def _push_wecom(
    title: str,
    card_by_category: Dict[str, List[NewsItem]],
    webhook: str,
    full_report_url: str = "",
    timeout: int = 15,
) -> Dict[str, Any]:
    md = _build_wecom_markdown(title, card_by_category, full_report_url=full_report_url)
    payload = {
        "msgtype": "markdown",
        "markdown": {"content": md},
    }
    resp = requests.post(webhook, json=payload, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    ok = int(data.get("errcode", -1)) == 0
    return {
        "channel": "WeCom",
        "ok": ok,
        "message": str(data.get("errmsg") or data),
    }


def push_all_channels(
    title: str,
    html_content: str,
    card_by_category: Dict[str, List[NewsItem]],
    full_report_url: str = "",
) -> List[Dict[str, Any]]:
    """按环境变量自动检测并推送全部已配置的免费微信通道。"""
    results: List[Dict[str, Any]] = []

    pushplus_token = os.getenv("PUSHPLUS_TOKEN", "").strip()
    wxpusher_spt = os.getenv("WXPUSHER_SPT", "").strip()
    wxpusher_token = os.getenv("WXPUSHER_APP_TOKEN", "").strip()
    wxpusher_uids = [u.strip() for u in os.getenv("WXPUSHER_UID", "").split(",") if u.strip()]
    wecom_webhook = os.getenv("WECOM_WEBHOOK", "").strip()

    if pushplus_token:
        try:
            results.append(_push_pushplus(title, html_content, pushplus_token))
        except Exception as exc:
            results.append({"channel": "PushPlus", "ok": False, "message": f"{type(exc).__name__}: {exc}"})

    if wxpusher_spt:
        try:
            results.append(
                _push_wxpusher_spt(
                    title,
                    html_content,
                    wxpusher_spt,
                    full_report_url=full_report_url,
                )
            )
        except Exception as exc:
            results.append({"channel": "WxPusher-SPT", "ok": False, "message": f"{type(exc).__name__}: {exc}"})

    if wxpusher_token and wxpusher_uids:
        try:
            results.append(
                _push_wxpusher(
                    title,
                    html_content,
                    wxpusher_token,
                    wxpusher_uids,
                    full_report_url=full_report_url,
                )
            )
        except Exception as exc:
            results.append({"channel": "WxPusher", "ok": False, "message": f"{type(exc).__name__}: {exc}"})

    if wecom_webhook:
        try:
            results.append(
                _push_wecom(
                    title,
                    card_by_category,
                    wecom_webhook,
                    full_report_url=full_report_url,
                )
            )
        except Exception as exc:
            results.append({"channel": "WeCom", "ok": False, "message": f"{type(exc).__name__}: {exc}"})

    return results
