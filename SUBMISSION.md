# 素材检索与 CSV 导出

基于 `Qiyin-Tech/AI-Engineer-Quiz` 的 `3aa137c`，评审请切换至 [codex/filters-export](https://github.com/Reginayxj/AI-Engineer-Quiz/tree/codex/filters-export)。保留上游和全部开发历史。

## 运行和验证

在分支根目录使用 Python 3.12 和支持 FTS5 的 SQLite。以下为 PowerShell 命令。

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -e '.[dev]'
.venv/Scripts/python -m pytest -q -rs
$env:KEEPSTACK_AI_ENABLED = "false"
$env:KEEPSTACK_OCR_ENABLED = "false"
$env:KEEPSTACK_HOST = "127.0.0.1"
$env:KEEPSTACK_DATA_DIR = "data/launch"
.venv/Scripts/python -m tests.harbor
.venv/Scripts/python -m keepstack
```

Bash 下将 `.venv/Scripts/python` 换为 `.venv/bin/python`，用 `export KEEPSTACK_DATA_DIR=data/launch` 等方式设置同名变量。生成器遇到已有数据库会停止，重复运行应用时跳过生成步骤。自动化测试使用独立临时目录，无需提前 seed。

打开 [本地页面](http://127.0.0.1:8000)，演示账号和密码均为 `admin`。[生成器](tests/harbor.py) 创建 214 条素材，213 条 active，Launch 中有 212 条 active。

1. 在 Library 搜索 `harbor`，选 Launch，包含 `approved` 和 `campaign`，排除 `internal`，匹配 207 条。
2. 再限定 `image` 并额外排除 `draft`，匹配 205 条，每页 12 条，共 18 页。从第 2 页下载仍得全部 205 条。默认降序从 Harbor 203 到 Harbor 0，改升序回到首页，首项为 Harbor 0。
3. 再排除 `approved` 得 0 条，下载仍有表头。清空条件，搜索 `forest`，将 Forest 306 改名为 Garden 306，旧词命中归零，新词命中 1 条。

## 测试及结果

- Windows、Python 3.12.10、SQLite 3.49.1。基础环境 **51 通过，2 跳过**。另在提供 ONNX Runtime 1.32.0、完整本地 CLIP 模型及 Tesseract 5.5.3 英文数据的环境执行同一套测试，**53 通过，0 跳过**。有 FastAPI 启动钩子与 Starlette 测试客户端弃用警告。[GitHub CI](https://github.com/Reginayxj/AI-Engineer-Quiz/actions/runs/49092351083) 已通过 Python 3.10、3.12 及 Chromium 测试。
- [接口和查询测试](tests/test_library.py) 包括登录鉴权、编辑与索引回滚、分页边界和特殊字符。矩阵测试针对 486 种组合，用独立的 Python 规则核对分页 UUID 与 CSV 字段。486 是组合数，计入一个测试实例。
- [浏览器测试](tests/browser_library.py) 单独运行，Chrome 和 Playwright 1.66.0 下 **18 通过**。逐页遍历 18 页，对比全部 205 个 UUID 和升降序下载。另覆盖乱序响应、断网、超时重试、401、500、异常内容、窄屏编辑及标签删除。在同一虚拟环境中运行以下命令，浏览器仅用于测试。

```powershell
.venv/Scripts/python -m pip install -e '.[browser]'
.venv/Scripts/python -m playwright install chromium
.venv/Scripts/python -m pytest -q tests/browser_library.py
```

已有 Chrome 可用 `$env:KEEPSTACK_TEST_BROWSER = "chrome"` 代替安装 Chromium。可选上游测试需安装 `.[ai-local]`，以 `KEEPSTACK_MODEL_DIR` 指向 [vision.py](keepstack/vision.py) 所列完整模型目录，并将带英文识别数据的 Tesseract 加入 PATH。均非主流程依赖。

## 编辑和上传回归

- 仅改标题时只提交标题，保留描述原始换行、空值及保留期限的精确时间。主动清空描述仍可保存。相似素材和嵌入元数据独立加载，失败不阻塞编辑，迟到的响应不会覆盖草稿。
- 筛选文档后上传一份新文档，分别用关闭按钮、点击遮罩和上传完成前关闭三种方式验证。上传结束后列表、侧栏及导出均从 1 条更新至 2 条，原筛选保留。

## 主要取舍与限制

- 列表 `GET /api/assets` 和下载 `GET /api/assets/export.csv` 共用登录鉴权、筛选与排序。重复传 `tag` 要求全部包含，重复传 `exclude_tag` 排除任一。只查 active，侧栏为全库统计。沿用 FTS5 前缀搜索，空白不限，纯标点返回空。页面只提供关键词模式。旧语义列表接口仍可用，带关键词的语义导出返回 422。
- 时间排序使用 `newest` 或 `oldest`，同向按唯一 ID 打破并列。列表 `limit` 为 1–200，`offset` 非负，非法值返回 422。导出忽略分页。标题、描述及标签和全文索引同事务提交，不承诺并发写入时跨请求快照。
- 服务端分块发送 UTF-8 CSV，浏览器下载加 BOM。标签按名称排序，`tags` 是 JSON 字符串数组，无标签写 `[]`。保留字段原文，表格软件中请按文本导入不可信数据。已验证 CSV 解析回读，未在 Excel 手工验收。浏览器缓存完整文件，下载请求超时为 120 秒。
- 运行 `.venv/Scripts/python -m tests.benchmark` 测量内存库 10,000 条素材、8,000 条命中。预热后 5 次中位数，首页 90.8 ms、末页 135.8 ms、生成 CSV 337.5 ms。不含网络、真实上传文件和并发，深分页及排序仍有成本。
- README 要求的关键词流程已完成。未做异步导出、线上部署或大规模并发压测。
