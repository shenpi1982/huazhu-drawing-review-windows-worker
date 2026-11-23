# 来源、底稿与验收记录

编写分组底稿、合并历史记录或核对工具输入时读取。统一 JSON 使用 `schema_version: "1.0"`，UTF-8；生成路径使用本次实际绝对路径。缺失的技术数值、图号和分母用 `null`，并保留原因，不能为通过校验补造内容。

## 来源清单 `source_manifest`

由 `prepare` 生成 `source_manifest.json`。顶层包含 `schema_version, kind="source_manifest", project={id,name}, batch_id, mode, scope, rules_version, parameters, sources, pages`。

| 记录 | 字段与含义 |
|---|---|
| source | `id, path, locked_path, sha256, size, kind, discipline, page_count`；可有 `text_path`。`path` 是原始绝对路径；`kind` 为 `pdf/docx/attachment`，专业为 `architecture/structure/attachment`，不明时由主审核实 |
| page | `source_id, pdf_page, width_pt, height_pt, rotation, drawing_no, text_path, render_path, render_sha256, cache_key, status`；失败时有 `error`，可有 `text_quality` |

`pdf_page` 从 1 开始。页状态是 `ready/failed/pending`，表示准备进度，不是技术状态。图号未经确认则 `drawing_no=null`，不能用 PDF 页码冒充图号。DOCX 的 `page_count=null`，保存的文本另有 `text_path`，不表示原生分页。

## 统一底稿 `review`

顶层包含 `schema_version, kind="review", project, mode, scope, rules_version, manifest_path, source_snapshot, issues, coverage, objects, inventory, evidence, warnings`。`source_snapshot` 是 `source_id → sha256`，必须来自该批实际来源；底稿绑定来源而不是仅绑定文件名。

可选 `presentation` 保存项目既有排版文本与显示参数，转换或合并时保留，用于继续原简表、详细意见、证据及字体、配色、页眉页脚和章节组织。它不提供技术事实、来源依据或审核通过结论，也不要求用户新配置外部工具。技术修订照常更新统一记录；不能为维持旧文字而掩盖新结论。

原版式显示字段为 `summary_title,subtitle,review_date,project_intro,count_summary,scope_text,boundary_text,coverage_summary,version_text,handling_text,coverage_subtitle,coverage_digest,source_notes,delivery_note,footer_text,issue_order`。`coverage_digest` 每项为 `{code,name,detail}`；`source_notes` 是文字列表；`issue_order` 必须完整且唯一地列出本次问题 ID。未提供的摘要从本次实际记录生成。既有摘要文案须与当前数据逐项核对后复用，不把旧统计带入新批次。

同一图片在不同问题中的原显示方式可记录于 `issue.presentation.evidence`，每项为 `{id,caption,max_height_pt}`，`id` 必须属于该问题的 `evidence_ids`，高度单位为 pt。此处只保留原图注与显示高度，不修改源证据或技术状态。完整对象表与过程参数留在台账及独立核验文件中，PDF 继续使用原覆盖摘要。

| 记录 | 主要字段 | 约束 |
|---|---|---|
| issue | `id,title,status,disposition,facts,location,impact,recommendation,closure,source_refs,evidence_ids`；可有 `closure_source_refs,depends_on` | `id` 稳定；确认问题和疑点须有事实、位置、来源、证据及整改和关闭条件；技术状态与处置分开 |
| coverage | `id,check_id,selected,status,total,checked,object_ids,source_refs,issue_ids,reason` | C 项或专项的实际覆盖；`total` 可空，`checked` 是已完成指定检查的数量，不能拿已读页数代替 |
| object | `id,kind,label,floor,facade,selected,mapped,compared,status,source_refs,issue_ids,comparison,reason,details` | `kind` 为 `opening/eave/other`；实际物理实例一行，多个立面显示交叉索引 |
| inventory | `kind,total,object_ids,confirmed` | 独立人工清点记录；`total` 为整数或空，清点与逐项审核不得彼此循环证明完整 |
| evidence | `id,source_id,source_sha256,pdf_page,drawing_no,locator,crop_pt,coordinate_system,page_rotation,image_path,image_sha256,caption,provenance_status`；复合证据有 `components` | 单源证据绑定来源及裁图；`drawing_no` 登记已确认图号，未确认用 `null`；复合证据可省略顶层单一来源，但必须提供已哈希拼图及完整组成来源 |

`source_refs` 每项使用 `source_id,source_sha256,pdf_page,drawing_no`。DOCX 文字引用的 `pdf_page=null`，另用 `locator` 记录可复现文本位置；不能把段落号标成 PDF 页码。问题、实体、证据和覆盖各有唯一 ID；不要把源哈希、PDF 页号或标题当作实体 ID。

