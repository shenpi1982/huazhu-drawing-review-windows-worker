# 华筑网站校审工作机

工作机把当前及关联轮次的资料和来源索引写入任务目录。读取 job.json 中的 mode、reviewScope、external、designTeam、baseline 和 localFiles。首审、复审、外审及专项沿用网站已确认范围。结构专项中的建筑图用于核对结构接口。外审结合地勘与计算书核对已有设计。每次实际校核执行本技能的读图、覆盖、证据与去重流程，保留底稿。不要从示例或首审坐标生成本轮结论。

## cad-frames

逐份读取 cad-indexes.json 指向的原生索引和 entities.json。核实图签、页面设置和图纸目录，必要时在副本试印。输出 {"files":{"文件ID":[图框记录]}}。每条图框记录按 cad-pdf.md 的 cad-plot 格式填写 sheet_id、title、layout、paper、paper_mm、orientation、scale、style。模型空间填写核实的 window 和可追溯的 frame_handle；无独立句柄时记录可复查的定位依据。纸空间按真实布局，无图内容的空布局不出图。未解析的天正对象、未绑定外参及无法核实图框的范围记入 unavailable。

## sheet-directory

查看 page-inputs.json 和每张实际 PDF 图页，按项目原目录清点图号、图名、专业以及出图完整性。实体索引、退出码或文本抽取均不能替代核查实际图面。比较同楼栋、同专业、同图号的 DWG 原生打印页和上传 PDF，以 DWG 为准，两侧合并一行，每个来源页只登记一次；comparison 写实际差异或“与送审 PDF 核对一致”。楼栋不同或内容不同的同号图保留楼栋标识分别登记。无图号用空字符串。目录中包含零问题图纸。标注为“其他”的 PDF 只有确属地勘、确认单等附件才移入 otherAttachments。输出示例：

```json
{"visualChecked":true,"otherAttachments":[],"sheets":[{"number":"建施-08","title":"南立面图","discipline":"architecture","sources":[{"fileId":"本站文件编号","page":1}]}]}
```

缺页、代用文字或显示异常阻碍判读时，按文件登记 unavailable，如 {"fileId":"本轮编号","pages":[2],"reason":"该页门窗标注缺失，洞口宽度无法核对。"}。整份不可用时省略 pages。目录覆盖其余所有可读图页。工作机自动发布图纸并把受影响事项写入意见。仅机器未安装 Core Console 或打印设备不可用等执行故障中断运行。

## review

复审须读取 baseline-report.pdf、旧版原件及本轮图，逐条保留原编号，给出已整改、部分整改、未整改或无法核实。已整改可圈出新版已修位置。先完成所选范围的技审与覆盖台账，再从底稿生成短意见。句式为“位置＋已核实的问题＋必要处理要求”。位置应能辨认，保留关键数值。按需处理的一方或双方指定 disciplines，与引用了哪些专业的证据分开。共同意见只登记一次，网站按专业分别展示。

以最终 drawings.pdf 和 catalog.json 为准，按证据优先级排列 anchors。每个 page 是**本轮图纸集**从 1 起算的页码；bounds 是绘图阅读器中裁切及旋转后可视页从左上角计算的 [左,上,右,下]，取值 0 至 1。有原始读数、差值或条文依据时在对应 anchor.caption 记录，网页和意见书随定位列出。每个圈包住完整对象、关键标注及辨识所需的邻近编号，远距离的对象分别圈。为每条有可见构件、尺寸或标注的证据填写 point，使用同一页面坐标 [x,y]，在实际图面核对箭头尖端落在相关对象上且位于 bounds 内。旧记录仅有 bounds 时，工作机在云线内部的原图墨迹中选取落点。先核实 PDF 的 MediaBox、CropBox、页面旋转，再从实际渲染图回看四边。旧证据的裁图范围经本次核实后才可用作云线范围。缺图优先指向目录原条目，无任何可见出处时给 noLocation 原因并保留意见。需要对照附件时使用 attachments，fileId 为本轮文件，只有实际 PDF 可填页码。按项目底稿记录事实、依据、读数和复核条件。

```json
{"coverageComplete":true,"issues":[{"id":"XT-01","title":"二层③轴 KL2 梁底低于 W3 窗顶 200 mm，请协调梁窗标高。","disciplines":["architecture","structure"],"anchors":[{"page":2,"bounds":[0.15,0.28,0.35,0.48]}],"attachments":[]}]}
```

coverageComplete 表示已核实本轮可读范围。先读 material-opinions.json，工作机会合并这些资料意见。同一缺项只写一次。其他核对依据不足的事项写明位置、缺少的依据及影响。全部图纸不可读时交付已核实的资料意见及意见书。工作机使用同一意见数组生成网站结果、意见书和图纸标注。每个可定位意见在标注 PDF 中印出编号及完整短句，采用红色云线、短引线及就近避让的文字。空间不足时逐级缩字，最低 6 pt；整页无可用留白时，标注版在原图边缘扩出白纸，保持原图比例。双击意见时在完整 PDF 中同时显示圈选区域和文字。
