# 统一本地工具与可选审核引擎

默认由 Codex 直接查看图像、关联证据并判断，提取、换算和排版使用本机已验证工具。没有额外模型 API 不影响这种工作方式；没有视觉能力或图面不可读时，仅完成可核实部分，其余保留未完成。不要把只建索引或成功返回 JSON 称为技术审核完成。

## 统一入口 `review_tools.py`

这是本技能自带的准备、底稿、报告及复审工具，与下文可选的 `drawing_review` 引擎分开。先找到本次实际技能目录和可用 Python，核实依赖及 `--help`，不固定机器路径、不重装已有环境。工具使用本地 PDF、图像、DOCX 和排版库；没有某项能力时保留失败及未完成记录，不用成功返回的其他步骤覆盖它。

```powershell
# 这些变量使用本次实际路径；$reviewTools 位于技能目录的 scripts/review_tools.py。
& $taskPython -X utf8 -B $reviewTools --help
& $taskPython -X utf8 -B $reviewTools prepare --help
& $taskPython -X utf8 -B $reviewTools merge --help
& $taskPython -X utf8 -B $reviewTools report --help
& $taskPython -X utf8 -B $reviewTools validate --help
& $taskPython -X utf8 -B $reviewTools compare --help
```

### `prepare`：锁定来源并逐页准备

DWG 先执行 [Core Console 原生读图与打印](cad-pdf.md) 的 `cad-index`、`cad-plot`，用同版打印回执将 PDF 页映射回协同图纸。可用 `cad-index --help` 和 `cad-plot --help` 查看参数。所需库为 ezdxf 和 PyMuPDF。其他已提交 PDF、DOCX 直接沿用下列入口。

```powershell
& $taskPython -X utf8 -B $reviewTools prepare --input $inputDir --work-dir $workDir --project $projectName --mode '仅错漏碰缺' --scope C01 C02 C03 C04 C05 C06 C07 C08 C09
```

必填 `--input PATH --work-dir PATH --project NAME`；可选 `--project-id ID --mode MODE --scope ID ... --rules-version VERSION --scale N --cache-dir PATH --max-pages N`。模式为本技能三种中文名称；默认“仅错漏碰缺”。省略 `--scope` 时，错漏碰缺和综合模式登记 C01—C09；结构计算复核登记空列表并给出尚未声明专项的提示。主审可显式指定专项编号，例如 `structure.parameters`；协调编号只接受 C01—C09。工具不自动建立或完成计算检查，综合模式的计算专项同样须明确登记。默认规则版本为 `coordination-v1`，缩放为 `1.5`，本次范围仍须由实际任务确定。

生成 `source_manifest.json`，返回的 `manifest_path` 是后续共同来源。初始清单及来源副本先锁定，之后每页写入文字、图片、哈希和 `ready/failed/pending` 状态；同上下文可恢复，源文件、范围或规则变更另建批次。`--max-pages` 仅用于受控中断后续跑，不能当抽查参数。

缓存按源哈希、工具/库版本及参数匹配，并核验缓存文件哈希。原件读取前后复核，版本漂移不静默覆盖已锁定批次。支持 PDF、DOCX 及附件登记；DOCX 文本不是原分页，DWG 不由此命令自动转换。输入不得混入本任务输出与历史准备目录；CAD 准备仍见 [CAD/PDF](cad-pdf.md)。

### `merge`：整合分组底稿

```powershell
& $taskPython -X utf8 -B $reviewTools merge --manifest $manifestJson --parts $partFiles --output $reviewJson
```

必填 `--manifest FILE --parts FILE... --output FILE`；可选 `--legacy-source-manifest FILE --decisions FILE`。输入统一 [记录格式](records.md) 或已支持的旧字段，不能假定任意历史 JSON 都可无损适配。旧记录须提供原批次来源指纹；缺字段、状态冲突、待确认映射和候选重复按实际输出处理，当前清单不会追认旧证据。

`--decisions` 承载主审批准的重复合并；不因标题相似自动删意见。主审仍核实双侧事实、比较基准及正式状态，合并不会自动产生技术结论。

### `report`：从统一记录生成成果

```powershell
& $taskPython -X utf8 -B $reviewTools report --review $reviewJson --output-dir $reportDir
```

必填 `--review FILE --output-dir DIR`；可选 `--font PATH --previous-qa FILE --title TITLE`。输出一份 `review.pdf`、中文 `issues.csv/coverage.csv/objects.csv`、来源清单、`report_manifest.json`、证据图片和当前报告逐页渲染图。