技术状态只使用：`已核未见异常、确认问题、疑点、资料不足、未完成、不适用、未选择`。具体判据见 [交付约定](delivery.md)。`disposition` 单独记录待整改、待复核、已关闭、已撤销等处置进度；变更产生待复核不擅自把旧事实改成无异常。

`disposition="已关闭"` 时必须提供非空 `closure_source_refs`，格式与 `source_refs` 相同，指向本轮核实的关闭图证；只有整改回复、关闭条件文字或旧版本证据不能代替它。

`selected=false` 与“未选择”状态保持一致；主审显式登记本次专项的 `check_id`，准备工具不生成检查项。问题的证据来源及页码必须对应其 `source_refs`，不是仅有一张能打开的图片即可。

`comparison` 使用可直接阅读的中文比较文字或算式字符串，尚未比较时为 `null`；`compared=true` 时必须是非空字符串，不直接放结构化 JSON。结构化读数与定位保存在 `details`：建筑及结构水平范围、洞口上下缘、梁柱轮廓和顶底标高、各自单位与基准、原始标注、换算依据、差值算式及表格/节点引用。尚缺哪项就记录哪项，不从型号、面层经验值或图签比例补数值。

供 `compare` 传播影响的依赖必须登记在各条 `issue/object/coverage` 记录自身顶层的 `depends_on`，值为所依赖实体或问题的稳定 ID 列表；例如 `"depends_on": ["OP-0001", "ISS-0001"]`。`details` 只存测量与定位数据，把依赖 ID 藏在其中不会参与自动传播。`issue_ids/object_ids` 仍保留各自关联用途。

### 证据坐标

`coordinate_system` 固定为 `displayed_top_left_pt`：旋转后实际显示页面左上角为原点，单位为 PDF 点，`crop_pt=[x0,y0,x1,y1]`。同时记录来源页尺寸、`page_rotation`；不能把像素或未旋转坐标直接混入。若有外部工具使用归一化坐标，先核实变换再转为本格式。裁图必须包含足够轴线、编号或标题定位上下文。

`provenance_status` 为 `bound/unverified`。单源 PDF 裁图在生成前 `image_path/image_sha256` 可以为空，生成后在报告证据索引中登记实际路径与哈希。已有图片不能仅凭“看起来一样”绑定新来源。DOCX 文字摘录标明摘录，不能称为原页截图。

复合证据通过非空 `components` 逐块绑定组成来源，可不登记顶层 `source_id/source_sha256/pdf_page` 等单一来源字段；必须事先提供可验证的拼图 `image_path` 和 `image_sha256`，工具不自动拼接或选择某一组成页冒充整张拼图。每个 PDF 组成项完整记录 `source_id,source_sha256,pdf_page,drawing_no,crop_pt,coordinate_system,page_rotation,provenance_status`，坐标单位和方向沿用上述约定；非分页资料使用真实 `locator`，不编造页码。各组成来源均须对应问题的 `source_refs`，未登记的拼图不能冒充单一源页截图。

### 匿名最小片段：保留未完成与未知分母

以下是底稿字段片段，须与本次 `prepare` 的真实 `project/manifest_path/source_snapshot` 合用；它不代表已完成清点或审核。

```json
{
  "schema_version": "1.0",
  "kind": "review",
  "mode": "仅错漏碰缺",
  "scope": ["C05"],
  "rules_version": "coordination-v1",
  "issues": [],
  "coverage": [{
    "id": "COV-C05-01", "check_id": "C05", "selected": true,
    "status": "未完成", "total": null, "checked": 0,
    "object_ids": ["OP-0001"], "source_refs": [], "issue_ids": [],
    "reason": "已识别一个洞口，尚未完成四立面清点及结构对应"
  }],
  "objects": [{
    "id": "OP-0001", "kind": "opening", "label": "洞口实例1",
    "floor": null, "facade": null, "selected": true,
    "mapped": false, "compared": false, "status": "未完成",
    "source_refs": [], "issue_ids": [], "comparison": null,
    "reason": "位置及来源待核实", "details": {}
  }],
  "inventory": [{"kind": "opening", "total": null,
    "object_ids": ["OP-0001"], "confirmed": false}],
  "evidence": [],
  "warnings": ["门窗清点分母未知，禁止宣称全量核对完成"]
}
```

资料存在但未读或未对应用“未完成”；所选检查必要资料确实缺少用“资料不足”。可以没有确认问题，仍需保留实际覆盖及限制。确认清点完成后独立登记总量、实体 ID 和 `confirmed=true`，再逐实体记录映射、比较与状态。

## 合并分组及历史底稿

