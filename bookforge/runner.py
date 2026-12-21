# -*- coding: utf-8 -*-
"""任务调度：单队列顺序执行（GPU 互斥），子进程可取消。"""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

from . import config, db, recipes
from .adapters import scripts as S
from .ai import client as ai_client
from .ai import features as ai_features
from .ai import fail_diagnose, formula_check, index as ai_index, join_paras, layout_vision, line_cleaner, metadata, plan_advisor
from .ai import quality_review, rules_suggest, summary as ai_summary
from .ai import store as ai_store
from .ai.store import AiCanceled, AiError


def writeback_book(book: dict, allow_replace: bool = True) -> dict | None:
    """按 books.writeback_json 的配置，把成品 PDF 回写到原文件所在文件夹（替换原文件 / 另存新文件）。

    未启用回写返回 None；否则返回结果 dict 并写入 books.writeback_result。
    本函数不抛异常（失败信息写进结果），回写失败不影响任务本身成功。
    """
    raw = book.get("writeback_json")
    if not raw:
        return None
    try:
        wb = json.loads(raw)
    except Exception:
        return None
    if not isinstance(wb, dict) or not wb.get("enabled"):
        return None
    mode = wb.get("mode") or "new"
    note = None
    if mode == "replace" and not allow_replace:
        mode = "new"
        note = "批次任务不覆盖原文件，已另存新文件"
    now = db.now()
    origin = book.get("origin_path")
    out_pdf = config.OUTPUT_DIR / book["slug"] / f"{book['slug']}.pdf"
    res: dict = {"ok": False, "at": now, "mode": mode, "target": None, "error": None}
    if note:
        res["note"] = note
    if not origin:
        res["error"] = "没有记录原文件路径（只有「导入文件夹」的图书支持自动回写）"
    elif not out_pdf.exists():
        res["error"] = "成品 PDF 不存在"
    else:
        origin_p = Path(origin)
        try:
            if mode == "replace":
                target = origin_p
                if not origin_p.exists():
                    raise FileNotFoundError(f"原文件已不存在：{origin_p}")
                # 首次替换前留一份备份，防止误覆盖后无法找回
                backup = config.DATA_DIR / "backups" / book["id"] / origin_p.name
                backup.parent.mkdir(parents=True, exist_ok=True)
                if not backup.exists():
                    shutil.copy2(origin_p, backup)
            else:
                suffix = re.sub(r'[\\/:*?"<>|]+', "_", (wb.get("suffix") or "_数字化").strip()) or "_数字化"
                target = origin_p.with_name(f"{origin_p.stem}{suffix}.pdf")
            if not target.parent.exists():
                raise FileNotFoundError(f"目标文件夹已不存在：{target.parent}")
            tmp = target.with_name(f".{target.name}.bookforge.tmp")
            shutil.copyfile(out_pdf, tmp)
            os.replace(tmp, target)
            res.update(ok=True, target=str(target))
        except Exception as e:  # noqa: BLE001
            res["error"] = f"{type(e).__name__}: {e}"
    try:
        db.run("Update books Set writeback_result=?, updated_at=? Where id=?", (json.dumps(res, ensure_ascii=False), db.now(), book["id"]))
    except Exception:
        pass
    return res


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


