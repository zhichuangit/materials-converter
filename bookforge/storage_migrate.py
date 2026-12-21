"""存储目录迁移的底层操作（独立成模块，便于单元测试与复用）。

安全原则（一次事故换来的）：
- 同盘目录：用原子 rename；rename 失败则本次不动任何东西，回滚已移动的兄弟项后整体报错。
- 跨盘目录：先 copytree/copy2 完整复制到新位置 → 校验文件数/大小一致 → 才删旧文件；
  旧文件删不掉（被占用）只收集 warning，绝不回滚、绝不删新副本（宁可留副本也不丢数据）。
- 输入/输出两个目录整体原子：输出目录迁移失败时，把已迁走的输入目录原路搬回。
"""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path


class StorageMoveError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _norm(p) -> str:
    return os.path.normcase(os.path.abspath(str(p))).rstrip("\\/")


def _is_locked(e: Exception) -> bool:
    return isinstance(e, PermissionError) or getattr(e, "winerror", None) in (32, 33)


def _count_files(p: Path) -> int:
    return sum(len(fs) for _r, _d, fs in os.walk(p))


def _rm_retry(p: Path, tries: int = 3, wait: float = 0.6) -> None:
    for _ in range(tries):
        try:
            if p.is_dir():
                shutil.rmtree(p)
            elif p.exists():
                p.unlink()
            return
        except PermissionError:
            time.sleep(wait)
    raise PermissionError(f"文件正被其他程序占用：{p.name}")


def _move_one(src: Path, dest: Path, warnings: list[str], label: str) -> None:
    try:
        same_dev = os.stat(src).st_dev == os.stat(dest.parent).st_dev
    except Exception:
        same_dev = False
    if same_dev:
        os.rename(src, dest)
        return
    # 跨盘：复制（任何异常都清理目标副本，源保持完整）
    try:
        if src.is_dir():
            shutil.copytree(src, dest, copy_function=shutil.copy2)
        else:
            shutil.copy2(src, dest)
    except Exception:
        try:
            if dest.is_dir():
                shutil.rmtree(dest, ignore_errors=True)
            elif dest.exists():
                dest.unlink(missing_ok=True)
        except Exception:
            pass
        raise
    # 校验新副本完整
    if src.is_dir():
        if _count_files(src) != _count_files(dest):
            shutil.rmtree(dest, ignore_errors=True)
            raise OSError("复制后文件数量不一致")
    else:
        if src.stat().st_size != dest.stat().st_size:
            dest.unlink(missing_ok=True)
            raise OSError("复制后文件大小不一致")
    # 新位置已完整 → 再尝试删旧文件；删不掉只警告、不回滚（绝不丢数据）
    try:
        _rm_retry(src)
    except Exception as e:  # noqa: BLE001
        warnings.append(
            f"旧{label}目录里的「{src.name}」暂时删不掉（可能被其他程序占用）：{e}；新位置已完整，稍后可手动删除旧目录中的这份文件"
        )


def move_tree(old: Path, new: Path, label: str, warnings: list[str]) -> int:
    """把 old 下所有子项（忽略 .gitkeep）搬到 new。返回搬动的子项数。"""
    if _norm(old) == _norm(new):
        return 0
    try:
        if _norm(old.resolve()) == _norm(new.resolve()):
            return 0
    except Exception:
        pass
    src_items = [c for c in old.iterdir() if c.name != ".gitkeep"] if old.exists() else []
    if not src_items:
        new.mkdir(parents=True, exist_ok=True)
        return 0
    conflicts = [c.name for c in src_items if (new / c.name).exists()]
    if conflicts:
        more = "…" if len(conflicts) > 3 else ""
        raise StorageMoveError(
            "TARGET_NOT_EMPTY",
            f"目标{label}目录里已经有同名内容（{', '.join(conflicts[:3])}{more}），"
            f"请换一个空文件夹，或取消勾选「迁移已有文件」后再保存",
        )
    new.mkdir(parents=True, exist_ok=True)
    done: list[tuple[Path, Path]] = []
    for c in src_items:
        dest = new / c.name
        try:
            _move_one(c, dest, warnings, label)
        except Exception as e:  # noqa: BLE001
            # 回滚本次已完成的移动（搬不回的留在新位置并告警，绝不丢数据）
            for s0, d0 in reversed(done):
                try:
                    if d0.exists() and not s0.exists():
                        _move_one(d0, s0, warnings, label)
                    elif d0.exists() and s0.exists():
                        # 跨盘复制成功但旧文件没删掉 → 新旧都在，删掉新副本以恢复原状
                        _rm_retry(d0)
                except Exception as e2:  # noqa: BLE001
                    warnings.append(f"回滚时未能把「{d0.name}」搬回原位：{e2}")
            hint = "。可能是文件正被其他程序打开（比如正在查看成品 PDF），请关闭后重试" if _is_locked(e) else ""
            partial = f"（{len(done)} 项已搬回原处）" if done and not warnings else ""
            raise StorageMoveError("MOVE_FAILED", f"迁移{label}目录失败{partial}：{e}{hint}") from e
        done.append((c, dest))
    return len(done)


def migrate_dirs(
    old_in: Path,
    new_in: Path,
    old_out: Path,
    new_out: Path,
    migrate: bool,
    warnings: list[str],
) -> dict:
    """in/out 一起迁移，保证「要么都换、要么都不换」。返回 {目录: 搬动项数}。"""
    migrated: dict[str, int] = {}
    if not migrate:
        return migrated
    in_changed = _norm(new_in) != _norm(old_in)
    out_changed = _norm(new_out) != _norm(old_out)
    moved_in = False
    try:
        if in_changed:
            migrated["input"] = move_tree(old_in, new_in, "输入", warnings)
            moved_in = True
        if out_changed:
            migrated["output"] = move_tree(old_out, new_out, "输出", warnings)
    except StorageMoveError:
        if moved_in:
            try:
                move_tree(new_in, old_in, "输入", warnings)
            except Exception as e:  # noqa: BLE001
                warnings.append(f"输入目录未能搬回原位：{e}（文件仍在新的输入目录 {new_in}，不会丢）")
                migrated.pop("input", None)
            else:
                try:
                    if new_in.exists() and not any(new_in.iterdir()):
                        new_in.rmdir()  # 回滚后不留空目录
                except Exception:
                    pass
        raise
    return migrated