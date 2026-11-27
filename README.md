# 华筑施工图校审 · Windows 工作机

这个仓库提供 A 版 Windows 工作机（`A-20261127` 无打印样式表修复版）、施工图校审 skill、17 个离线 Python wheel 和一套合成 DWG 验收样件。使用 Windows x64、Python 3.12 x64、AutoCAD Core Console 及已登录的 Codex CLI。

## 交给 Windows 工作机的 Codex

复制下面这段到工作机的 Codex：

> 请把 https://github.com/shenpi1982/huazhu-drawing-review-windows-worker 克隆到本机独立的新目录。运行 `.\tools\verify-package.ps1` 核对交付文件，然后读取根目录的《给Windows端Codex的提示词.txt》，按其中步骤安装离线依赖、执行单元测试、用 Core Console 打印合成 DWG（同时核验有样式与无样式图框）并核验带批注 PDF。完成后告诉我样件路径、测试结果及是否已经接单。正式接单按我的上线授权执行。

```powershell
git clone --depth 1 --branch A-20261127 https://github.com/shenpi1982/huazhu-drawing-review-windows-worker.git huazhu-review-worker
cd huazhu-review-worker
.\tools\verify-package.ps1
```

也可以从下面的发布页下载交接 ZIP 和提示词。ZIP 大小为 54,874,220 字节，SHA-256 为 `0dbc40d360b2b4578de0675b0e5d98ba320e2f98258e0ce46ad7f4a13bcc661b`。

[Windows 完整 ZIP](https://github.com/shenpi1982/huazhu-drawing-review-windows-worker/releases/download/A-20261127/windows-review-A-20261127.zip) · [工作机提示词](https://github.com/shenpi1982/huazhu-drawing-review-windows-worker/blob/A-20261127/给Windows端Codex的提示词.txt) · [发布页](https://github.com/shenpi1982/huazhu-drawing-review-windows-worker/releases/tag/A-20261127)

如大文件下载中断，可以只取仓库根目录的 `download-windows.py` 并运行 `py -3 download-windows.py`。工具从公开发布附件分块续传并校验，看到 Ready 后再解压。
