# -*- coding: utf-8 -*-
"""AI 功能开关矩阵（BookForge docs/13 AI-01 ~ AI-14）。

每个能力有三种策略：
  auto   —— 允许自动触发（流水线/构建/任务失败时按需调用；也可手动触发）
  manual —— 仅用户手动点击触发
  off    —— 关闭：接口拒绝、自动钩子跳过、前端置灰

存储在 settings 表的 ai_features（JSON 对象），与 ai_enabled 总开关叠加：
总开关关闭或单本书 ai_disabled=1 时，所有能力都不可用。
"""
from __future__ import annotations

from typing import Any

from .. import db

MODES = ("auto", "manual", "off")
MODE_LABEL = {"auto": "自动 + 手动", "manual": "仅手动", "off": "关闭"}

FEATURES: dict[str, dict[str, Any]] = {
    "plan": {
        "name": "AI-01 方案顾问", "group": "方案与规则", "default": "auto", "job": "ai_plan", "artifact": "plan.ai.json",
        "desc": "规则方案存在不确定点时给出版式/精度/OCR/清理项第二意见（只写建议文件，采纳后才改方案）",
    },
    "rules": {
        "name": "AI-02 文本规则建议", "group": "方案与规则", "default": "manual", "job": "ai_rules", "artifact": "rules.suggested.json",
        "desc": "从书稿抽样归纳 replace / regex / drop 候选规则，服务端全文回放统计命中，逐条勾选采纳",
    },
    "clean": {
        "name": "AI-03 可疑行清洗", "group": "清洗与排版", "default": "manual", "job": "ai_clean", "artifact": "ai-clean.patch.json",
        "desc": "对规则标记的可疑行（乱码混排、广告水印、孤立符号）逐行裁决保留/替换/删除，生成行级补丁，手动应用",
    },
    "join": {
        "name": "AI-08 跨页断段合并", "group": "清洗与排版", "default": "manual", "job": "ai_join", "artifact": "ai-join.patch.json",
        "desc": "识别「上一行没说完、下一行接着写」的断段并合并成一段（仅拼接原文，不改写文字）",
    },
    "formula": {
        "name": "AI-14 公式异常检查", "group": "清洗与排版", "default": "manual", "job": "ai_formula", "artifact": "formula.ai.json",
        "desc": "扫描 $…$ / $$…$$ 公式片段，标出可疑公式并给修复建议（只读报告，不影响编译）",
    },
    "review": {
        "name": "AI-04 质检解读", "group": "质检与诊断", "default": "manual", "job": "ai_review", "artifact": "quality.ai-review.json",
        "desc": "对照原书页与成品文本抽样评审：漏段/错序/乱码残留/页眉页脚残留等，输出只读结论与建议动作",
    },
    "vision": {
        "name": "AI-05 版面视觉审查", "group": "质检与诊断", "default": "manual", "job": "ai_vision", "artifact": "quality.ai-vision.json",
        "desc": "把原书页与成品页渲染成图成对送视觉模型，发现溢出/截断/错位/空白页（deepseek-flash 本身支持看图，视觉模型填同一名称即可）",
    },
    "diagnose": {
        "name": "AI-06 任务失败诊断", "group": "质检与诊断", "default": "auto", "job": "ai_diagnose", "artifact": None,
        "desc": "任务失败后自动读取日志尾部，给出一句话原因、根因归类与可执行建议",
    },
    "meta": {
        "name": "AI-07 元数据与章节目录", "group": "书籍信息", "default": "manual", "job": "ai_meta", "artifact": "toc.ai.json",
        "desc": "从扉页与正文标题抽取书名/作者/出版信息与章节目录树，可一键更新书名",
    },
    "summary": {
        "name": "AI-11 自动摘要与标签", "group": "书籍信息", "default": "auto", "job": "ai_summary", "artifact": "ai-summary.json",
        "desc": "生成一句话简介、3–6 个主题标签与按章摘要，可手工修改标签",
    },
    "qa": {
        "name": "AI-09 书内语义问答", "group": "检索与问答", "default": "manual", "job": "ai_index", "artifact": None,
        "desc": "本地向量索引 + 模型检索问答，回答附可跳转的页码（建索引不花钱，只有提问时调用模型）",
    },
    "search": {
        "name": "AI-10 跨书库语义搜索", "group": "检索与问答", "default": "manual", "job": None, "artifact": None,
        "desc": "书库搜索框按语义找书（本地向量检索，不调用模型）",
    },
    "nlu": {
        "name": "AI-12 自然语言任务提交", "group": "交互", "default": "manual", "job": None, "artifact": None,
        "desc": "工作台用一句话描述任务 → 模型映射为白名单内的任务类型与参数，确认后才提交",
    },
    "templates": {
        "name": "AI-13 版式模板沉淀", "group": "方案与规则", "default": "manual", "job": None, "artifact": None,
        "desc": "把当前文本规则 + 方案清理项存成命名模板，新建书可一键套用（可选让 AI 起名与写说明）",
    },
}

