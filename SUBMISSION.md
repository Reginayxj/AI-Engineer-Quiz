# 素材检索与 CSV 导出

基于 `Qiyin-Tech/AI-Engineer-Quiz` 的 `3aa137c`，开发分支为 `codex/filters-export`。保留上游及各阶段提交。

## 运行和验证

在仓库根目录使用 Python 3.12 和支持 FTS5 的 SQLite。以下为 PowerShell 命令，无需激活虚拟环境。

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

在 Bash 中将 `.venv/Scripts/python` 换为 `.venv/bin/python`，用 `export KEEPSTACK_DATA_DIR=data/launch` 等方式设置同名环境变量。生成器只运行一次，检测到已有数据库会停止。重新生成时换用空目录。测试自动使用独立临时目录，无需预先 seed。

## 实测

Windows、Python 3.12.10、SQLite 3.49.1 下，完整测试 **39 通过，2 跳过**。本机没有上游可选测试所需的视觉模型和 Tesseract。`node --check web/app.js` 通过。新增接口测试见 [tests/test_library.py](tests/test_library.py)，覆盖鉴权、非法参数、同时间跨页、两种时间顺序、CSV 逐行对照及编辑后重查。

在 Chrome 打开 [本地应用](http://127.0.0.1:8000)，用演示账号 `admin` / `admin` 登录。[生成器](tests/harbor.py) 创建 214 条素材，含 1 条已删除素材。实测步骤如下。

1. 在 Library 搜索 `harbor`，选择 Launch，同时包含 `approved`、`campaign`，排除 `internal`。匹配 207 条，从第 2 页导出得到 207 个不同的 UUID。
2. 继续限定 `image` 并排除 `draft`。匹配 205 条，每页 12 条，共 18 页。默认降序从 Harbor 203 到 Harbor 0。第 2 页下载的 CSV 含全部 205 条，顺序逐条核对通过。改为升序后回到第 1 页，首条为 Harbor 0。
3. 再排除 `approved` 得 0 条，导出仍有表头。清空后搜索 `forest`，将 Forest 306 改名为 Garden 306，匹配数从 1 变为 0，恢复标题后回到 1。

## 实现与限制

- 列表 `GET /api/assets` 和下载 `GET /api/assets/export.csv` 共用登录鉴权、查询条件及排序。重复传 `tag` 表示全部包含，重复传 `exclude_tag` 表示排除任一。仅查 active。沿用 FTS5 前缀搜索，空白不限，纯标点返回空。侧栏统计为全库 active 数。
- `sort=newest|oldest` 同向按创建时间和唯一 ID 排序。列表沿用 `limit`（1–200）和非负 `offset`，非法值返回 422。深分页成本随偏移增长，不保证数据变化时跨请求一致。
- 导出忽略分页，服务端分块发送 UTF-8 CSV。标签按名称排序，`tags` 为 JSON 字符串数组，无标签写 `[]`。字段保留原文，导入表格软件时建议按文本读取。浏览器需要缓存完整文件，未做大规模压力测试。
- 无新增运行依赖。页面和列表、导出接口限定关键词模式，保留内部语义搜索及相似素材功能。题内功能已实现，未做异步导出、跨请求快照或线上部署。
