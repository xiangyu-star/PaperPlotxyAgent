# PaperPlotxyAgent — 10_agent_development

Phase 2B1（5 个核心 Skill + 4 项共享工具）与 2C-0（Orchestrator 接线 + 执行模式 + 只读回放）Agent 草稿目录。
Phase 对齐说明：本目录曾自标 "Phase 2B2-0"/"Phase 2B2"，已废弃；canonical 编号见 `../PHASE_ALIGNMENT_REPORT.md` 与 `../09_specification_freeze/NEXT_IMPLEMENTATION_PLAN.md` 修订记录。

状态：DEVELOPMENT / NOT VERIFIED。所有组件仅 MOCK_VALIDATED，未在任何真实案例上验证，未晋升为正式 Skill 或 Agent。

## 内容
```
10_agent_development/
├── README.md
├── ARCHITECTURE.md
├── STATE_ENGINE_TEST_REPORT.md
├── ORCHESTRATOR_TEST_REPORT.md
├── ORCHESTRATOR_ARCHITECTURE.md
├── FIGURE_MAPPING_SKILL_IMPLEMENTATION.md
├── INPUT_RESOLUTION_ARCHITECTURE.md
├── INPUT_RESOLUTION_SKILL_IMPLEMENTATION.md
├── INPUT_RESOLUTION_TEST_REPORT.md
├── CASE_BOOTSTRAP_IMPLEMENTATION_REPORT.md
├── HUMAN_VISUAL_REVIEW_HANDOFF_IMPLEMENTATION_REPORT.md
├── SHARED_TOOLS_IMPLEMENTATION_REPORT.md
├── AUTHOR_BASELINE_RUNNER_DESIGN.md
├── AUTHOR_BASELINE_RUNNER_IMPLEMENTATION_REPORT.md
├── PHASE_2C_INTEGRATION_ARCHITECTURE.md
├── FULL_PIPELINE_MOCK_TEST_REPORT.md
├── ORCHESTRATOR_SKILL_BOUNDARY_AUDIT.md
├── READ_ONLY_REPLAY_DESIGN.md
├── READ_ONLY_REPLAY_TEST_REPORT.md
├── PHASE_2D_READINESS_REPORT.md
├── agent/
│   ├── __init__.py
│   ├── constants.py     # 冻结状态机：阶段枚举、Gate、转换表、阈值
│   ├── state.py         # Persistent State Layer（status.json + events.jsonl + evidence）
│   ├── router.py        # State Transition Router（解析/下一步/Gate/paused-resume）
│   ├── orchestrator.py  # Orchestrator（tick/PURE 路由/SKILL_FOR/执行模式/blocked 回退）
│   ├── skills.py        # Skill 接口 + 4 个已实现 + author-baseline-runner 注册
│   ├── author_baseline_runner.py  # author-baseline-runner Skill（mock 执行）
│   └── replay.py        # ReplayAnalyzer（READ_ONLY 只读回放）
├── tools/
│   ├── __init__.py
│   ├── controlled_command_runner.py
│   ├── hash_evidence_verifier.py
│   ├── download_provenance_control.py
│   └── r_python_environment.py
├── replay_reports/      # 只读回放产物（唯一写入位置）
└── tests/
    ├── test_state_engine.py            # V0 状态识别（51/51）
    ├── test_orchestrator.py            # Orchestrator 闭环（49/49）
    ├── test_input_resolution.py        # figure-input-resolution（57/57）
    ├── test_case_bootstrap.py          # case-bootstrap（27/27）
    ├── test_human_visual_review.py     # human-visual-review-handoff（53/53）
    ├── test_shared_tools.py            # 4 项共享工具（54/54）
    ├── test_author_baseline_runner.py  # author-baseline-runner（48/48）
    ├── test_read_only_replay.py        # 只读回放 + 源不变性（31/31）
    ├── test_full_pipeline.py           # 全链路集成（28/28）
    ├── *_test_results.json
    └── mock_cases/            # mock 案例（不触达真实历史 job）
```

## 范围（已实现，均 MOCK_VALIDATED）
- Persistent State Layer + State Transition Router（paused != failed；resume != restart）
- Orchestrator：PURE 状态链路由（intake/mapping→input_resolution→env→baseline_running）、SKILL_FOR 分派、G1/G2 停止、blocked 路由（含 baseline_running→baseline_failed 冻结回退）、执行模式 NORMAL/MOCK/READ_ONLY_REPLAY、bootstrap/submit_visual_review/unblock
- 5 个核心 Skill：case-bootstrap、figure-code-mapping、figure-input-resolution、human-visual-review-handoff、author-baseline-runner（mock）
- 4 项共享工具：controlled-command-runner、hash-evidence-verifier、download-provenance-control、r-python-environment
- ReplayAnalyzer（agent/replay.py）：READ_ONLY 只读推导标准状态 + 下一动作，产物写 replay_reports/

## 未实现（本阶段禁止）
- author-baseline-runner 真实 R/Python 执行（当前仅 mock 框架）
- 2C 剩余：workload-cache、conflict-aware-state-recovery、continue-restart-resolver
- 2B2 第二批 Skill、2E 暂停恢复、2F 盲测
- 任何真实历史 case 执行；不得进入 jobs/archives

## 运行
```
python tests\test_state_engine.py
python tests\test_orchestrator.py
python tests\test_input_resolution.py
python tests\test_case_bootstrap.py
python tests\test_human_visual_review.py
python tests\test_shared_tools.py
python tests\test_author_baseline_runner.py
python tests\test_read_only_replay.py
python tests\test_full_pipeline.py
```

## 权限边界
- 本目录仅写入：当前 job、archives、workflow_training_v0、Agent 草稿开发目录。
- 不修改 jobs/archives/references/golden_packages/正式 skills/正式 agents。
- 只读回放产物仅写 `replay_reports/`；回放绝不修改源 Case。

## 来源
冻结规格：D:\PaperPlotxyAgent\workflow_training_v0\09_specification_freeze\
- STATE_MACHINE_V0.1.md / STATE_TRANSITION_TABLE.tsv（状态与转换）
- PERSISTENT_STATE_SCHEMA_V0.1.json（status 结构）
- AGENT_SPEC_V0.1.md（边界/安全/阈值）
