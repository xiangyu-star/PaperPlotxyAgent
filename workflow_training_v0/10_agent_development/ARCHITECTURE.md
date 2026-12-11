# ARCHITECTURE

PaperPlotxyAgent Phase 2B1 + 2C-0 最小可运行 Agent 草稿架构
生成时间：2026-08-02（2026-08-04 Phase 2C 更新：Orchestrator 接线 / 执行模式 / 只读回放）
状态：DEVELOPMENT / NOT VERIFIED

## 分层

```
┌──────────────────────────────────────────────────────┐
│ Skills (agent/skills.py + agent/author_baseline_runner.py) │
│  已实现：case-bootstrap / figure-code-mapping /       │
│          figure-input-resolution / human-visual-      │
│          review-handoff / author-baseline-runner      │
└───────────────┬──────────────────────────────────────┘
                │ 调用（返回 SkillResult；Skill 不跨越 phase）
┌───────────────▼──────────────────────────────────────┐
│ Orchestrator (agent/orchestrator.py)                 │
│  · tick/run_until_stop  · PURE 状态链路由             │
│  · SKILL_FOR 分派      · Gate 停止 / blocked 路由     │
│  · 执行模式 NORMAL / MOCK / READ_ONLY_REPLAY          │
└───────────────┬──────────────────────────────────────┘
┌───────────────▼──────────────────────────────────────┐
│ State Transition Router (agent/router.py)            │
│  · 当前状态解析  · 下一合法状态判断                    │
│  · Gate 检测    · paused/resume_gate 处理             │
└───────────────┬──────────────────────────────────────┘
                │ 读写
┌───────────────▼──────────────────────────────────────┐
│ Persistent State Layer (agent/state.py)              │
│  · status.json  · events.jsonl  · evidence            │
└───────────────┬──────────────────────────────────────┘
                │
┌───────────────▼──────────────────────────────────────┐
│ Shared Tools (tools/)                                │
│  controlled-command-runner / hash-evidence-verifier / │
│  download-provenance-control / r-python-environment   │
└──────────────────────────────────────────────────────┘

┌──────────────────────────────────────────────────────┐
│ Read-Only Replay (agent/replay.py → replay_reports/) │
│  ReplayAnalyzer：只读推导标准状态 + 下一动作；不改源   │
└──────────────────────────────────────────────────────┘
```

## 模块职责

### agent/constants.py
冻结规格的数据化：
- WORKFLOW_PHASES：33 个阶段枚举（与 PERSISTENT_STATE_SCHEMA_V0.1.json 一致；resume 不是阶段）
- HUMAN_GATES：G1-G4 映射（pending_author_code_and_input_review / pending_human_baseline_review / pending_human_rendering_review / pending_human_release_review）
- TRANSITIONS：冻结转换表（STATE_TRANSITION_TABLE.tsv）
- AUTO_TRANSITIONS / HUMAN_TRANSITIONS：转换的自动/人工属性（G 门离开一律 human）
- INPUT_CLASSIFICATION：四类输入分类（含 DIRECT_AUTHOR_PROCESSED_INPUT）
- THRESHOLDS：J-5 动态阈值默认值（可配置，非硬编码永久规则）

### agent/state.py（Persistent State Layer）
- CaseState(case_dir)：绑定一个 case 目录
- create()：初始化 status.json（empty_status 结构）+ 记录 case_created 事件
- read()/write_status()：原子写（.tmp + os.replace）
- get_phase()/set_phase()：阶段读写，写入时校验枚举，记录 phase_changed 事件
- update(field, value, evidence_path, updated_by, confidence)：顶层字段更新；支持点路径（如 input.required_input_verified）；evidence_path 写入 status.evidence；记录 field_updated 事件
- record_event()/read_events()：追加式 events.jsonl（seq/ts/event/phase/data/evidence_path/updated_by）
- pause(resume_gate)/resume()：paused 状态与 resume 动作

### agent/router.py（State Transition Router）
- parse_phase(status)：解析当前阶段，未知阶段抛 TransitionError
- next_action(status)：返回 Action
  - paused（lifecycle.paused=true 时；resume_gate 指向暂停前状态）
  - human_gate（在 G1-G4 时；options=合法后继；禁止自动前进）
  - blocked / blocked_pending
  - failed（含 retry_count 与 retry_allowed，默认上限 3）
  - auto（to=合法自动目标；环境/包构建等二选一场景已定义优先级）
  - terminal（completed / abandoned）
  - stalled（无自动目标需人工）