各组使用统一字段交稿。`merge` 可适配已有的部分字段差异，但缺项和歧义必须输出警告或错误；旧底稿须提供其当时的来源清单，不能用当前清单给旧记录追认哈希。主审核实适配结果后再出正式意见。

重复候选只有经主审决策才合并。`--decisions` 的格式：

```json
{
  "issue_merges": [{
    "keep_id": "ISS-0001", "member_ids": ["ISS-0002"],
    "approved": true, "reason": "主审确认是同一部位同一矛盾",
    "result": {"status": "疑点", "facts": "保留经核实的共同事实"}
  }]
}
```

`result` 是可选的主审修订字段；未批准不合并。合并保留 `keep_id`，并合并双方来源和证据、更新覆盖与实体的关联问题引用；不能去掉未解决的矛盾或覆盖缺口。

## 复审映射 `comparison`

`compare` 输出页映射、变化、歧义和稳定实体 ID 的复核队列，不生成一份自动通过的新审核底稿。未确认的物理对象对应保留在 `pending_object_mappings`，目标编号为空；页面未变也不能代替实体对应确认。需要人工确认时，`--mapping` 输入：

```json
{
  "page_mappings": [{
    "old_source_id": "SRC-01", "old_pdf_page": 2,
    "new_source_id": "SRC-01", "new_pdf_page": 3,
    "confirmed": true, "reason": "核实图号、图名及实际内容，新增目录导致后移"
  }],
  "object_mappings": [{
    "old_id": "OP-0001", "new_id": "OP-0001",
    "confirmed": true, "reason": "核实为同一物理洞口"
  }]
}
```

示例页号只用于说明结构，实际值必须来自图纸。人工映射不能证明技术关系仍成立；关联问题继续待复核，关闭需要新版本证据。未确认映射明确保留，不自动选择最相近页或重新编号掩盖追溯缺口。

## 报告绑定与视觉检查

`report_manifest` 记录：`schema_version, kind="report_manifest", review_path/review_sha256, manifest_path/source_manifest_sha256, pdf_path/pdf_sha256, page_count, render_parameters, artifacts, pages, visual_qa, evidence_index, issue_report_pages, warnings`。

- `artifacts` 按 `pdf, issues_csv, coverage_csv, objects_csv, source_manifest` 逐项记录 `{path,sha256}`。
- `pages` 每项有 `pdf_page,image_path,image_sha256,renderer_fingerprint,context_payload,context_sha256`；渲染指纹与上下文哈希可由保存的参数及载荷独立重算。`render_parameters` 包含渲染器版本、缩放及字体指纹；当前页列表是验收分母，旧目录多余图片不是当前报告页。
- `evidence_index` 绑定实际证据，`issue_report_pages` 提供问题到报告页的追溯。输入底稿变化不能只凭 PDF 文件名相同继承验收。

首次生成时全部视觉记录为 `PENDING`。实际逐页查看后，另存 QA 文件传给 `validate --qa`：

```json
{
  "schema_version": "1.0",
  "pdf_sha256": "填写当前实际PDF的SHA256",
  "visual_qa": [{
    "pdf_page": 1,
    "image_sha256": "填写当前实际页图像的SHA256",
    "context_sha256": "使用该页记录的实际上下文哈希",
    "status": "VERIFIED", "reviewer": "实际检查者",
    "reviewed_at": "实际检查时间"
  }]
}
```

哈希及签认字段须据实填写，不能直接把此示例当已签认数据。`report --previous-qa` 只复用已通过且图像及上下文一致的页，记录 `reused_from_pdf_sha256`；新页面或证据、字体、渲染条件、相关上下文改变时重新检查。最终外部 QA 必须绑定当前 PDF 哈希，旧文件存在不构成通过。

`validate` 独立重渲当前 PDF 并比较像素，同时核对上下文、证据绑定和 CSV 显示列及其“记录JSON”完整内容；改清单哈希后继续使用旧页图片也不能通过这一层核验。

## 四个独立验收结果

| 输出 | 表示什么 |
|---|---|
| `data_consistent` | 来源、编号、引用、证据和报告/CSV 内容一致；诚实保留未完成可通过这一层 |
| `coverage_closed` | 所选范围的清点、映射和比较等覆盖要求已闭合；未知分母或未处理实体阻碍闭合 |
| `issues_closed` | 需整改/复核的问题是否均有证据支持关闭；数据一致和完成阅读不能代替关闭 |
| `visual_qa_complete` | 当前报告全部页面是否有匹配图像及上下文的有效视觉检查；不证明专业结论正确 |

动态统计总量、已映射、已比较及各技术状态，保留分母未知、清点未确认、数据重复或未映射原因。不得在脚本或技能中固定某项目的页数、问题数、门窗数或檐口数；删除清点实体、重复实例、虚增比较数都需被检出。
