# PaperPlotxyAgent

面向顶刊科研图表复现的大模型工具调用智能体（ReAct Tool-Calling Agent）。输入论文标题或 DOI 与目标图号（如 `Figure 7A`），智能体自动完成文献元数据解析、全文/图注与代码数据线索提取、GitHub 官方仓库检索与克隆扫描、复现工程脚手架生成及静态规范审计，并输出标准化接口契约（`backend_contract.json`）衔接 [PlotXY](https://plot.xylab.cpu.edu.cn/) 交互式网页工具开发。

## 核心特点

- **动态工具调用（ReAct + OpenAI Responses / Chat Completions API）**：默认接入 OpenAI `gpt-6.2-sol`（`reasoning_effort=high`，自动路由 `/v1/responses` 以支持高强度推理与 Function Calling），同时兼容 DeepSeek / Kimi Vision。
- **单轮执行、多轮对话与四阶段流水线三模式**：支持单次执行（`react-run`）、交互对话（`react-chat`）与 4 阶段自动接力流水线（`react-pipeline`：Stage 1 溯源发现与快停门禁 → Stage 2 紧凑后端出图与视觉对照 → Stage 3 双语手册编写与 OmicsForge 离线 HTML 渲染 → Stage 4 静态审计与成品 ZIP 打包）。
- **领域 Skill 规范驱动**：集成 [`paper-figure-reproduction-backend`](https://github.com/xiangyu-star/paper-figure-reproduction-backend) Skill，要求源码与数据来源可追溯，Python 包统一使用双语 Jupyter Notebook（`*_cn.ipynb`/`*_en.ipynb`）、R 包使用双语 `.Rmd`，均渲染为带最新 OmicsForge 阅读主题的离线 HTML，遇到缺数据或付费墙时如实报告状态而非编造结果。
- **状态机与回归测试**：内置编排与状态引擎测试套件（`test_orchestrator.py` 49 项 + `test_state_engine.py` 51 项）。

## 内置工具列表（`agent/react_tool_agent.py`，共 23 项）

| 工具名 | 功能说明 |
| :--- | :--- |
| `resolve_paper_metadata` | 通过 Europe PMC / Crossref 解析论文标题或 DOI，获取期刊、年份、DOI、PMID、PMCID |
| `extract_paper_sources` | 抽取 Europe PMC 开放全文 XML（或页面）中的目标图注、代码链接与 GEO/GSA 数据号 |
| `search_preprint_and_oa` | 一次查询 OpenAlex OA 位置、Europe PMC 预印本（bioRxiv/medRxiv）、Zenodo 与 Crossref 元数据 |
| `fetch_url` | 通用公开 URL/JSON/XML/Markdown 读取器（`Accept: */*`，自动抽取 Nature Source Data/参考图链接并识别 CAPTCHA/403） |
| `download_to_job` | 安全下载公开数据/参考图文件至 `jobs/` 目录内并自动计算 SHA-256 哈希 |
| `read_local_pdf` | 读取或关键词检索本地合法下载的论文 PDF（支持按页读取或全文检索图注与 Methods） |
| `search_github_repos` | 检索 GitHub 公开仓库以核验作者官方代码仓 |
| `clone_github_repo` | 浅克隆（`--depth 1`）已核验仓库至 `jobs/<job_id>/_work/repo/` |
| `scan_local_repo` | 扫描本地仓库脚本、图号关键词匹配与绘图导出函数 |
| `list_workspace_files` | 原生列举工作区内目录文件与大小（禁止访问 `.env`，无需写探测脚本） |
| `search_workspace_text` | 原生正则/关键词全文检索工作区内代码与数据文件 |
| `read_local_file` | 受限于项目工作区内的安全代码/文档片段读取（单次最高 500 行，禁止读取 `.env`） |
| `write_job_file` | 严格限定在 `jobs/` 目录内写入脚本、配置或 `.ipynb` 文件（无法改动框架源码） |
| `delete_job_file` | 严格限定在 `jobs/` 目录内删除单个过期/冗余文件（禁止删目录或框架源码） |
| `run_job_script` | 严格限定在 `jobs/` 内以 `python -B`（不生成 `__pycache__`）或 `Rscript` 带超时运行脚本 |
| `get_skill_guidance` | 按阶段读取 `paper-figure-reproduction-backend` Skill 规则与参考规范 |
| `scaffold_backend_case` | 调用 Skill `scripts/new_case.py` 生成标准复现包骨架（Python 生成双语 `.ipynb`，R 生成双语 `.Rmd`，默认 `compact` 规格） |
| `render_bilingual_reports` | 双模式渲染器：Python 包执行 `*_cn.ipynb`/`*_en.ipynb` 并注入最新 OmicsForge 主题；R 包自动补齐 OmicsForge 主题并用 `Rscript` + `pandoc` 渲染离线 HTML |
| `audit_backend_package` | 调用 Skill `scripts/audit_package.py` 执行静态合规、参数覆盖、GSEA 排版门禁与防泄漏检查 |
| `build_release_zip` | 清理缓存、强制执行 0-ERROR 静态审计门禁并打包输出 `jobs/<case>/release/*.zip` 及 `.sha256` |
| `visual_compare_figures` | 调用 Skill `scripts/visual_compare.py` 生成等尺寸并排对照图与差异诊断指标 |
| `visual_critique_figures` | 两阶段多模态视觉自审：自动裁切 四处差异区域，覆盖整体、页边和细线（`H1`–`H4`）+ 差异热力图 + 多模态视觉 Rubric 审查，输出结构化 `PASS/NEEDS_REFINEMENT` 与代码级修改建议 |
| `list_jobs` | 查看 `jobs/` 下已有任务状态 |

视觉对比沿用一次独立评审。四个放大区域同时考虑大面积差异、边缘文字与稀疏笔画，按原图分辨率取样。放大框边缘截断不算作图形裁切，需回看完整画面确认。

绘图阶段会将预览和参考图按相同宽度、各自原比例排在一起，随下一次规划请求发送。前六组不同画面可直接查看。随后每份给出修订意见的有效评审可再触发一次更新，每个任务最多查看 16 组。仅改写 PNG 元数据不会消耗次数。图片只用于当次规划，正式视觉验收另行执行。接口拒绝图片或限流时，规划请求回退到文字，限流仍按原规则等待。用量统计中的 `planner_previews` 和 `preview_fallbacks` 分别记录成功请求数和回退次数。

正式评审需七项评分齐全、各项达标、总分至少 85 且没有阻断项。视觉服务不可用时，保留方向、色块位置、裁图边界与文字碰撞等本地诊断，等待正式复核。盲测汇总可展开逐轮对照，查看重复出现或新发现的问题。数据差异单独列出。

若文字请求正常而评审失败，可运行 `python main.py provider-check --provider openai-vision`。该命令通过评审接口发送两张随机双色图，核对四个色块的位置和图片顺序。会产生接口用量，不读取任务数据，也不计入盲测成绩。

ReAct 规划和视觉评审共用指定的模型、推理强度、凭证和接口。限流时仅在同一接口有限重试。使用会回传模型和推理强度的 Responses 接口时，可设置 `OPENAI_STRICT_MODEL=1`。此时每条响应的 `model` 和 `reasoning.effort` 必须与请求一致，缺失或不符会中止本次运行。盲测的 `inputs.json` 记录请求配置，进度中的 `verified_responses` 记录校验通过的响应数。

### 报告验收

R 和 Python 共用 [GSEA 的 14 章目录](.agents/skills/paper-figure-reproduction-backend/references/gsea-report-alignment.md) 和[成品目录规范](.agents/skills/paper-figure-reproduction-backend/references/compact-package-and-manuals.md)。页首只放图名和日期。第 6 章从契约读取分组、默认值及中英文说明。第 8 章先放复现图，再放论文原图，两张图单列、无框。第 13、14 章分别用表格说明调用约定和实际检查结果。

静态审计通过后，智能体在交付前用离线浏览器核对两种语言的报告。默认从项目读取目录和样式。已安装 Chrome 的 Windows 机器可直接运行，其他环境可先运行 `python -m playwright install chromium`。使用本地 GSEA 模板复核已有报告时，在项目根目录运行下列命令。模板 ZIP 留在本机，交付包中只放当前图需要的文件。

```text
python .agents/skills/paper-figure-reproduction-backend/scripts/audit_gsea_report.py <绘图包目录> <GSEA示例ZIP>
```

此项检查使用 Beautiful Soup、Playwright 和 Chromium，离线核对中英文 HTML 的参数、视图切换、预览位置和两种屏幕宽度。参数在绘图时是否生效还需通过后端运行核实。

## 目录结构

```text
PaperPlotxyAgent/
├── main.py                      # CLI 统一入口（react-chat / react-run / provider-check / skill-*）
├── agent/
│   └── react_tool_agent.py      # ToolRegistry 与 ReActToolAgent（单轮 + 多轮对话）
├── providers/
│   ├── openai_provider.py       # OpenAI /v1/responses & /v1/chat/completions（文本 + 视觉 + 工具调用）
│   ├── deepseek_provider.py     # DeepSeek 文本接口
│   └── kimi_vision.py           # Kimi 视觉分析接口
├── tools/
│   ├── literature_resolver.py   # Europe PMC / Crossref / GitHub 文献与代码发现
│   ├── notebook_report_renderer.py  # Python .ipynb 执行与 OmicsForge 离线 HTML 双模式渲染器
│   ├── planner_view.py          # 当前任务的临时原图与预览对照
│   ├── visual_critic.py         # Top-4 差异热点自动裁片 + 多模态视觉自审引擎
│   ├── repo_manager.py          # Git 仓库克隆管理
│   ├── repo_scanner.py          # 仓库脚本与图号扫描
│   ├── r_runner.py              # Rscript 执行封装
│   └── package_validator.py     # 输出包校验
├── skills_runtime/
│   └── backend_skill_bridge.py  # Skill 规则加载与脚手架/审计脚本桥接
├── workflows/
│   └── single_figure_pipeline.py
├── .agents/skills/paper-figure-reproduction-backend/
└── workflow_training_v0/10_agent_development/   # 状态机引擎、编排器与 100 项单元测试
```

## 快速开始

### 1. 安装依赖与配置环境变量

```bash
pip install -r requirements.txt
cp .env.example .env
```

在 `.env` 中填入你的 `OPENAI_API_KEY`（切勿提交 `.env` 到 Git）：

```env
DEFAULT_LLM_PROVIDER=openai
OPENAI_API_KEY=your_api_key_here
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=gpt-6.2-sol
OPENAI_REASONING_EFFORT=high
```

### 2. 检查模型连通性

```bash
python main.py provider-check --provider openai
```

### 3. 启动多轮交互对话（推荐）

```bash
python main.py react-chat
```

出现 `你>` 后直接输入自然语言指令，例如：

```text
请解析论文 <Paper Title 或 DOI> 的 Figure 7A：查找官方代码仓库与数据来源，克隆到本地并定位绘图脚本。
```

### 4. 四阶段自动接力流水线（推荐用于完整复现与打 ZIP）

```bash
python main.py react-pipeline "A dependency map enhanced with next-generation 3D cancer models" "Figure 4d" --case-name nature2026_3d_fig4d
```

同一任务只允许一个流水线进程执行。另开终端查看任务状态，输出包含进程是否存活、阶段、步骤、工具名和最后更新时间。

```bash
python main.py pipeline-status --case-name nature2026_3d_fig4d
```

进程意外退出时，系统释放任务锁。状态查询会将未写入结束状态的任务标为 `INTERRUPTED`，旧版没有进程记录的任务标为 `UNTRACKED`。重跑原命令时加上 `--resume`，会核对论文、图号、交付模式和已有文件，从首个未通过的阶段继续。参考包可用 `--reference-package` 传入 ZIP 或目录。

#### 步数和续跑

普通任务可加 `--source-panel panel.png` 指定一张原图或截图，支持 PNG 和 JPEG。原文件保存在当前任务的 `_work` 内，来源核验时会向配置的模型发送一次预览。请先裁掉通知、账号等与图无关的信息。

已有论文或补充 PDF 时，可加 `--source-pdf article.pdf`。智能体在当前任务中读取副本，先核对论文版本，再按图号查找图注、相邻页和可测量的图层。交接记录保留来源、页数或图像尺寸和 SHA-256，断点续跑需指定原文件。排版模板继续使用 `--reference-package`。独立盲测只提供题目及通用模板，排除本地论文、原图与额外裁图提示。

普通任务与隔离盲测都可以加 `--allow-published-geometry`。当原始分析对象缺失时，先核对公开数据和作者归档，仍有缺口再用 `measure_published_panel` 量取已核实的出版图层。工具记录来源哈希、页码、坐标单位和裁区。交接时用 `INPUT_MODE: PUBLISHED_GEOMETRY` 标明近似重绘，并在报告中注明刻度校准、读数误差和可解释范围。点云覆盖范围只能描述图中可见分布，不能推断样本量或逐样本统计值。

绘图阶段可用 `probe_plot_parameters` 抽查参数。工具用两次渲染确认基准图稳定，再按 `changes` 逐项改值。要检查默认关闭的图层，可先在 `context` 里启用它。记录只反映画面尺寸和像素是否变化，输入路径、导出选项和统计含义需另查。

一次 `react-pipeline` 调用默认最多使用 160 个规划轮次，可以用 `--max-pipeline-steps 120` 调整。一次模型决策可以发出多条工具调用，合计为一步。阶段总结也占一步。视觉评审内部调用、供应商重试和工具执行时间另计，因此步数上限不能直接换算成费用或运行时间。

| 阶段 | 首轮步数 | 每次最多追加 | 追加时为后续阶段预留的步数（默认总量） |
| --- | ---: | ---: | ---: |
| 来源核验 | 20 | 5 | 58 |
| 绘图和视觉复核 | 32 | 10 | 34 |
| 双语手册 | 18 | 8 | 14 |
| 验收与打包 | 20 | 6 | 0 |

绘图前在当前任务的 `_work` 中保留出版方完整图。视觉工具在原始栅格图中逐像素定位参考裁图，在匹配位置唯一时把周边内容一并送审。洋红短线标出裁切边界，便于核对纵轴标题、图例、比例尺和整组面板。若模型判定漏裁或无法确认范围，须修正后重新评审。从 PDF 裁图时先用 `read_local_pdf(layout_page=...)` 核对版面。工具在本任务最近检查的三个页面中按常用渲染倍率尝试精确定位，返回实际毫米尺寸和跨边界的词。明显截断的长词会阻止通过。重采样、遮盖角标、重新压缩等操作可能导致无法定位，此时报告 `unavailable`，需要另行核对完整原图。

分阶段执行时，每次任务提供独立的临时 R 库，由脚本、手册渲染和解压回放共用。需要额外依赖时，先检查 `requireNamespace()`，缺少的包可在工作目录的安装脚本里用 `lib = Sys.getenv("PAPERPLOT_R_LIB")` 安装。任务结束后自动清理临时库。交付文件列明依赖，不写入临时路径。遇到安装超时，先检查锁目录和安装进程。

首次视觉评审后，每次成功重绘默认 PDF 都会返回文字碰撞和裁切检查。连续两版总数没有下降时，系统提示先比较局部布局，再做完整视觉复核。绘图阶段可使用 `compare_label_layouts` 比较同一任务的 1 至 12 份候选 PDF。按实际字宽调整刻度和标签间距。工具不推荐缺字、改画布、字号中位数缩小超过 10% 或问题总数增加的候选。字符计数无法验证文字顺序和图形内容，仍需对照原图复核。绘图阶段用完 80 步时，如果新预览已评审且仍有文字问题，可以从剩余预算中借用一次最多 10 步。系统保留后续阶段的 34 步和 1 步总结，验收标准不变。

到达窗口边界时，系统检查新增的来源文件、改动的脚本、默认预览、手册草稿和工具验收结果。有进展时在当前上下文继续。没有进展时转入有次数限制的缺项修复。连续三轮只重复既有请求及结果时提示换方法，连续六轮仍无新信息时结束重复操作并记为 `STALLED`。放宽步数不会跳过任何验收条件。

`pipeline-status` 的 `budget` 字段显示本次已用、剩余步数，以及追加步数对应的文件或检查项。阶段交接记录保存在 `_work/stage_handoff.json`。再次使用 `--resume` 会重新核验任务范围和产物，并为新调用分配新预算。

手册渲染成功后，流水线核对当前任务的双语 HTML 与图形预览，再自动执行静态审计、离线浏览器检查、解压回放和文件校验。全部通过时，第四阶段的 `automatic` 为 `true`，`steps_used` 为 0，表示这一阶段无需调用规划模型。验收失败时，模型会收到具体错误并尝试修复。交付状态与科学证据分开记录，打包通过不会将近似重建改为原始数据复现。

可选的 `--max-reported-tokens` 控制本次运行的用量。默认 0 表示不设该阈值。系统累加服务端返回的输入与输出用量，单列缓存输入和缺少用量信息的响应次数。达到阈值后，会在下一次请求前停下并记录 `TOKEN_BUDGET_REACHED`。单次请求可能超出剩余额度，未返回用量的响应无法计入，因此它不能保证账单金额。服务端明确提示额度耗尽时，立即保存 `QUOTA_EXHAUSTED`，并停止重试。恢复可用额度后，用原命令加 `--resume` 续跑。

### 5. 单次命令模式

```bash
python main.py react-run "请列出当前 jobs 目录下的任务，并总结 visual_release 阶段的交付检查项"
```

### 6. 运行编排与状态引擎单元测试

```bash
python workflow_training_v0/10_agent_development/tests/test_orchestrator.py
python workflow_training_v0/10_agent_development/tests/test_state_engine.py
```

## 持续迭代计划

- 接入多模态视觉 Rubric 自动评分器（结合 `visual_compare_figures` 输出结构化验收报告）；
- 补齐本地长篇论文 PDF 的分块检索（RAG）与方法参数自动抽取；
- 对接前端模板包实现后端契约到 PlotXY 交互网页的自动化端到端测试。

### 隔离盲测

已有成图、旧输入和脚本仅供人类事后对照。每次运行创建全新的 Linux 容器，从 Git 提交中选取智能体运行代码和随仓库维护的复现 Skill。容器单独读取校验过的 GSEA 排版示例，模型根据论文标识和图号自行查找公开来源。在线检索仍开启，因而本测试衡量的是无本地历史资料时的复现能力。

在 Docker Desktop 启动后，从项目根目录运行。正式运行前在当前进程中设置模型服务的环境变量。预检不调用模型。

~~~powershell
python scripts/blind_trial.py --build
python scripts/blind_trial.py --preflight --style "$HOME/Downloads/gsea-analysis-example.zip" --output jobs/preflight-001
python scripts/blind_trial.py --paper "<DOI>" --figure "<图号>" --style "$HOME/Downloads/gsea-analysis-example.zip" --output jobs/trial-001
~~~

每次指定未使用的输出目录。固定容器名限制同一 Docker 引擎一次只运行一组。输入目录只读，唯一可写的宿主目录是本次新建的空 jobs。输入清单 inputs.json 记录代码版本、镜像标识、任务参数和各文件 SHA-256。原始日志 run.log 和清单保存在容器外。正式盲测没有续跑选项，修复后需要用新目录重新测试并分别记录结果。

通用复现命令仍支持断点续跑，不能将续跑成绩记作首次盲测成绩。示例包由使用者在本机提供，内容变化需要先复核再调整校验值。
