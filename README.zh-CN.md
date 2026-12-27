# md-kb-guard

[English](README.md) · [MIT 许可](LICENSE) · Python 3.10+ · 零第三方依赖 · Windows / macOS / Linux

**专治本地 Markdown 知识库（`docs/`、`AGENTS.md`、Obsidian 笔记库）链接腐烂的轻量守门员。**  
纯 Python 标准库离线运行：检查本地断链与标题锚点、用历史基线“只拦新增不拦旧账”、安全搬家并自动重写全库链接，以及一键安装跨平台 Git `pre-commit` 钩子。

## 它能解决什么痛点？

1. **老文档早就一堆死链，常规检查器直接把提交全卡死** → 用 `baseline` 把历史旧账导出为相对路径基线表，之后检查和提交钩子**只拦截你本次新引入的断链**。
2. **挪一个目录或改个文件名，几十篇笔记里的链接全炸了** → `move` 先预览每处 Markdown diff（并提示普通代码/文本里的路径引用），加 `--apply` 后原子写入、自动复检，**任何一步失败就整批回滚**。
3. **改了某篇文档的标题，引用它的旧页面没改，提交时根本发现不了** → `check --staged` 直接检查 Git 暂存区完整快照（不看工作区脏文件），跨文件断锚也能一眼抓出。

> **和 `lychee` 的区别**：`lychee` 主打在线 HTTP/HTTPS 网页死链扫描；`md-kb-guard` 全程离线不碰外网，专注本地文件、Git 暂存区增量守门、历史债务基线和可回滚搬家。

## 30 秒快速上手（免安装）

直接从源码目录运行（也可以执行 `python -m pip install .` 安装 `md-kb-guard` 命令）：

```sh
# 1. 指定源码路径（PowerShell: $env:PYTHONPATH = (Resolve-Path ./src).Path）
export PYTHONPATH="$PWD/src"
cd /path/to/your/notes

# 2. 零配置直接检查全库本地链接和 #标题锚点
python3 -B -X utf8 -m md_kb_guard check --all

# 3. 把已知旧死链存成可移植基线，后续只拦新增错误
python3 -B -X utf8 -m md_kb_guard baseline
python3 -B -X utf8 -m md_kb_guard check --all --baseline .kb-guard-baseline.tsv

# 可选，只列出本次会阻断提交的新增错误
python3 -B -X utf8 -m md_kb_guard check --all --baseline .kb-guard-baseline.tsv --only-blocking

# 4. 先预览搬家改写，确认无误再 --apply 执行
python3 -B -X utf8 -m md_kb_guard move docs/start.md "guides/入门说明.md"
python3 -B -X utf8 -m md_kb_guard move docs/start.md "guides/入门说明.md" --apply

# 5. 安装 Git pre-commit 提交门禁
python3 -B -X utf8 -m md_kb_guard install-hook --repo .
```

保存检查报告时请另选文件，例如 `--output report.tsv`。如果报告路径与当前默认基线（可由 `baseline_file` 配置）或 `--baseline` 指定的文件相同，`check` 会返回退出码 `2`，保留原文件。

`check --only-blocking` 只列出可编辑区内基线以外的 `dead` 和 `anchor_missing`。省略 `--baseline` 就会显示可编辑区的所有这类错误。该参数可搭配 `--all`、`--files` 或 `--staged`，退出码保持不变。检查通过时 TSV 只保留表头，`--format json` 输出 `[]`。去掉该参数即可查看完整报告，包括警告、只读区和已知错误。

只查几篇文档时，用 `check --files docs/start.md docs/faq.md`。`check` 和 `baseline` 都按当前工作目录解析路径。从上一级运行时应写成 `check --repo notes --files notes/index.md`。显式指定 `--repo` 后，传入配置范围以外的 Markdown 文件会报错。在 Git 仓库内，`--repo DIR` 会定位到所在仓库的根目录，即使传入子目录，`--all` 也可能扫描整个仓库。

排除规则以外的路径中只要有目录或缺失文件，整批就会返回退出码 `2`，保留原报告和基线。已有的非 Markdown 文件和被排除的路径会跳过检查。即便如此，列出的任何输入文件都不能用作输出。为防止误清空基线，`baseline --files` 至少要包含一篇可编辑的 Markdown 文档。

## 给 AI Agent 的快速速查