- transition_type / can_transition / require_transition：auto/human/illegal 三分；human 转换必须 human_confirmed=True
- apply_transition(engine, to, human_confirmed, evidence_path)：校验合法性与人工确认；completed 前强制 release_ready 已确认
- is_paused / is_failed / summarize：关键语义区分（paused != failed；resume != restart）

### agent/skills.py（Skill 接口 + 已实现 Skill）
- Skill 基类：name + spec（SkillSpec：input_schema / output_schema / allowed_transitions / failure_states / required_evidence / human_gate）
- 注册 Skill（get_skill 按名实例化）：case-bootstrap、figure-code-mapping、figure-input-resolution、human-visual-review-handoff、author-baseline-runner
- 已实现逻辑：case-bootstrap（建 case/status/events/case.json）、figure-code-mapping（扫描+函数提取+落盘）、figure-input-resolution（四类分类+三态）、human-visual-review-handoff（review package + G2 决策）、author-baseline-runner（受控 mock 运行 + 证据）
- 职责边界：Skill 只执行有界任务并返回 SkillResult(status/target/mapping/evidence_paths)；**不得跨越 workflow phase**（author-baseline-runner 已重构为仅接受 baseline_running）

### agent/orchestrator.py（Orchestrator）
- tick/run_until_stop：单步推进/循环到停止
- PURE_STATE_TRANSITIONS：无 Skill 的 auto 状态链路由（initialized→intake→code_mapping_in_progress；code_mapping_complete→input_resolution_in_progress；input_verified→…→baseline_running）
- SKILL_FOR：phase 归属 Skill 分派（figure-code-mapping / figure-input-resolution / author-baseline-runner / human-visual-review-handoff）
- Gate 停止：G1/G2 直返 human_gate；blocked 路由（含 baseline_running→baseline_failed 冻结回退）；completed 前强制 release_ready
- 执行模式：`NORMAL / MOCK / READ_ONLY_REPLAY`；READ_ONLY_REPLAY 下 tick/bootstrap/submit/unblock 均抛 ReplayError（只读）
- bootstrap / submit_visual_review / unblock：非 tick 动作入口

### agent/replay.py（Read-Only Replay）
- ReplayAnalyzer：只读读取 case.json / status.json / state.json / 日志 / evidence
- 推导标准状态：STANDARD（status.json 直读）／ DERIVED（legacy state.json 兼容映射，LEGACY_STATUS_MAP）／ UNRESOLVED（不猜测）
- 报告下一合法动作（router.next_action）；产物仅写 replay_reports/；源 Case 全程只读（hash/mtime 不变性验证）

### tools/（Shared Utilities）
- controlled-command-runner：受控执行（stdout/stderr/exit/timeout/runtime/失败证据）
- hash-evidence-verifier：sha256/size/existence + 证据 JSON
- download-provenance-control：URL/source/规模 preflight（5GB/20GB 阈值）+ provenance
- r-python-environment：Python 环境/包版本快照 + R 环境记录接口

## 关键语义（对应冻结规格）
- paused 是状态，resume 是动作（resume 不作为 workflow_phase）
- paused != failed：paused 由 lifecycle.paused 标识，phase 保留暂停前阶段
- resume != restart：resume() 返回 resume_gate，不重置到 initialized
- human Gate 不能自动越过：Gate 状态的 next_action.kind == human_gate
- 人工转换必须显式 human_confirmed
- 输入三态（identified/obtained/verified）由 Agent 凭证据自动更新；证据路径必填
- completed 仅当 release_ready 已确认后由 Agent 自动标记

## 状态机数据来源
STATE_TRANSITION_TABLE.tsv（33 状态）→ constants.TRANSITIONS 数据化。
注：表中 input_identified 的合法后继含 download_in_progress（瞬态动作，非持久化阶段）；router 将 input_identified 的自动目标定为 input_obtained，下载作为其子动作。

## 未来演进（不在本阶段）
- 2B1 剩余：author-baseline-runner 真实 R/Python 执行（当前仅 mock 框架）
- Phase 2C 剩余：workload-cache、conflict-aware-state-recovery、continue-restart-resolver
- Phase 2B2：rendering-refinement、golden-package-construction、rmd-html-normalization、release-validation、pause-resume-archive
- Phase 2D：历史 case 只读回放验证（OSDR → case_001；基于 replay.py 能力）