# 允许提交的 AI 任务类型 → 对应的功能键
TASK_FEATURE: dict[str, str] = {
    "plan": "plan",
    "rules": "rules",
    "clean": "clean",
    "review": "review",
    "vision": "vision",
    "meta": "meta",
    "summary": "summary",
    "join": "join",
    "index": "qa",
    "formula": "formula",
}


def defaults() -> dict[str, str]:
    return {k: str(v.get("default") or "manual") for k, v in FEATURES.items()}


def normalize(raw: Any) -> dict[str, str]:
    out = defaults()
    if isinstance(raw, str):
        try:
            import json

            raw = json.loads(raw)
        except Exception:
            raw = {}
    if isinstance(raw, dict):
        for k in FEATURES:
            v = raw.get(k)
            if isinstance(v, bool):
                v = "auto" if v else "off"
            if v in MODES:
                out[k] = v
    return out


def get_features() -> dict[str, str]:
    return normalize(db.get_setting("ai_features", None))


def set_features(body: Any) -> tuple[dict[str, str], list[str]]:
    if not isinstance(body, dict):
        return {}, ["ai_features 必须是对象"]
    cur = get_features()
    errs: list[str] = []
    for k, v in body.items():
        if k not in FEATURES:
            continue
        if v not in MODES:
            errs.append(f"功能 {k} 的策略只能是 {' / '.join(MODES)}")
            continue
        cur[k] = v
    if errs:
        return {}, errs
    db.set_setting("ai_features", cur)
    return cur, []


def mode(key: str, feats: dict[str, str] | None = None) -> str:
    if key not in FEATURES:
        return "off"
    return (feats or get_features()).get(key, "off")


def enabled(key: str, book: dict | None = None, feats: dict[str, str] | None = None) -> bool:
    """功能是否可用（未关闭、且该书未被单独停用）。不检查总开关与 Key。"""
    if mode(key, feats) == "off":
        return False
    if book is not None and int(book.get("ai_disabled") or 0) == 1:
        return False
    return True


def is_auto(key: str, book: dict | None = None, feats: dict[str, str] | None = None) -> bool:
    """是否允许自动触发。"""
    if not enabled(key, book, feats):
        return False
    return mode(key, feats) == "auto"


def catalog(feats: dict[str, str] | None = None) -> list[dict[str, Any]]:
    f = feats or get_features()
    return [
        {"key": k, "name": v["name"], "group": v["group"], "desc": v["desc"], "mode": f.get(k, "off"),
         "default": v["default"], "job": v.get("job"), "artifact": v.get("artifact")}
        for k, v in FEATURES.items()
    ]


def require(key: str, book: dict | None = None) -> None:
    """提交 AI 任务/接口前的开关校验，失败抛带中文说明的 RuntimeError。"""
    if mode(key) == "off":
        raise PermError(f"AI 功能「{FEATURES[key]['name']}」已在 系统设置 → AI 辅助 → 功能开关 中关闭")
    if book is not None and int(book.get("ai_disabled") or 0) == 1:
        raise PermError(f"《{book.get('title') or book.get('slug')}》已单独停用 AI（图书详情 → AI 停用开关），不能使用 AI 功能")


class PermError(Exception):
    pass