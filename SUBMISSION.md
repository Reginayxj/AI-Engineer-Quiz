# 素材检索与 CSV 导出

## 本地运行

在分支 `codex/filters-export` 根目录执行以下 PowerShell 命令。使用 Python 3.12 和支持 FTS5 的 SQLite。

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -e '.[dev]'
$env:KEEPSTACK_HOST = "127.0.0.1"
$env:KEEPSTACK_DATA_DIR = "data/launch"
$env:KEEPSTACK_AI_ENABLED = "false"
$env:KEEPSTACK_OCR_ENABLED = "false"
.venv/Scripts/python -m tests.harbor
.venv/Scripts/python -m keepstack
```

Bash 下将 `.venv/Scripts/python` 换成 `.venv/bin/python`，环境变量用 `export NAME=value` 设置。[数据生成器](tests/harbor.py) 创建 214 条素材，遇到已有数据库会停止。再次启动时跳过生成步骤。

## 验收示例

打开 [Library](http://127.0.0.1:8000)，默认账号和密码均为 `admin`。初始显示 213 条可用素材。

1. 搜索 `harbor`，选择 Launch，包含 `approved` 和 `campaign`，排除 `internal`，命中 **207 条**。
2. 再选 `image`，追加排除 `draft`，命中 **205 条**，共 18 页。第 2 页点击 Export CSV，文件包含全部 205 条。切换到 Oldest first 后回到第 1 页，首项从 Harbor 203 变为 Harbor 0。
3. 再排除 `approved`，结果为空，CSV 仅含表头。
4. 清空筛选，搜索 `forest`，将 Forest 306 改名为 Garden 306。旧词命中归零，搜索 `garden` 并导出可见新标题。

## 自动化测试

测试使用临时数据库，无需启动服务。以下结果来自 Windows、Python 3.12.10、SQLite 3.49.1。[CI 记录](https://github.com/Reginayxj/AI-Engineer-Quiz/actions/workflows/ci.yml?query=branch%3Acodex%2Ffilters-export)

```powershell
.venv/Scripts/python -m pytest -q -rs
.venv/Scripts/python -m pip install -e '.[browser]'
.venv/Scripts/python -m playwright install chromium
.venv/Scripts/python -m pytest -q tests/browser_library.py
```

- 常规测试 **51 通过，2 跳过**。安装 `.[ai-local]`，将 `KEEPSTACK_MODEL_DIR` 指向完整的 [CLIP 模型](keepstack/vision.py)，并在 PATH 中提供带英文数据的 Tesseract 后，**53 通过**。[组合测试](tests/test_library.py) 用独立的 Python 规则核对 486 组条件下的分页与导出结果。
- [浏览器测试](tests/browser_library.py) **21 通过**。逐页核对 205 个 UUID 及导出顺序，覆盖乱序响应、翻页重试、下载失败及连续编辑后换行保留。本机使用已安装的 Chrome，设置 `$env:KEEPSTACK_TEST_BROWSER = "chrome"` 可跳过 Chromium 安装。

## 实现与限制

- 列表与导出共用鉴权、[筛选与排序](keepstack/search.py)。只查 active，侧栏显示全库统计。重复传 `tag` 要求全部包含，`exclude_tag` 排除任一。创建时间相同时按 ID 同向排序。编辑与 FTS5 索引更新在同一事务内完成。
- 导出忽略分页。UTF-8 CSV 的 `tags` 为按名称排序的 JSON 数组，无标签为 `[]`。浏览器下载加 BOM，保留字段原文，建议将不可信内容按文本导入。
- 题目要求的关键词流程已完成。语义搜索不支持导出。分页与导出按数据不变验证，无跨请求快照。服务端分块输出，浏览器会缓存整个文件，下载超时为 120 秒。未做异步导出和并发压测。[万条素材基准测试](tests/benchmark.py) 可用 `.venv/Scripts/python -m tests.benchmark` 运行。
