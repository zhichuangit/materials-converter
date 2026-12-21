# config 目录

| 文件 | 用途 |
|---|---|
| `book-template.tex` | LaTeX 书籍模板，公式密集首选，由 `21-rebuild-pdf.ps1` 填充书名后编译 |
| `book-template.typ` | Typst 书籍模板，编译快、中文配置简单 |

## MinerU 4.x 配置说明

MinerU 4.x 使用 `config.yaml`（旧版 2.x/3.x 的 `mineru.json` 不再适用），关键项：

```yaml
model:
  source: modelscope        # huggingface / modelscope / local，国内选 modelscope
  small_backend: auto       # auto / onnx / torch
  onnx_device: auto         # auto / cpu / gpu
  vlm:
    engine: auto            # auto / llama-cpp / lmdeploy / vllm / mlx
```

查看当前实际生效的后端与引擎：

```powershell
mineru-kit models show
mineru-kit hardware info --json
```

本项目不硬编码 `config.yaml`，避免与官方默认值冲突；
需要改时先 `mineru-kit models show` 确认路径，再在用户配置目录或项目内放置副本。
所有路径类设置（模型目录）统一由 `env.ps1` 的环境变量指向 E 盘。

## 已验证可用的命令行入口（2026-12 官方文档）

```
mineru-kit parse <in> -o <out.md>            # 默认处理全部页
mineru parse <in> --pages all -o <out.md>    # 另一入口，默认仅前 10 页
mineru-kit parse <in> -o <out.md> --tier advanced
mineru-kit webui
mineru-kit models show
mineru-kit models verify --tier standard
mineru-kit hardware info --json
```

首次安装完成后，请务必执行 `mineru-kit parse --help` 核对一次参数名，
再据此调整 `scripts\10/11` 里的参数（档位参数名以实际 `--help` 为准）。