生成器沿用既有报告版式及记录中的 `presentation`，不要求新配置外部工具；`--font/--title` 按既有项目显示参数或用户明确要求使用，不能借升级更换样式。过程参数、核验记录和新增技术总表保持在独立文件，不自动插入 PDF。旧成果只读；内容变化必需的分页调整保持原样式并重新视觉检查。

报告绑定底稿、来源及 PDF 哈希，证据须匹配锁定来源快照；过期或不可核验证据不能换名后继续使用。`--font` 指定本机可用中文字体，生成前检查文字及所需符号；无法清晰显示的钢筋字符保留源图证据。首次所有页视觉状态待检查；`--previous-qa` 仅可能复用经核实的相同图像、渲染条件及上下文，不等于整份报告验收。

### `validate`：分别核验四层结果

```powershell
& $taskPython -X utf8 -B $reviewTools validate --review $reviewJson --report-manifest $reportManifestJson --qa $qaJson --output $validationJson
```

必填 `--review FILE`；可选 `--report-manifest FILE --qa FILE --output FILE`。报告生成前可只检查底稿，生成后再传入当前报告清单和实际逐页检查记录。

独立输出 `data_consistent / coverage_closed / issues_closed / visual_qa_complete`，不能只看进程退出码判断整套图纸通过。未知清点总量、未映射对象及未完成项如实保留；它们可与数据一致并存，但不能宣称覆盖闭合。核对源 PDF 的完整页集合、选中状态及问题证据页与引用对应。CSV 核对显示列及完整 JSON 记录；报告按当前参数独立重渲并比较像素，拒绝以旧 PNG 冒充当前 PDF。当前页集合、可重算上下文与 QA 哈希须一致，格式见 [记录格式](records.md)。

### `compare`：新旧批次生成复核队列

```powershell
& $taskPython -X utf8 -B $reviewTools compare --old-review $oldReviewJson --new-manifest $newManifestJson --output $comparisonJson
```

必填 `--old-review FILE --new-manifest FILE --output FILE`；可选 `--mapping FILE`。优先用确认且唯一的图号对应，其次用渲染参数相同且唯一的页图像哈希。插页后可继续追溯同一图纸；图号重复、对象对应不明或内容变化时保留人工确认项，映射格式见 [记录格式](records.md)。

输出 `kind=comparison` 的映射、变更和复核队列，保守传播引用依赖；它不自动生成“通过”的新底稿、不关闭问题。新批次审核继续沿用已确认的稳定实体和问题 ID，未明确依赖由主审扩展复核范围。

各阶段记录耗时、处理数量与缓存情况；`validate` 不传 `--output` 时是只读检查，指标仅随标准输出返回，不在输入目录创建 `metrics.jsonl`。显式指定 `--output` 时在结果目录记录指标，其他阶段在其工作/成果目录记录 `metrics.jsonl`。比较相同资料及范围的实测结果，不预设节省比例。`merge/compare/validate` 拒绝输出覆盖来源或输入文件；只写新批次工作/成果目录，原图、原底稿和历史报告保持只读。

## 已安装引擎的使用

先找到实际 Python 环境，核实命令；不要为读取图纸自动覆盖已有引擎安装。

```powershell
# $taskPython 是本机已核实的 Python 解释器路径。
& $taskPython -X utf8 -B -m drawing_review.cli --help
& $taskPython -X utf8 -B -m drawing_review.cli checks
& $taskPython -X utf8 -B -m drawing_review.cli extract --help
& $taskPython -X utf8 -B -m drawing_review.cli review --help
& $taskPython -X utf8 -B -m drawing_review.cli report --help
```

有同环境命令入口时 `drawing-review` 与 `python -m drawing_review.cli` 等价。扫描图 OCR 可使用 Tesseract 及 chi_sim/eng，缺少 OCR 时仍可视觉读取可辨图像；未识别部分必须保留，不以文字为空判缺项。

已验证的本地提取与报告命令：

```powershell
# extract 的输入是单个 PDF；多文件逐个提取到不同目录。
& $taskPython -X utf8 -B -m drawing_review.cli extract $inputPdf --output $extractOutput
# report 的输入须符合当前引擎结果结构；输出分别为简版和详版。
& $taskPython -X utf8 -B -m drawing_review.cli report $engineResultJson
```

