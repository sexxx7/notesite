# 深七七的世界 · shenqiqi.com

Obsidian 技术笔记发布站。单文件站点（无框架、零依赖），由自研 Python 解析器
把 Obsidian 方言（`==高亮==`、`![[图片|宽度]]`、`[[双链]]`、任务清单等）
渲染为与 Obsidian 阅读视图一致的 HTML。

## 架构

- `index.html` — 完整站点（含全部样式与交互，个性化配置已烘焙为内置状态）
- `content/notes-data.js` — 全部笔记的渲染产物（23 篇，# 开头的私密笔记已被过滤）
- `content/notes-index.js` — 目录索引
- `assets/` — 1022 张 WebP 笔记插图（含固有尺寸）、字体、看板娘、壁纸
- `tools/` — 构建与发布脚本（本地运行）

## 部署与更新

- **线上站点**：https://shenqiqi.com — 腾讯云轻量应用服务器（中国香港）+ nginx，
  Let's Encrypt HTTPS 自动续期；域名 DNSPod 解析，不依赖任何托管平台
- **GitHub 仓库**：本仓库是线上内容的镜像（简历/展示用），
  由 `tools/publish.py` 从构建产物同步推送
- **更新流程**：Obsidian 写完笔记 → 运行 `python tools/publish.py`（加 `push` 同时推 GitHub）
  → 自动重扫笔记库、过滤私密内容、重建站点、增量同步服务器，约 1 分钟后线上生效

## 内容过滤规则（永久生效）

文件名以 `#` 开头的笔记不会进入本仓库与网站。
