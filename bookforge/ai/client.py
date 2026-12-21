# -*- coding: utf-8 -*-
"""OpenAI 兼容 Chat Completions 客户端（DeepSeek / 本地 Ollama / vLLM 等）。

对外只暴露 chat_json()：要求模型返回 JSON 对象，负责重试、缓存、预算、审计。
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from typing import Any

import httpx

from . import store
from .store import AiCanceled, AiError


def _sleep(sec: float, cancel: threading.Event | None) -> None:
    end = time.time() + sec
    while time.time() < end:
        if cancel is not None and cancel.is_set():
            raise AiCanceled()
        time.sleep(min(0.2, max(0.0, end - time.time())))


def ensure_ready(cfg: dict | None = None) -> dict:
    c = cfg or store.get_config()
    if not c.get("ai_enabled"):
        raise AiError("尚未启用 AI 辅助：请到 系统设置 → AI 辅助（DeepSeek） 打开总开关并保存")
    if not str(c.get("ai_api_key") or "").strip():
        raise AiError("尚未配置 API Key：请到 系统设置 → AI 辅助（DeepSeek） 填写并保存")
    if not store.chat_endpoint(c.get("ai_base_url") or ""):
        raise AiError("AI 服务地址未填写：请到 系统设置 → AI 辅助（DeepSeek） 填写")
    return c


def extract_json(text: str) -> dict:
    """模型偶尔把 JSON 包在 ```json 代码块里或前后带解释文字，这里做鲁棒提取。"""
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t).strip()
    try:
        obj = json.loads(t)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    i, j = t.find("{"), t.rfind("}")
    if i >= 0 and j > i:
        try:
            obj = json.loads(t[i : j + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    raise AiError(f"AI 返回的内容不是合法 JSON：{t[:160]}")


def chat_json(
    messages: list[dict],
    *,
    task: str,
    prompt_version: str = "v1",
    book_id: str | None = None,
    job_id: str | None = None,
    model: str | None = None,
    max_tokens: int | None = None,
    cfg: dict | None = None,
    cancel: threading.Event | None = None,
    use_cache: bool = True,
    timeout_s: float | None = None,
    json_mode: bool = True,
) -> dict[str, Any]:
    """调用模型并返回解析后的 JSON。返回 {data, cached, model, prompt_tokens, completion_tokens, latency_ms}。"""
    c = ensure_ready(cfg)
    mdl = model or c.get("ai_model") or "deepseek-flash"
    key = store.cache_key(prompt_version, mdl, messages)
    if use_cache:
        hit = store.cache_get(key)
        if hit and isinstance(hit.get("data"), dict):
            return {"data": hit["data"], "cached": True, "model": mdl, "prompt_tokens": 0, "completion_tokens": 0,
                    "latency_ms": 0, "digest": key[:12]}
    store.check_budget(c)
    endpoint = store.chat_endpoint(c.get("ai_base_url") or "")
    payload = {
        "model": mdl,
        "messages": messages,
        "temperature": float(c.get("ai_temperature") or 0.0),
        "max_tokens": int(max_tokens or c.get("ai_max_tokens") or 2048),
        "stream": False,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    headers = {"Authorization": f"Bearer {c['ai_api_key']}", "Content-Type": "application/json"}
    timeout = float(timeout_s or c.get("ai_timeout_s") or 120)
    t0 = time.time()
    last_err = ""
    data: dict | None = None
    usage: dict = {}
    for attempt in range(3):
        if cancel is not None and cancel.is_set():
            raise AiCanceled()
        try:
            with httpx.Client(timeout=timeout) as cli:
                r = cli.post(endpoint, headers=headers, json=payload)
            if r.status_code == 200:
                j = r.json()
                usage = j.get("usage") or {}
                ch = (j.get("choices") or [{}])[0]
                msg = ch.get("message") or {}
                finish = ch.get("finish_reason") or ""
                content = msg.get("content") or ""
                rt = ((usage.get("completion_tokens_details") or {}).get("reasoning_tokens"))
                try:
                    data = extract_json(content)
                    break
                except AiError:
                    # deepseek-flash 等推理模型会先消耗「思考 token」：输出额度不够时 content 为空或被截断。
                    # 自动把 max_tokens 翻倍重试（上限 16384），仍失败再给出可读提示。
                    if attempt < 2 and payload["max_tokens"] < 16384 and (not content.strip() or finish == "length"):
                        payload["max_tokens"] = min(16384, payload["max_tokens"] * 2)
                        last_err = f"模型思考耗尽了输出额度（finish_reason={finish}，reasoning_tokens={rt}），已自动放宽到 {payload['max_tokens']} 重试"
                        _sleep(0.5, cancel)
                        continue
                    if not content.strip():
                        raise AiError(f"AI 没有返回内容（finish_reason={finish}，思考 token={rt}）。可到 系统设置 → AI 辅助 调大「最大输出 token」后重试")
                    raise
            # 错误分类
            detail = ""
            try:
                ej = r.json()
                detail = str((ej.get("error") or {}).get("message") or ej.get("message") or ej)[:300]
            except Exception:
                detail = (r.text or "")[:300]
            if r.status_code in (401, 403):
                raise AiError(f"API Key 无效或无权限（HTTP {r.status_code}）：{detail}")
            if r.status_code == 402:
                raise AiError(f"账户余额不足（HTTP 402）：{detail}")
            if r.status_code == 400:
                raise AiError(f"请求被拒绝（HTTP 400，可能是模型名不对）：{detail}")
            last_err = f"HTTP {r.status_code}：{detail}"
            if r.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                _sleep(1.5 * (attempt + 1) ** 2, cancel)
                continue
            raise AiError(f"AI 服务返回错误（{last_err}）")
        except AiError:
            raise
        except AiCanceled:
            raise
        except (httpx.TimeoutException, httpx.TransportError) as e:
            last_err = f"{type(e).__name__}: {e}"
            if attempt < 2:
                _sleep(1.5 * (attempt + 1) ** 2, cancel)
                continue
            raise AiError(f"无法连接 AI 服务（{endpoint}）：{type(e).__name__}，请检查网络或服务地址")
    if data is None:
        raise AiError(f"AI 调用失败：{last_err[:300]}")
    pt = int(usage.get("prompt_tokens") or 0)
    ct = int(usage.get("completion_tokens") or 0)
    latency = int((time.time() - t0) * 1000)
    cost = store.estimate_cost(pt, ct, c)
    store.cache_put(key, {"data": data, "model": mdl, "prompt_tokens": pt, "completion_tokens": ct, "at": store.now_iso()})
    store.audit_call({
        "ts": store.now_iso(), "day": store.today(), "task": task, "book_id": book_id, "job_id": job_id,
        "model": mdl, "cached": False, "prompt_tokens": pt, "completion_tokens": ct, "latency_ms": latency,
        "cost": cost, "prompt_version": prompt_version, "digest": key[:12],
        "input_digest": hashlib.sha256(json.dumps(messages, ensure_ascii=False).encode("utf-8")).hexdigest()[:16],
    })
    return {"data": data, "cached": False, "model": mdl, "prompt_tokens": pt, "completion_tokens": ct, "latency_ms": latency, "digest": key[:12]}


def test_connection(body: dict | None = None) -> dict:
    """用最小请求测试连通性；body 可带尚未保存的配置（页面「测试连接」）。"""
    cfg = store.get_config()
    if body:
        if str(body.get("ai_api_key") or "").strip():
            cfg["ai_api_key"] = str(body["ai_api_key"]).strip()
        if body.get("ai_base_url"):
            cfg["ai_base_url"] = store.normalize_base_url(str(body["ai_base_url"]))
        if body.get("ai_model"):
            cfg["ai_model"] = str(body["ai_model"]).strip()
        if body.get("ai_timeout_s"):
            try:
                cfg["ai_timeout_s"] = int(body["ai_timeout_s"])
            except Exception:
                pass
    if not str(cfg.get("ai_api_key") or "").strip():
        return {"ok": False, "error": "尚未填写 API Key"}
    if not store.chat_endpoint(cfg.get("ai_base_url") or ""):
        return {"ok": False, "error": "尚未填写服务地址"}
    messages = [
        {"role": "system", "content": "你是连通性测试助手，只输出 JSON。"},
        {"role": "user", "content": "请原样输出这个 JSON：{\"pong\": true, \"model\": \"" + cfg.get("ai_model", "") + "\"}"},
    ]
    try:
        r = chat_json(messages, task="test", prompt_version="test-v1", cfg={**cfg, "ai_enabled": True}, use_cache=False,
                      max_tokens=200, timeout_s=min(float(cfg.get("ai_timeout_s") or 60), 45))
        return {"ok": True, "model": r["model"], "latency_ms": r["latency_ms"], "endpoint": store.chat_endpoint(cfg["ai_base_url"]),
                "reply": r["data"], "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"]}
    except AiError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}