class JobManager:
    def __init__(self) -> None:
        self.cancels: dict[str, threading.Event] = {}
        self.lock = threading.Lock()
        self.worker: threading.Thread | None = None
        self.current_job_id: str | None = None
        self._wake = threading.Event()   # 新任务入队 / 恢复队列时唤醒 worker
        self._paused = threading.Event()  # set 表示队列已暂停（正在跑的那条不受影响）

    # ---------- 生命周期 ----------
    def start(self) -> None:
        config.ensure_dirs()
        config.write_mineru_config()
        self._reconcile()
        if db.get_setting("queue_paused", False):
            self._paused.set()
        else:
            self._paused.clear()
        if self.worker is None or not self.worker.is_alive():
            self.worker = threading.Thread(target=self._loop, daemon=True, name="bookforge-worker")
            self.worker.start()
        self._wake.set()

    def _reconcile(self) -> None:
        """服务重启后的状态修复：running → interrupted；queued 保持 queued 由 worker 按 queue_order 重新取。"""
        for j in db.rows("Select id From jobs Where status='running'"):
            db.run("Update jobs Set status='interrupted', error='服务重启中断，可继续或重试' Where id=?", (j["id"],))
        # 老数据可能没有 queue_order：按 created_at 顺序补齐
        for i, j in enumerate(db.rows("Select id From jobs Where status='queued' Order By Coalesce(queue_order, 0), created_at, rowid")):
            db.run("Update jobs Set queue_order=? Where id=?", ((i + 1) * 10, j["id"]))
        # 修复 chunk 状态：运行中被中断的 → failed（可重跑）；done 但产物已不存在的 → pending
        for c in db.rows(
            "Select c.book_id, c.idx, c.status, c.zip_path, b.slug From chunks c Join books b On b.id=c.book_id "
            "Where c.status IN ('running','done','failed')"
        ):
            book_dir = config.OUTPUT_DIR / c["slug"]
            if c["zip_path"]:
                ok = Path(c["zip_path"]).exists()
            else:  # 整本模式（chunk_pages=0）：产物是书目录下的 middle_json.json
                ok = (book_dir / "middle_json.json").exists()
            if c["status"] == "running":
                db.run("Update chunks Set status='pending' Where book_id=? And idx=?", (c["book_id"], c["idx"]))
            elif c["status"] == "done" and not ok:
                db.run("Update chunks Set status='pending' Where book_id=? And idx=?", (c["book_id"], c["idx"]))

    # ---------- 队列控制 ----------
    def is_paused(self) -> bool:
        return self._paused.is_set()

    def set_paused(self, paused: bool) -> bool:
        if paused:
            self._paused.set()
        else:
            self._paused.clear()
            self._wake.set()
        db.set_setting("queue_paused", bool(paused))
        return self.is_paused()

    def clear_queued(self) -> int:
        return db.run("Update jobs Set status='canceled', finished_at=?, error='已从队列清除' Where status='queued'", (db.now(),))

    def move(self, job_id: str, direction: str = "up") -> bool:
        """调整排队顺序：top / up / down / bottom。"""
        j = db.row("Select id, status From jobs Where id=?", (job_id,))
        if not j or j["status"] != "queued":
            return False
        ids = [r["id"] for r in db.rows("Select id From jobs Where status='queued' Order By Coalesce(queue_order, 0) Asc, created_at Asc, rowid Asc")]
        if job_id not in ids:
            return False
        i = ids.index(job_id)
        if direction == "top":
            ids.insert(0, ids.pop(i))
        elif direction == "up" and i > 0:
            ids[i - 1], ids[i] = ids[i], ids[i - 1]
        elif direction == "down" and i < len(ids) - 1:
            ids[i + 1], ids[i] = ids[i], ids[i + 1]
        elif direction == "bottom":
            ids.append(ids.pop(i))
        with db.connect() as con:
            for k, jid in enumerate(ids):
                con.execute("Update jobs Set queue_order=? Where id=?", ((k + 1) * 10, jid))
        self._wake.set()
        return True

    # ---------- 对外 ----------
    def active_job_for_book(self, book_id: str) -> dict | None:
        return db.row(
            "Select * From jobs Where book_id=? And status IN ('queued','running') Order By created_at Desc Limit 1",
            (book_id,),
        )

    def submit(self, book_id: str, jtype: str, params: dict | None = None, batch_id: str | None = None,
               parent_job: str | None = None) -> dict:
        params = dict(params or {})
        # 非 AI 任务：入队即快照最终生效配置（配方 / 自定义），执行期只认快照
        if not jtype.startswith("ai_") and not isinstance(params.get("config"), dict):
            b = db.row("Select * From books Where id=?", (book_id,))
            if b:
                try:
                    cfg, rinfo = recipes.resolve_for_book(b)
                    for k in ("layout", "tier", "ocr_mode"):
                        if params.get(k) in recipes.LAYOUT_OK + recipes.TYPES_OK + recipes.OCR_OK:
                            cfg[k] = params[k]
                    if params.get("chunk_pages") not in (None, ""):
                        try:
                            cfg["chunk_pages"] = max(0, min(1000, int(params["chunk_pages"])))
                        except Exception:
                            pass
                    if params.get("ai_patch"):
                        cfg["ai_patch"] = True
                    params["config"] = cfg
                    params["recipe"] = rinfo
                except Exception:
                    pass
        with self.lock:
            act = self.active_job_for_book(book_id)
            if act and act["id"] != (parent_job or ""):
                raise RuntimeError("这本书已有排队或运行中的任务，请先等待完成或取消")
            jid = _new_id("j")
            now = db.now()
            log_path = config.LOG_DIR / f"{jid}.log"
            m = db.row("Select Coalesce(Max(queue_order), 0) As m From jobs")
            order = int(m["m"] if m else 0) + 10
            db.run(
                "Insert Into jobs(id, book_id, type, status, params_json, progress, log_path, queue_order, created_at, batch_id) "
                "Values(?,?,?,'queued',?,0,?,?,?,?)",
                (jid, book_id, jtype, json.dumps(params, ensure_ascii=False), str(log_path), order, now, batch_id),
            )
            self.cancels[jid] = threading.Event()
        self._wake.set()
        return db.row("Select * From jobs Where id=?", (jid,))  # type: ignore

    def cancel(self, job_id: str) -> bool:
        j = db.row("Select * From jobs Where id=?", (job_id,))
        if not j or j["status"] not in ("queued", "running"):
            return False
        ev = self.cancels.get(job_id)
        if ev:
            ev.set()
        if j["status"] == "queued":
            db.run("Update jobs Set status='canceled', finished_at=? Where id=? And status='queued'", (db.now(), job_id))
        return True

    # ---------- 内部 ----------
    def _update(self, job_id: str, **fields) -> None:
        if not fields:
            return
        keys = ", ".join(f"{k}=?" for k in fields)
        db.run(f"Update jobs Set {keys} Where id=?", (*fields.values(), job_id))

    def _set_progress(self, job_id: str, progress: float, stage: str | None = None, eta: int | None = None) -> None:
        p = round(max(0.0, min(1.0, progress)), 4)
        if stage is not None:
            self._update(job_id, progress=p, stage=stage, eta_seconds=eta)
        else:
            self._update(job_id, progress=p, eta_seconds=eta)

    def _loop(self) -> None:
        while True:
            self._wake.wait(1.0)
            self._wake.clear()
            if self._paused.is_set():
                continue
            nxt = db.row(
                "Select id From jobs Where status='queued' Order By (Case When type Like 'ai_%' "
                "And params_json Not Like '%\"_batch_hook\"%' Then 0 Else 1 End), "
                "Coalesce(queue_order, 0) Asc, created_at Asc, rowid Asc Limit 1"
            )
            if not nxt:
                continue
            jid = nxt["id"]
            try:
                self._run_one(jid)
            except Exception as e:  # noqa: BLE001
                self._update(jid, status="failed", error=f"内部错误：{e}", finished_at=db.now())
            # 跑完立刻看还有没有下一个（不额外等待）
            self._wake.set()

    def _run_one(self, jid: str) -> None:
        j = db.row("Select * From jobs Where id=?", (jid,))
        if not j or j["status"] != "queued":
            return
        cancel = self.cancels.setdefault(jid, threading.Event())
        # 原子抢占：只有仍处于 queued 时才置为 running（避免与「取消排队任务」竞争）
        claimed = db.run(
            "Update jobs Set status='running', started_at=?, progress=0, stage=NULL, error=NULL, eta_seconds=NULL "
            "Where id=? And status='queued'",
            (db.now(), jid),
        )
        if claimed != 1:
            self.cancels.pop(jid, None)
            return
        self.current_job_id = jid
        log_path = Path(j["log_path"])
        book = db.row("Select * From books Where id=?", (j["book_id"],))
        params = json.loads(j["params_json"] or "{}")
        try:
            fn = getattr(self, f"_job_{j['type']}", None)
            if fn is None:
                raise RuntimeError(f"未知任务类型：{j['type']}")
            fn(book, params, jid, log_path, cancel)
            if cancel.is_set():
                raise S.Canceled()
            # 生成了成品 PDF 的任务成功后，若这本书启用了「自动回写」，把成品写回原文件夹（替换 / 另存新文件）
            if j["type"] in ("pipeline", "build"):
                try:
                    bk = db.row("Select * From books Where id=?", (j["book_id"],)) or book
                    wb = writeback_book(bk, allow_replace=not bool(j.get("batch_id")))
                    if wb is not None:
                        msg = (f"[writeback] 已回写（{('替换原文件' if wb.get('mode') == 'replace' else '另存新文件')}）→ {wb.get('target')}"
                               if wb.get("ok") else f"[writeback] 回写失败：{wb.get('error')}")
                        if wb.get("note"):
                            msg += f"（{wb['note']}）"
                        with open(log_path, "a", encoding="utf-8", errors="replace") as lf:
                            lf.write(msg + "\n")
                except Exception as e:  # noqa: BLE001
                    try:
                        with open(log_path, "a", encoding="utf-8", errors="replace") as lf:
                            lf.write(f"[writeback] 回写异常：{e}\n")
                    except Exception:
                        pass
            self._update(jid, status="succeeded", progress=1.0, eta_seconds=0, finished_at=db.now())
        except S.Canceled:
            self._update(jid, status="canceled", finished_at=db.now(), error="已取消")
        except Exception as e:  # noqa: BLE001
            self._update(jid, status="failed", error=str(e)[:4000], finished_at=db.now())
            self._maybe_ai_diagnose(book, j, jid)
        finally:
            self.current_job_id = None
            self.cancels.pop(jid, None)

    def _maybe_ai_diagnose(self, book: dict | None, job: dict, jid: str) -> None:
        """任务失败后：若「AI-06 任务失败诊断」为 auto 且 AI 可用，自动诊断并写入 jobs.ai_diag（失败不影响任务状态）。"""
        try:
            jtype = job.get("type") or ""
            if jtype.startswith("ai_"):
                return
            if not ai_features.is_auto("diagnose", book):
                return
            cfg = ai_store.get_config()
            if not cfg.get("ai_enabled") or not str(cfg.get("ai_api_key") or "").strip():
                return
            fail_diagnose.auto_diagnose(book, jid)
        except Exception:  # noqa: BLE001
            pass

    # ---------- 公共步骤 ----------
    def _paths(self, book: dict) -> tuple[Path, Path, Path]:
        book_dir = config.OUTPUT_DIR / book["slug"]
        book_dir.mkdir(parents=True, exist_ok=True)
        pdf = config.resolve_source(book["source_path"])
        return book_dir, pdf, book_dir / "plan.json"

    def _step_profile(self, book, log_path, cancel, jid):
        book_dir, pdf, plan_path = self._paths(book)
        prof_path = book_dir / "book-profile.json"
        prof = S.profile_book(pdf, prof_path, log_path, cancel=cancel)
        db.run(
            "Update books Set pages=?, page_w_pt=?, page_h_pt=?, kind=?, updated_at=? Where id=?",
            (prof.get("pages"), prof["page_pt"][0], prof["page_pt"][1], prof.get("kind"), db.now(), book["id"]),
        )
        return prof

    def _step_plan(self, book, log_path, cancel, metrics: Path | None = None):
        book_dir, _, plan_path = self._paths(book)
        old_style = {}
        if plan_path.exists():
            try:
                old_plan = json.loads(plan_path.read_text(encoding="utf-8"))
                old_style = {k: old_plan[k] for k in recipes.STYLE_KEYS if k in old_plan}
            except Exception:
                old_style = {}
        plan = S.make_plan(book_dir / "book-profile.json", plan_path, log_path, metrics)
        if old_style:  # 31-plan.py 会整文件重写，把外观配置补回去
            plan.update(old_style)
            plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        return self._apply_default_plan(plan, plan_path)

    @staticmethod
    def _apply_cfg(plan: dict, cfg: dict | None) -> dict:
        """把快照/配方的基参数与外观字段覆盖到 plan 上（内存中）。基参数为空表示沿用方案推荐。"""
        if not isinstance(cfg, dict):
            return plan
        for k in ("layout", "tier", "ocr_mode", "chunk_pages"):
            v = cfg.get(k)
            if v not in (None, ""):
                plan[k] = v
        for k in recipes.STYLE_KEYS:
            if cfg.get(k) is not None:
                plan[k] = cfg[k]
        return plan

    def _apply_default_plan(self, plan: dict, plan_path: Path) -> dict:
        """把「默认配方」套到刚由 31-plan.py 生成的推荐方案上（配方基参数为空 = 跟随推荐）。"""
        r = recipes.default_recipe()
        if not r:
            return plan
        before = json.dumps(plan, ensure_ascii=False, sort_keys=True)
        cfg = r["config"]
        for k in ("layout", "tier", "ocr_mode"):
            if cfg.get(k) and plan.get(k) != cfg[k]:
                plan[k] = cfg[k]
        if cfg.get("chunk_pages") is not None and int(plan.get("chunk_pages") or 0) != int(cfg["chunk_pages"]):
            plan["chunk_pages"] = int(cfg["chunk_pages"])
        for k in recipes.STYLE_KEYS:
            if cfg.get(k) is not None:
                plan[k] = cfg[k]
        if json.dumps(plan, ensure_ascii=False, sort_keys=True) != before:
            plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        return plan

    def _update_chunks_plan(self, book_id: str, pages: int, chunk_pages: int) -> list[dict]:
        if chunk_pages and chunk_pages > 0:
            n = (pages + chunk_pages - 1) // chunk_pages
            layout = [(i, (i - 1) * chunk_pages + 1, min(i * chunk_pages, pages)) for i in range(1, n + 1)]
        else:
            layout = [(1, 1, pages)]
        for idx, a, b in layout:
            cur = db.row("Select status, page_from, page_to From chunks Where book_id=? And idx=?", (book_id, idx))
            if cur is None:
                db.run("Insert Into chunks(book_id, idx, page_from, page_to, status) Values(?,?,?,?, 'pending')", (book_id, idx, a, b))
                continue
            same_range = cur["page_from"] == a and cur["page_to"] == b
            if same_range:
                continue  # 范围没变：保留原状态（done 的可断点续跑）
            # 范围变了：旧 zip 对不上新页码，必须重跑
            db.run(
                "Update chunks Set page_from=?, page_to=?, status='pending', error=NULL, zip_path=NULL, duration_s=NULL "
                "Where book_id=? And idx=?",
                (a, b, book_id, idx),
            )
        db.run("Delete From chunks Where book_id=? And idx>?", (book_id, len(layout)))
        return db.rows("Select * From chunks Where book_id=? Order By idx", (book_id,))

    def _reset_chunks_for_force(self, book, chunk_pages: int) -> None:
        """「重新处理」（force）：作废旧分块产物与 chunk 状态，让解析从头再跑一遍。"""
        book_dir, _, _ = self._paths(book)
        chunk_dir = book_dir / "_chunks"
        if chunk_dir.exists():
            for zp in chunk_dir.glob("chunk-*.zip"):
                try:
                    zp.unlink()
                except OSError:
                    pass
        for tmp in config.TMP_DIR.glob(f"{book['id']}-whole.zip"):
            try:
                tmp.unlink()
            except OSError:
                pass
        db.run("Update chunks Set status='pending', error=NULL, zip_path=NULL, duration_s=NULL Where book_id=?", (book["id"],))

    def _step_parse(self, book, plan, log_path, jid, cancel, only_indices: list[int] | None = None, force: bool = False) -> None:
        book_dir, pdf, _ = self._paths(book)
        pages = int(plan.get("pages") or book.get("pages") or 0)
        chunk_pages = int(plan.get("chunk_pages") or 0)
        tier = plan.get("tier") or "standard"
        ocr = plan.get("ocr_mode") or "auto"
        chunks = self._update_chunks_plan(book["id"], pages, chunk_pages)
        if force:
            self._reset_chunks_for_force(book, chunk_pages)
            chunks = db.rows("Select * From chunks Where book_id=? Order By idx", (book["id"],))
        total_pages = max(1, sum(c["page_to"] - c["page_from"] + 1 for c in chunks))
        done_pages = 0
        t_all = time.time()

        def set_p(frac_in_chunk: float, c: dict) -> None:
            span = c["page_to"] - c["page_from"] + 1
            cur = done_pages + span * frac_in_chunk
            self._set_progress(jid, cur / total_pages, stage="parse", eta=self._eta(cur, total_pages, t_all))

        if chunk_pages <= 0:
            c = chunks[0]
            if c["status"] == "done":
                return
            db.run("Update chunks Set status='running', error=NULL Where book_id=? And idx=1", (book["id"],))
            zip_tmp = config.TMP_DIR / f"{book['id']}-whole.zip"
            if zip_tmp.exists():
                zip_tmp.unlink()
            out_dir = book_dir
            stage_dir = config.TMP_DIR / f"{book['id']}-whole-extract"
            try:
                # 先解压到暂存目录：解析成功后才替换书目录，失败/取消时旧成品与旧解析产物原样保留
                if stage_dir.exists():
                    shutil.rmtree(stage_dir, ignore_errors=True)
                stage_dir.mkdir(parents=True, exist_ok=True)
                S.mineru_parse(pdf, zip_tmp, tier, ocr, None, log_path,
                               on_line=lambda ln: (lambda f: set_p(f if f is not None else 0.02, c))(S.parse_tqdm_fraction(ln)),
                               cancel=cancel, timeout=S.parse_chunk_timeout(pages))
                S.unzip_file(zip_tmp, stage_dir)
                zip_tmp.unlink(missing_ok=True)
                if cancel.is_set():
                    raise S.Canceled()
                out_dir.mkdir(parents=True, exist_ok=True)
                for child in list(out_dir.iterdir()):
                    if child.name in ("_chunks", "_build", "book-profile.json", "plan.json"):
                        continue
                    if child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        child.unlink(missing_ok=True)
                for child in list(stage_dir.iterdir()):
                    shutil.move(str(child), str(out_dir / child.name))
                md_in = out_dir / "markdown.md"
                md_out = out_dir / f"{book['slug']}.md"
                if md_in.exists() and md_in != md_out:
                    md_in.replace(md_out)
                db.run("Update chunks Set status='done', duration_s=? Where book_id=? And idx=1",
                       (round(time.time() - t_all, 1), book["id"]))
                self._set_progress(jid, 1.0, stage="parse", eta=0)
            except S.Canceled:
                db.run("Update chunks Set status='pending' Where book_id=? And idx=1", (book["id"],))
                raise
            except Exception as e:
                db.run("Update chunks Set status='failed', error=? Where book_id=? And idx=1", (str(e)[:500], book["id"]))
                raise
            finally:
                shutil.rmtree(stage_dir, ignore_errors=True)
            return

        chunk_dir = book_dir / "_chunks"
        chunk_dir.mkdir(parents=True, exist_ok=True)
        for c in chunks:
            span = c["page_to"] - c["page_from"] + 1
            zip_path = chunk_dir / f"chunk-{c['idx']:04d}.zip"
            if only_indices and c["idx"] not in only_indices:
                if c["status"] == "done":
                    done_pages += span
                continue
            if zip_path.exists() and c["status"] != "failed":
                db.run("Update chunks Set status='done', zip_path=? Where book_id=? And idx=?", (str(zip_path), book["id"], c["idx"]))
                done_pages += span
                set_p(0.0, c)
                continue
            if cancel.is_set():
                raise S.Canceled()
            db.run("Update chunks Set status='running', error=NULL, zip_path=? Where book_id=? And idx=?", (str(zip_path), book["id"], c["idx"]))
            set_p(0.0, c)
            t0 = time.time()
            try:
                S.mineru_parse(pdf, zip_path, tier, ocr, f"{c['page_from']}-{c['page_to']}", log_path,
                               on_line=lambda ln, cc=c: (lambda f: set_p(f if f is not None else 0.02, cc))(S.parse_tqdm_fraction(ln)),
                               cancel=cancel, timeout=S.parse_chunk_timeout(span))
                db.run("Update chunks Set status='done', duration_s=? Where book_id=? And idx=?",
                       (round(time.time() - t0, 1), book["id"], c["idx"]))
                done_pages += span
                set_p(0.0, c)
            except S.Canceled:
                db.run("Update chunks Set status='pending' Where book_id=? And idx=?", (book["id"], c["idx"]))
                raise
            except Exception as e:
                db.run("Update chunks Set status='failed', error=? Where book_id=? And idx=?", (str(e)[:500], book["id"], c["idx"]))
                raise
        self._set_progress(jid, 1.0, stage="parse", eta=0)

    @staticmethod
    def _eta(done_pages: float, total_pages: int, t_start: float) -> int | None:
        el = time.time() - t_start
        if done_pages <= 0 or el < 3:
            return None
        speed = done_pages / el
        return int(max(0, (total_pages - done_pages) / max(speed, 1e-6)))

    def _step_probe(self, book, plan, log_path, jid, cancel) -> dict:
        book_dir, pdf, plan_path = self._paths(book)
        pages = int(plan.get("pages") or book.get("pages") or 6)
        end = min(6, pages)
        probe_zip = config.TMP_DIR / f"{book['id']}-probe.zip"
        probe_dir = book_dir / "_probe"
        if probe_zip.exists():
            probe_zip.unlink()
        self._set_progress(jid, 0.02, stage="probe")
        S.mineru_parse(pdf, probe_zip, plan.get("tier") or "standard", plan.get("ocr_mode") or "auto",
                       f"1-{end}", log_path,
                       on_line=lambda ln: (lambda f: self._set_progress(jid, 0.05 + 0.8 * (f or 0.02), stage="probe"))(S.parse_tqdm_fraction(ln)),
                       cancel=cancel, timeout=1800)
        if probe_dir.exists():
            shutil.rmtree(probe_dir, ignore_errors=True)
        S.unzip_file(probe_zip, probe_dir)
        probe_zip.unlink(missing_ok=True)
        mid = S.find_middle_json(probe_dir)
        if not mid:
            raise RuntimeError("抽样产物里找不到 middle_json.json")
        pm = book_dir / "probe-metrics.json"
        S.probe_metrics(mid, pm, log_path, cancel=cancel)
        keep_style = {k: plan[k] for k in recipes.STYLE_KEYS if k in plan}
        new_plan = S.make_plan(book_dir / "book-profile.json", plan_path, log_path, metrics_json=pm)
        if keep_style:
            new_plan.update(keep_style)
            plan_path.write_text(json.dumps(new_plan, ensure_ascii=False, indent=2), encoding="utf-8")
        self._set_progress(jid, 1.0, stage="probe")
        return self._apply_default_plan(new_plan, plan_path)

    # ---------- 任务类型 ----------
    def _job_profile(self, book, params, jid, log_path, cancel):
        self._set_progress(jid, 0.1, stage="profile")
        self._step_profile(book, log_path, cancel, jid)
        self._set_progress(jid, 1.0, stage="profile")

    def _job_plan(self, book, params, jid, log_path, cancel):
        self._step_plan(book, log_path, cancel)
        self._maybe_ai_plan(book, log_path, cancel, jid)
        self._set_progress(jid, 1.0, stage="plan")

    def _maybe_ai_plan(self, book, log_path, cancel, jid) -> None:
        """方案生成后：若启用了 AI 且规则方案存在不确定点，自动追加一次「方案 AI 顾问」（只写 plan.ai.json，不改方案）。"""
        try:
            if not ai_features.is_auto("plan", book):
                return
            cfg = ai_store.get_config()
            if not cfg.get("ai_enabled") or not str(cfg.get("ai_api_key") or "").strip():
                return
            book_dir, _, _ = self._paths(book)
            if not (book_dir / "plan.json").exists() or not (book_dir / "book-profile.json").exists():
                return
            prof = json.loads((book_dir / "book-profile.json").read_text(encoding="utf-8"))
            plan = json.loads((book_dir / "plan.json").read_text(encoding="utf-8"))
            if not plan_advisor.needs_advice(prof, plan):
                return
            plan_advisor.run(book, book_dir, log_path, cancel=cancel, job_id=jid)
        except AiCanceled:
            raise S.Canceled()
        except (AiError, Exception) as e:  # noqa: BLE001
            if cancel.is_set():
                raise S.Canceled()
            try:
                with open(log_path, "a", encoding="utf-8") as lf:
                    lf.write(f"[ai] 方案顾问未完成（已跳过，不影响流水线）：{str(e)[:300]}\n")
            except Exception:
                pass

    def _job_ai_plan(self, book, params, jid, log_path, cancel):
        book_dir, _, plan_path = self._paths(book)
        self._set_progress(jid, 0.05, stage="ai_plan")
        if not plan_path.exists():
            if not (book_dir / "book-profile.json").exists():
                self._step_profile(book, log_path, cancel, jid)
            self._step_plan(book, log_path, cancel)
        self._set_progress(jid, 0.2, stage="ai_plan")
        try:
            plan_advisor.run(book, book_dir, log_path, cancel=cancel, job_id=jid)
        except AiCanceled:
            raise S.Canceled()
        self._set_progress(jid, 1.0, stage="ai_plan")

    def _job_ai_rules(self, book, params, jid, log_path, cancel):
        book_dir, _, _ = self._paths(book)
        self._set_progress(jid, 0.1, stage="ai_rules")
        try:
            rules_suggest.run(book, book_dir, log_path, cancel=cancel, job_id=jid, segments=int(params.get("segments") or 18))
        except AiCanceled:
            raise S.Canceled()
        self._set_progress(jid, 1.0, stage="ai_rules")

    # ---------- AI 能力任务（docs/13 P1 / P2） ----------
    @staticmethod
    def _require_feature(key: str, book: dict) -> None:
        try:
            ai_features.require(key, book)
        except ai_features.PermError as e:
            raise RuntimeError(str(e))

    def _job_ai_clean(self, book, params, jid, log_path, cancel):
        self._require_feature("clean", book)
        book_dir, _, _ = self._paths(book)
        self._set_progress(jid, 0.05, stage="ai_clean")
        try:
            line_cleaner.run(book, book_dir, log_path, cancel=cancel, job_id=jid, max_lines=params.get("max_lines"),
                             progress=lambda f: self._set_progress(jid, 0.05 + 0.9 * f, stage="ai_clean"))
        except AiCanceled:
            raise S.Canceled()
        self._set_progress(jid, 1.0, stage="ai_clean")

    def _job_ai_join(self, book, params, jid, log_path, cancel):
        self._require_feature("join", book)
        book_dir, _, _ = self._paths(book)
        self._set_progress(jid, 0.05, stage="ai_join")
        try:
            join_paras.run(book, book_dir, log_path, cancel=cancel, job_id=jid, max_candidates=params.get("max_candidates"),
                           progress=lambda f: self._set_progress(jid, 0.05 + 0.9 * f, stage="ai_join"))
        except AiCanceled:
            raise S.Canceled()
        self._set_progress(jid, 1.0, stage="ai_join")

    def _job_ai_review(self, book, params, jid, log_path, cancel):
        self._require_feature("review", book)
        book_dir, _, _ = self._paths(book)
        self._set_progress(jid, 0.1, stage="ai_review")
        try:
            quality_review.run(book, book_dir, log_path, cancel=cancel, job_id=jid, pages=int(params.get("pages") or 12))
        except AiCanceled:
            raise S.Canceled()
        self._set_progress(jid, 1.0, stage="ai_review")

    def _job_ai_vision(self, book, params, jid, log_path, cancel):
        self._require_feature("vision", book)
        book_dir, _, _ = self._paths(book)
        self._set_progress(jid, 0.1, stage="ai_vision")
        try:
            layout_vision.run(book, book_dir, log_path, cancel=cancel, job_id=jid, pairs_n=int(params.get("pages") or 8))
        except AiCanceled:
            raise S.Canceled()
        self._set_progress(jid, 1.0, stage="ai_vision")

    def _job_ai_meta(self, book, params, jid, log_path, cancel):
        self._require_feature("meta", book)
        book_dir, _, _ = self._paths(book)
        self._set_progress(jid, 0.1, stage="ai_meta")
        try:
            metadata.run(book, book_dir, log_path, cancel=cancel, job_id=jid)
        except AiCanceled:
            raise S.Canceled()
        self._set_progress(jid, 1.0, stage="ai_meta")

    def _job_ai_summary(self, book, params, jid, log_path, cancel):
        self._require_feature("summary", book)
        book_dir, _, _ = self._paths(book)
        self._set_progress(jid, 0.1, stage="ai_summary")
        try:
            ai_summary.run(book, book_dir, log_path, cancel=cancel, job_id=jid, force=True if params.get("force") is not None else False)
        except AiCanceled:
            raise S.Canceled()
        self._set_progress(jid, 1.0, stage="ai_summary")

    def _job_ai_index(self, book, params, jid, log_path, cancel):
        self._require_feature("qa", book)
        book_dir, _, _ = self._paths(book)
        self._set_progress(jid, 0.05, stage="ai_index")
        ai_index.build_index(book, book_dir, log_path=log_path, cancel=cancel, job_id=jid,
                             progress=lambda f: self._set_progress(jid, 0.05 + 0.9 * f, stage="ai_index"))
        self._set_progress(jid, 1.0, stage="ai_index")

    def _job_ai_formula(self, book, params, jid, log_path, cancel):
        self._require_feature("formula", book)
        book_dir, _, _ = self._paths(book)
        self._set_progress(jid, 0.1, stage="ai_formula")
        try:
            formula_check.run(book, book_dir, log_path, cancel=cancel, job_id=jid, max_candidates=params.get("max_candidates"))
        except AiCanceled:
            raise S.Canceled()
        self._set_progress(jid, 1.0, stage="ai_formula")

    def _job_ai_diagnose(self, book, params, jid, log_path, cancel):
        self._require_feature("diagnose", book)
        target = db.row("Select * From jobs Where id=?", (params.get("job_id") or "",))
        if not target:
            raise RuntimeError("找不到要诊断的任务")
        if target.get("status") != "failed":
            raise RuntimeError("只有失败的任务可以诊断")
        self._set_progress(jid, 0.2, stage="ai_diagnose")
        try:
            fail_diagnose.run(book, target, log_path, cancel=cancel, manual_job_id=jid)
        except AiCanceled:
            raise S.Canceled()
        self._set_progress(jid, 1.0, stage="ai_diagnose")

    def _post_build_ai(self, book: dict, log_path: Path, cancel: threading.Event, jid: str) -> None:
        """构建成功后的自动 AI 钩子：摘要标签（summary=auto）、本地向量索引（qa/search=auto）。

        单书任务：同步内联执行（跑完任务即完成）；批次任务：改为往同一批次追加低优先级子任务（_batch_hook），
        不阻塞批内下一本书，也不会插到其他排队任务前面。
        """
        try:
            jrow = db.row("Select batch_id From jobs Where id=?", (jid,)) or {}
            batch_id = jrow.get("batch_id")
            if batch_id:
                try:
                    if ai_features.is_auto("summary", book):
                        self.submit(book["id"], "ai_summary", {"_batch_hook": True}, batch_id=batch_id, parent_job=jid)
                    if ai_features.is_auto("qa", book) or ai_features.is_auto("search", book):
                        self.submit(book["id"], "ai_index", {"_batch_hook": True}, batch_id=batch_id, parent_job=jid)
                except Exception as e:  # noqa: BLE001
                    with open(log_path, "a", encoding="utf-8") as lf:
                        lf.write(f"[ai] 批次 AI 钩子入队失败（已跳过）：{str(e)[:200]}\n")
                return
            book_dir, _, _ = self._paths(book)
            if cancel.is_set():
                return
            if ai_features.is_auto("summary", book):
                try:
                    ai_summary.run(book, book_dir, log_path=log_path, cancel=cancel, job_id=jid)
                except AiCanceled:
                    raise S.Canceled()
                except Exception as e:  # noqa: BLE001
                    with open(log_path, "a", encoding="utf-8") as lf:
                        lf.write(f"[ai] 自动摘要未完成（已跳过）：{str(e)[:200]}\n")
            if ai_features.is_auto("qa", book) or ai_features.is_auto("search", book):
                try:
                    ai_index.build_index(book, book_dir, log_path=log_path, cancel=cancel, job_id=jid)
                except AiCanceled:
                    raise S.Canceled()
                except Exception as e:  # noqa: BLE001
                    with open(log_path, "a", encoding="utf-8") as lf:
                        lf.write(f"[ai] 向量索引未完成（已跳过）：{str(e)[:200]}\n")
        except S.Canceled:
            raise

    def _job_probe(self, book, params, jid, log_path, cancel):
        book_dir, _, plan_path = self._paths(book)
        if not plan_path.exists():
            self._step_profile(book, log_path, cancel, jid)
            self._step_plan(book, log_path, cancel)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        self._step_probe(book, plan, log_path, jid, cancel)

    def _job_parse(self, book, params, jid, log_path, cancel):
        book_dir, _, plan_path = self._paths(book)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        cfg = params.get("config") if isinstance(params.get("config"), dict) else None
        if cfg:
            plan = self._apply_cfg(plan, cfg)
        # 允许本次运行临时覆盖参数（不落盘），方便前端改了下拉框直接点「仅解析」
        for k in ("tier", "ocr_mode"):
            if params.get(k):
                plan[k] = params[k]
        if params.get("chunk_pages") not in (None, ""):
            try:
                plan["chunk_pages"] = int(params["chunk_pages"])
            except Exception:
                pass
        self._step_parse(book, plan, log_path, jid, cancel, only_indices=params.get("chunk_indices"),
                         force=bool(params.get("force")))

    def _job_merge(self, book, params, jid, log_path, cancel):
        book_dir, _, plan_path = self._paths(book)
        plan = json.loads(plan_path.read_text(encoding="utf-8")) if plan_path.exists() else {}
        if int(plan.get("chunk_pages") or 0) <= 0:
            raise RuntimeError("当前方案是整本解析（chunk_pages=0），解析产物已在书目录里，无需再合并。")
        self._set_progress(jid, 0.05, stage="merge")
        S.merge_chunks(book["slug"], log_path, cancel=cancel)
        self._set_progress(jid, 1.0, stage="merge")

    def _job_build(self, book, params, jid, log_path, cancel):
        book_dir, _, plan_path = self._paths(book)
        plan = json.loads(plan_path.read_text(encoding="utf-8")) if plan_path.exists() else {}
        cfg = params.get("config") if isinstance(params.get("config"), dict) else None
        if cfg:
            plan = self._apply_cfg(plan, cfg)
        layout = params.get("layout") or plan.get("layout") or "preserve"
        self._set_progress(jid, 0.1, stage="build")
        S.build(book_dir, plan, book["slug"], book.get("title") or book["slug"], layout, log_path, cancel=cancel,
                use_ai_patch=bool(params.get("ai_patch") or (cfg or {}).get("ai_patch")),
                src_pdf=str(config.resolve_source(book["source_path"])), rules=(cfg.get("rules") if cfg else None))
        self._set_progress(jid, 0.95, stage="build")
        self._post_build_ai(book, log_path, cancel, jid)
        self._set_progress(jid, 1.0, stage="build")

    def _job_quality(self, book, params, jid, log_path, cancel):
        book_dir, _, _ = self._paths(book)
        self._set_progress(jid, 0.2, stage="quality")
        S.quality_check(book_dir, log_path, cancel=cancel)
        self._set_progress(jid, 1.0, stage="quality")

    def _job_pipeline(self, book, params, jid, log_path, cancel):
        """一条龙：体检 → 方案 → (probe) → 解析 → (合并) → 构建 → 质检。"""
        book_dir, _, plan_path = self._paths(book)
        self._set_progress(jid, 0.01, stage="profile")
        self._step_profile(book, log_path, cancel, jid)
        self._set_progress(jid, 0.03, stage="plan")
        had_plan = plan_path.exists()
        if had_plan:
            # 已有方案（可能是用户手工改过的）：保留，不重新推荐覆盖
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
        else:
            plan = self._step_plan(book, log_path, cancel)
        cfg = params.get("config") if isinstance(params.get("config"), dict) else None
        if cfg:
            # 入队快照：本次执行只认快照，除首次定稿外不回写 plan.json
            plan = self._apply_cfg(plan, cfg)
            if not had_plan:
                plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            dirty = False
            if params.get("layout") in ("preserve", "reflow") and plan.get("layout") != params["layout"]:
                plan["layout"] = params["layout"]
                dirty = True
            for k in ("tier", "ocr_mode"):
                if params.get(k) in ("flash", "basic", "standard", "advanced", "auto", "txt", "ocr") and plan.get(k) != params[k]:
                    plan[k] = params[k]
                    dirty = True
            if params.get("chunk_pages") not in (None, ""):
                try:
                    cp = int(params["chunk_pages"])
                    if cp != int(plan.get("chunk_pages") or 0):
                        plan["chunk_pages"] = cp
                        dirty = True
                except Exception:
                    pass
            if dirty:
                plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        self._maybe_ai_plan(book, log_path, cancel, jid)
        overrides = {k: plan.get(k) for k in ("layout", "tier", "ocr_mode", "chunk_pages")}
        if params.get("plan_only"):
            self._set_progress(jid, 1.0, stage="plan")
            return
        if params.get("probe"):
            self._set_progress(jid, 0.04, stage="probe")
            plan = self._step_probe(book, plan, log_path, jid, cancel)
            # probe 会用真实指标重跑 31-plan.py；把用户选定/传入的覆盖项再套回去
            plan.update({k: v for k, v in overrides.items() if v is not None})
            plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
            self._set_progress(jid, 0.05, stage="plan")
        if not params.get("skip_parse"):
            self._set_progress(jid, 0.05, stage="parse")
            # parse 内部会从 0..1 汇报；这里把整体进度映射到 0.05..0.80
            force = bool(params.get("force"))
            if force:
                with open(log_path, "a", encoding="utf-8") as lf:
                    lf.write("[pipeline] 重新处理（force）：作废旧分块与合并产物，从解析开始全流程重跑\n")
            self._step_parse_mapped(book, plan, log_path, jid, cancel, 0.05, 0.80, force=force)
            if int(plan.get("chunk_pages") or 0) > 0:
                self._set_progress(jid, 0.82, stage="merge")
                S.merge_chunks(book["slug"], log_path, cancel=cancel)
        self._set_progress(jid, 0.86, stage="build")
        layout = plan.get("layout") or "preserve"
        S.build(book_dir, plan, book["slug"], book.get("title") or book["slug"], layout, log_path, cancel=cancel,
                use_ai_patch=bool(params.get("ai_patch") or (cfg or {}).get("ai_patch")),
                src_pdf=str(config.resolve_source(book["source_path"])), rules=(cfg.get("rules") if cfg else None))
        self._set_progress(jid, 0.97, stage="quality")
        S.quality_check(book_dir, log_path, cancel=cancel)
        self._post_build_ai(book, log_path, cancel, jid)
        self._set_progress(jid, 1.0, stage="quality")

    def _step_parse_mapped(self, book, plan, log_path, jid, cancel, lo: float, hi: float, force: bool = False) -> None:
        """复用 _step_parse，但把 0..1 进度线性映射到 [lo, hi]。"""
        orig = self._set_progress

        def mapped(job_id: str, progress: float, stage: str | None = None, eta: int | None = None) -> None:
            orig(jid, lo + (hi - lo) * progress, stage=stage or "parse", eta=eta)

        self._set_progress = mapped  # type: ignore[method-assign]
        try:
            self._step_parse(book, plan, log_path, jid, cancel, force=force)
        finally:
            self._set_progress = orig  # type: ignore[method-assign]


manager = JobManager()