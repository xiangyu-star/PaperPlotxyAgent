# PaperPlotxyAgent

输入论文 DOI 或题名和目标图号，生成可重新运行的 R 或 Python 绘图包。每个任务保留来源记录、参数契约、默认图、双语离线手册和交付校验结果。可用这些文件核对图形，也可将参数接入 [PlotXY](https://plot.xylab.cpu.edu.cn/)。

[快速开始](#快速开始) · [工作流程](#工作流程) · [架构与设计依据](docs/architecture.md) · [隔离式端到端复现评测](docs/evaluation.md) · [绘图包规范](.agents/skills/paper-figure-reproduction-backend/references/compact-package-and-manuals.md)

## 快速开始

在仓库根目录安装 Python 依赖和浏览器。R 绘图和手册还需要 R、Rscript、Pandoc 及对应的 R 包。项目会执行模型编写的绘图代码，建议在独立环境中运行，并限制它能接触的文件和凭证。

~~~bash
python -m pip install -r requirements.txt
python -m playwright install chromium
~~~

按 [环境变量示例](.env.example) 配置本地 `.env`，或在当前进程设置环境变量。API 密钥只保存在本机。下面的配置要求接口支持 Responses，并在每条响应中返回请求的模型和推理强度。

~~~dotenv
OPENAI_API_KEY=<your-api-key>
OPENAI_BASE_URL=<your-responses-api-base-url>
OPENAI_MODEL=gpt-6.2-sol
OPENAI_REASONING_EFFORT=high
OPENAI_STRICT_MODEL=1
~~~

以论文的 Figure 7A 为例，运行完整流程并查询进度。模板文件路径按本机位置填写。

~~~bash
python main.py react-pipeline "10.1016/j.ccell.2025.01.007" "Figure 7A" --case-name macrophage_violin --reference-package "gsea-analysis-example.zip"
python main.py pipeline-status --case-name macrophage_violin
~~~

| 需要完成的操作 | 入口和注意事项 |
| --- | --- |
| 检查服务 | `python main.py provider-check --provider openai` 检查文本。`--provider openai-vision` 用合成色块检查图像顺序和位置。两者均会产生接口用量 |
| 使用已有论文或原图 | `--source-pdf article.pdf` 或 `--source-panel panel.png`。截图会发送到所配置的模型，请先移除个人信息 |
| 指定多面板范围 | `--figure-scope` 说明应包含的分面、图例及应排除的角标 |
| 允许按出版图层近似重绘 | 显式加 `--allow-published-geometry`，在来源记录和手册中说明校准方式及精度 |
| 恢复中断任务 | 在原命令末尾加 `--resume`。保持论文、图号、范围、来源和交付规格一致 |
| 交互排查 | `python main.py react-chat` 进入对话，`python main.py react-run "列出当前任务"` 运行单条指令 |

## 工作流程

一个 ReAct 主智能体按任务阶段调用工具。独立视觉评审负责核对画面，规划器读取工具回执并决定下一步。程序根据真实文件和验收结果控制阶段交接。

~~~mermaid
flowchart LR
    A[论文与图号] --> B[核对图注和数据来源]
    B --> C[构图核对与参数化绘图]
    C --> D[原图对照与 PDF 检查]
    D -->|有可核实差异| E[比较前后两版并定位原因]
    E --> C
    D -->|当前文件通过| F[双语手册]
    F --> G[离线浏览器验收与解压回放]
    G -->|文件一致| H[ZIP 和 SHA-256]
~~~

**来源核验**　分别核查正文、补充材料、作者仓库和上游数据。原始输入可用时保留来源与处理步骤。公开数据重建和出版图层量取均须标明近似范围。图上可见的点、轮廓和颜色无法证明原始样本量、精确观测值或统计检验结果。

**绘图与反馈**　绘图前标记分面、方向、图层和能实测的锚点。绘图后等宽对照 PNG，并检查 PDF 文字重叠与裁切。同一原图最多保留最近四次修订记录。反复出错时，程序根据位置和已执行动作，优先建议一项检查，例如比较候选标签布局、核对父图层透明度或复查源表映射。[查看触发条件与停止规则](docs/architecture.md)

**试排是否生效**　改了字号，导出的字却没变，常见原因是入口参数覆盖了函数默认值，或绘图设备把多个值取整到同一磅数。[试排对比](tools/pdf_text_audit.py)核对 PDF 中实际的字体、字号、位置与旋转角度。[修订检查](tools/text_retention.py)再看哪些相邻文字仍然相碰。

**数据、计算和绘图分开核对**　公开重建的成员可能与论文不同。先核对来源、标识和计算方法，再用同一批成员检查绘图。以弦图为例，[长表转换](tools/membership_inputs.py)保留每个来源的全部计数，另列实际展示的成员与方向。[角度核对](tools/membership_layout_check.py)计算成员数与分组数对开口位置的影响，[矢量路径检查](tools/membership_paths.py)核对弦线两端、曲率、颜色和叠绘顺序。已有 circlize 图可以保留原扇区，单独试排名称和组标记。[查看输入和排版示例](.agents/skills/paper-figure-reproduction-backend/references/radial-layout.md)

**核对缺失内容**　如果冲突数下降，还要查有多少名称因拥挤被隐藏。若结果表把一层统计标为缺失，工具会在本次任务的计算表中查找行标识和相关数值均匹配的候选。规划器根据原始方法判断能否使用这些结果。输入数据一旦修正，已有记录对应的图需要重新核对。

**手册与交付**　按 [GSEA 14 章规范](.agents/skills/paper-figure-reproduction-backend/references/gsea-report-alignment.md) 生成双语 HTML。标题只写图名，文献和图号放在正文。第 6 章从参数契约读取默认值和释义。第 8 章将复现图放在原图上方，单列、无框。第 13、14 章用表格列出调用约定和实际检查结果。交付前核对两种屏宽、静态审计、两个入口的解压回放和文件校验值。

## 如何检查结果

以 `jobs/macrophage_violin/` 为例，工作记录和交付内容分别保存。

| 路径 | 用途 |
| --- | --- |
| `_work/progress.json` | 当前阶段、进程状态、工具、预算与服务端报告用量 |
| `_work/layout_plan.json` | 可选的构图计划和测量锚点，仅供本题修图时核对 |
| `_work/stage_handoff.json` | 来源声明、各次尝试、阻断原因及绘图阶段的修订摘要 |
| `_work/visual_audit/round_*/` | 同尺寸对照、局部差异、视觉回执或服务中断时的本地诊断 |
| `_work/visual_audit/round_*/candidate/` | 条件满足时保留该轮代码、契约、预览和输入指纹，便于定位后续修订引入的问题 |
| `package/figure_ref/original_figure.png` | 单张目标原图 |
| `package/example_input/` 和 `package/example_output/` | 当前图的输入、默认 PNG、PDF 和结果表 |
| `package/main.R` 与 `package/plot.R` | 数据准备及默认流程、可配置绘图函数。Python 使用同名 `.py` 文件 |
| `package/backend_contract.json` | 80–100 项目标参数的名称、类型、分组、默认值与中英文说明 |
| `package/*_cn.*` 和 `package/*_en.*` | R Markdown 或 Jupyter Notebook 源文件及对应的离线 HTML |
| `release/` | 通过验收的单个 ZIP 及其 `.zip.sha256` 文件 |

### 视觉验收

智能体逐项核对构图、图层、配色、文字、标注、坐标和版面，共 21 项。模型报告具体差异，程序结合 PDF 实测结果计算达标项数。每个阻断问题须有位置和修正依据。轻微偏好单列，满足全部适用要求后停止改图。详见[检查表、计数示例与适用范围](docs/evaluation.md#视觉验收依据)。

要检查评审是否稳定，可以[用同一批图做配对复测](docs/evaluation.md#怎样检查复评是否稳定)。离线工具核对两次请求是否相同、退回理由是否变化，也能用事先保存的对照表统计误退、漏放和漏报的问题。日常绘图不会为此增加模型请求。

只有预览图时，先查看 `stage_handoff.json` 中最后一个阶段的 `issue`。视觉达标、有效参数数和 ZIP 校验结果分别记录。检查科学结果时还要对照原始材料及数据处理记录。

## 工程与验证

| 模块 | 主要职责 |
| --- | --- |
| [ReAct 规划器](agent/react_tool_agent.py) | 选择工具、压缩上下文、恢复中断和核对交付文件 |
| [修订记忆](agent/revision_memory.py) · [步数分配](agent/step_budget.py) | 比较相邻回执、识别重复操作、为后续验收保留预算 |
| [来源恢复](agent/source_recovery.py) · [出版图层测量](tools/published_panel.py) | 查找遗漏的公开来源，记录校准依据 |
| [视觉评审](tools/visual_critic.py) · [PDF 文字检查](tools/pdf_text_audit.py) | 独立对照与可重复的几何检测 |
| [图层核对](tools/layer_evidence.py) · [修订记录](tools/visual_candidates.py) | 识别排版丢失的文字、核对可能遗漏的统计表、比较同一输入的绘图版本 |
| [环图结构与文字排布](docs/architecture.md#环图的结构和文字) | 检查环带方位、分格、扇区留白、文字间距与实际笔画接触 |
| [参数探测](tools/parameter_probe.py) | 在临时副本上重复基准渲染并逐项改值 |
| [绘图 Skill](.agents/skills/paper-figure-reproduction-backend/SKILL.md) | 包结构、绘图规范、手册模板及审计脚本 |

运行离线回归测试，或核对已有绘图包的两种语言手册。

~~~bash
python -B -X utf8 -m unittest discover -s tests
python .agents/skills/paper-figure-reproduction-backend/scripts/audit_gsea_report.py "jobs/macrophage_violin/package" "gsea-analysis-example.zip"
~~~

[评测说明](docs/evaluation.md) 给出了隔离环境的启动与重接方式。评测页分别统计预览、当前有效评审、视觉通过、流程打包与主机校验，便于查出任务停在哪一步。
