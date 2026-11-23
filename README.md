# 华筑施工图校审 · Windows 工作机

这个仓库提供 A 版 Windows 工作机、施工图校审 skill、17 个离线 Python wheel 和一套合成 DWG 验收样件。使用 Windows x64、Python 3.12 x64、AutoCAD Core Console 及已登录的 Codex CLI。

## 交给 Windows 工作机的 Codex

复制下面这段到工作机的 Codex：

> 请把 https://github.com/shenpi1982/huazhu-drawing-review-windows-worker 克隆到本机独立的新目录。运行 `.\tools\verify-package.ps1` 核对交付文件，然后读取根目录的《给Windows端Codex的提示词.txt》，按其中步骤安装离线依赖、用 Core Console 打印合成 DWG 并核验带批注 PDF。完成后告诉我样件路径、测试结果及是否已经接单。正式接单按我的上线授权执行。

```powershell
git clone --depth 1 --branch A-20261123 https://github.com/shenpi1982/huazhu-drawing-review-windows-worker.git huazhu-review-worker
cd huazhu-review-worker
.\tools\verify-package.ps1
```

也可以从下面的发布页下载原始交接 ZIP 和提示词。原始 ZIP 大小为 55,321,092 字节，SHA-256 为 `c068a0662d8de96ea5b4cfec15b2dc4ecf43880768be85c1f60f134f458e3f28`。

[Windows 完整 ZIP](https://github.com/shenpi1982/huazhu-drawing-review-windows-worker/releases/download/A-20261123/windows-review-A.zip) · [工作机提示词](https://github.com/shenpi1982/huazhu-drawing-review-windows-worker/blob/A-20261123/给Windows端Codex的提示词.txt) · [发布页](https://github.com/shenpi1982/huazhu-drawing-review-windows-worker/releases/tag/A-20261123)

如大文件下载中断，可以只取仓库根目录的 `download-windows.py` 并运行 `py -3 download-windows.py`。工具从公开发布附件分块续传并校验，看到 Ready 后再解压。