`extract` 可加 `--no-ocr`，但要另行读取未提取到的图面。`report` 不会自动实现本 Skill 的“仅确认问题”筛选或简详合并；按 [交付约定](delivery.md) 生成派生报告并验收，保留未筛选原始结果。若人工底稿不符合当前引擎结构，使用现有本地排版工具，不伪造字段来强行通过。

## 范围与引擎检查项不等价

本技能三种模式可传给统一入口 `prepare --mode`，不会自动变成旧引擎的模式参数。旧引擎 `review` 在省略 `--checks` 时可能选择全部项目，因此只有已选范围与实际检查项匹配时才调用。

当前可见的图纸检查项包括 `architecture.identity`、`architecture.geometry`、`architecture.stair`、`coordination.levels` 和 `coordination.openings`；它们只能辅助部分协调审核，不能代替 C01—C09 全部清单，也不能保证仅检查建结或仅检查图面一致性。

“仅错漏碰缺”默认采用 `extract`＋Codex 按协调清单审核。不要为了核对图上两处荷载或配筋标注而启用 `structure.loads`、`structure.beams` 等专项；若旧引擎的提示词或检查项无法表达用户范围，就由 Codex 完成该部分，不宣称 `--checks` 已解决范围约束。

结构计算或综合模式也要显式传入本次选择且 `checks` 命令确实列出的 ID；不能将本技能 C01 等台账编号传给 CLI。图页阅读、引擎候选及运行状态均须回到证据核实，再写入正式台账。

## 安装与版本兼容

技能包保留 `scripts/install.py` 及 `wheels/villa_drawing_review-*.whl`，只在需要且决定安装引擎时使用；从技能目录执行 `python scripts/install.py`。先检查现有版本，随包 wheel 不保证比本机开发环境新，不能直接覆盖较新功能。开发环境可在真实引擎仓库执行 `python -m pip install -e review-engine`。

不同安装版本的预算、缓存、软件识别等命令能力以 `--help` 和实际实现为准；旧 wheel 不提供新参数时不要照抄。CAD/PDF 转换是单独的本机能力，见 [CAD/PDF 准备](cad-pdf.md)。

## 仅在选择外部模型运行时

沿用用户本次指定的模型与费用范围；没有该需求时不配置或调用付费 API。配置将密钥留在环境变量，项目资料、Skill 和报告中不写密钥。下列是结构示例，端点、模型及项目条件必须替换并核实：

```json
{
  "project": {"name": "项目名称", "location": "实际所在地", "usage": "实际用途", "structure": "结构体系", "designDate": "实际日期", "applicabilityConfirmed": false},
  "model": {"baseUrl": "https://api.example.invalid/v1", "model": "实际模型名", "apiKeyEnv": "DRAWING_REVIEW_API_KEY", "vision": true, "jsonMode": false, "maxOutputTokens": 3000},
  "norms": []
}
```

端点需满足实际客户端的 `chat/completions` 接口。代表性中文与钢筋局部图验证通过后再承担对应任务，不根据名称推定支持视觉或严格 JSON。示例中的 `vision: true` 是配置声明，不是能力证明。

```powershell
# $selectedCheckIds 是当前检查目录中、符合用户范围的非空字符串数组。
& $taskPython -X utf8 -B -m drawing_review.cli review $pdfFolder --output $workOutput --checks $selectedCheckIds --config $configJson
```

输出目录不得覆盖原件。已支持的版本可用 `--budget-tokens`、`--budget-cost`、`--cache-dir`，金额预算需核实实际价格。记录输入、输出、缓存及失败/在途请求用量；无返回或计费未知时保留记录并暂停新增收费请求，不盲目重复提交。不要固化历史费率、排名或保证固定节省比例。

中止后按当前版本规则从 checkpoint 恢复；支持 `CANCEL` 标记的版本先检查是否仍处于取消状态。恢复前核对资料、选项和预算，只有用户要求恢复时才移除取消标记。新版本资料另建结果批次；缓存以文件内容、提取器、规则、项目条件、模型及证据为边界，变更后复核关联影响。

已有网站 Worker 配置可继续使用 `DRAWING_REVIEW_BASE_URL`、`DRAWING_REVIEW_WORKER_TOKEN`、`DRAWING_REVIEW_PROFILES`、`DRAWING_REVIEW_DATA`；它们不是本地直接校审的前置条件。本次技能范围选择和交付规则不会自动改造网站或旧引擎行为。