- **什么时候用**：修改或移动 Markdown 文档后、整理知识库目录前、或提交 Git 前核查 `AGENTS.md` / 文档库是否存在断链或缺失锚点。
- **什么时候别用**：需要探测远程 `http://` / `https://` 网址、网站根路由（如 `/docs/intro`）或双链语法（`[[Note]]`）。
- **调用红线**：搬家必须先跑不带 `--apply` 的预览并核对非 Markdown 文本提示，再执行 `--apply`；严禁篡改基线或跳过检查来骗过门禁。

| 子命令 | 作用 | 常用参数 |
| :--- | :--- | :--- |
| `md-kb-guard init` | 生成极简 `kb-guard.json` | `--dir DIR`, `--force` |
| `md-kb-guard check` | 校验本地链接与 `#锚点` | `--all \| --files ... \| --staged`, `--repo DIR`, `--baseline FILE`, `--only-blocking`, `--format tsv\|json`, `--output FILE`, `--check-code-paths` |
| `md-kb-guard baseline` | 将可编辑区现有报错导出为相对路径 TSV 基线 | `--all \| --files ...`, `--repo DIR`, `--output FILE` |
| `md-kb-guard move` | 预览或执行安全搬家与全库引用改写 | `SRC DST [--apply]`, `--manifest TSV`（仅批量预览）, `--baseline FILE` |
| `md-kb-guard install-hook` | 安装跨平台 Git `pre-commit`（兼容 worktree） | `--repo DIR`, `--config FILE`, `--baseline FILE` |

**退出码契约（方便脚本与 Agent 判定）**：
- `0` — 通过（可编辑区无基线外新增报错）。
- `1` — 拦截（可编辑区发现基线外新增 `dead` 或 `anchor_missing`）。
- `2` — 异常（参数/配置错误、文件读取失败、遇到符号链接/硬链接，或搬家触发回滚）。

## 进阶配置（可选）

不写配置也能直接跑（默认把 `--repo` 或当前目录当作 `editable`）。需要划分只读归档区或忽略目录时，在根目录放 `kb-guard.json` 或传 `--config FILE`（完整字段见 [examples/kb-guard.example.json](examples/kb-guard.example.json)）：

```json
{
  "editable": ["."],
  "readonly": ["archive"],
  "readonly_patterns": ["**/logs/**"],
  "ignored": ["generated"],
  "private_paths": ["personal"],
  "protected_move": ["index.md"],
  "baseline_file": ".kb-guard-baseline.tsv"
}
```

| 分区 / 字段 | 行为说明 |
| :--- | :--- |
| `editable` | 正常检查，新增错误返回退出码 `1`，允许搬家与改写。 |
| `readonly` / `readonly_patterns` | 仅报告问题，**绝不阻断提交，也绝不改写或搬动**。 |
| `ignored` / `private_paths` / `global_exclude` | 扫描与改写时彻底跳过。 |
| `protected_move` / `junction_roots` | 保护核心入口不被误搬，拦截被 Junction/软链指向的目录。 |
| `move_log` | 可选 TSV 日志路径（默认 `null`），开启后记录每次 `--apply` 的搬家轨迹。 |

## 安全护栏与边界

- **原子写入与失败回滚**：`move --apply` 写前核验文件未被并发改动、逐文件原子替换、搬完自动复用基线复检（同步映射改写后的历史链接），写入/复检/写日志任一环节失败立即全量回滚。
- **隐私与链接防护**：拒绝符号链接、Junction、管道等特殊文件及硬链接目标；扫描正文时自动跳过 `.env*`、`*secret*`、`*token*`、`*.pem`、`*.key`、`id_rsa*` 等敏感文件。
- **支持的语法**：单行链接、图片、引用定义、`<file:///...>` 本地文件自动链接、ATX/Setext 标题、重名后缀及常见 HTML `id`/`name` 锚点；自动屏蔽围栏代码块与 HTML 注释。行内代码路径默认忽略，传 `--check-code-paths` 开启提示。
- **Git 钩子兼容**：通过 `git rev-parse --git-path hooks` 定位真实钩子目录，强制写入 LF 与 `0o755` 权限，拒绝覆盖已有不同钩子；探测顺序为 `KB_GUARD_PYTHON` → `md-kb-guard` → `python3` → `python` → `py -3`（自动跳过 WindowsApps 假桩）。

## 运行离线测试

```sh
PYTHONPATH=src python3 -B -X utf8 -m unittest discover -s tests -v
```

所有测试在独立临时仓库内离线运行，不访问网络。
