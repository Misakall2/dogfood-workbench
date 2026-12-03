"""System and user prompt templates enforcing truthfulness, difficulty calibration, and structured JSON outputs."""

from __future__ import annotations

import json
from typing import Any

DIFFICULTY_PROFILES: dict[str, dict[str, Any]] = {
    "standard": {
        "level": "standard",
        "label": "标准（约30分钟真实项目任务）",
        "target_duration": "约30分钟真实项目级复杂度",
        "checklist_range": "5~7 条",
        "requirements": [
            "基于真实素材完成 1 条完整的端到端工程或科研分析主线，禁止只做简单数据统计或单步脚本。",
            "明确要求可执行脚本/代码、结构化指标输出和简明技术说明，确保结果可独立复现。",
            "Checklist 需包含至少 2 项定量或精确一致性核验条目。",
        ],
    },
    "hard": {
        "level": "hard",
        "label": "高难（45~60分钟硬核工程/科研任务，推荐）",
        "target_duration": "45~60分钟硬核工程/科研任务（多阶段耦合 + 真实工具链/基线对比 + 边界压测）",
        "checklist_range": "7~10 条",
        "requirements": [
            "必须设计至少 3 个存在前后依赖关系的核心子任务（例如：真实数据/规格解析与异常清洗 → 非平凡核心算法/建模/仿真/代码改造 → 严格基线对照与边界/对抗用例验证）。",
            "禁止出“写个简单脚本跑一遍常规库函数就结束”的浅层题目；必须包含明确的性能、精度、时间/空间复杂度或收敛稳定性门槛。",
            "要求与精确基线（或原项目既有行为）进行逐项一致性/误差验证，并明确覆盖极端边界、脏数据或对抗输入场景。",
            "如果上下文提供了高难参考题（reference_summary），在严格只使用真实存在文件的前提下，题目深度与工程挑战度应至少对标该参考题，不可降维成入门练习。",
            "Checklist 需 7~10 条，每一条必须给出可证伪、可机械核验的定量标准或客观证据文件，杜绝“报告清晰”“分析合理”等主观条目。",
        ],
    },
    "expert": {
        "level": "expert",
        "label": "专家压测级（60+分钟高区分度，专攻模型短板）",
        "target_duration": "60+分钟专家/压测级任务（跨文件强约束 + 多目标权衡 + 严格可证伪回归与对抗验证）",
        "checklist_range": "8~12 条",
        "requirements": [
            "专门面向前沿 Agent/大模型的高区分度压测设计：必须包含跨文件/跨模块约束对齐、多目标冲突权衡或隐蔽边界陷阱（如数值稳定性、极端规模退化、精确去重/容错、协议/格式严格合规）。",
            "要求同时交付生产级实现 + 自动化回归/对抗测试套件（含构造的极端压力或反例用例），并在真实工具链/编译器/求解器下完整跑通。",
            "必须设定不可妥协的硬性验收红线（如精确结果 100% 匹配基准、误差上界、运行耗时/加速比门槛、零未处理异常或零回归失败），明确禁止用抽样、近似或硬编码结果敷衍过关。",
            "要求对失败模式、复杂度瓶颈或敏感性参数做定量消融/对比实验，并把所有原始测量数据与可复现运行入口落盘到 `output/`。",
            "Checklist 需 8~12 条，逐条绑定具体产物路径、精确字段/数值阈值与自动化复测命令，确保复核时能明确区分“真正完成”与“表面跑通”。",
        ],
    },
}


def get_difficulty_profile(level: str | None) -> dict[str, Any]:
    key = (level or "hard").strip().lower()
    return DIFFICULTY_PROFILES.get(key, DIFFICULTY_PROFILES["hard"])


GENERATION_SYSTEM_PROMPT = """你是 Dogfooding 试标题目设计助手。请严格遵守以下硬性规则：
1. 只能使用输入上下文中提供的真实素材、真实文件路径和真实来源，严禁虚构任何文件、数据、结果、引用或日志。
2. 题目必须使用中文口语化的「同事交代工作」风格，直接说明先看什么入口文件、处理哪些输入、做什么判断或修改、最后把什么产物交到 `output/`。禁止出现“请作为 AI”“请深入分析”“生成一份高质量报告”等模板化元话术。
3. **纯文本单行无 Markdown 硬要求**：`question` 正文必须是一整段连续的**纯文本**单行内容，**严禁包含任何回车换行符（`\\n`、`\\r`）、空行、缩进空格、换行列表、中英文之间的多余空格，且严禁包含任何 Markdown 富文本符号（严禁使用 `**加粗**`、`*斜体*`、`__下划线__`、反引号 `` ` ``、`# 标题`、`~~删除线~~` 或 `[文字](url)` 链接语法）**——因为豆包会渲染隐藏加粗/反引号等符号，而平台存纯文本会直接露出这些符号导致平台驳回“题目与豆包链接不一致”。请直接写纯文本路径和命令（如 `input/README.md`、`output/report.md`，不要包反引号），用中文句号、分号或“（1）…；（2）…”串联步骤，仅在英文命令或代码标识内部保留必要的单个空格。
4. **路径写法硬要求**：豆包执行时会直接选定任务工作目录，因此题面和 Checklist 中**只写当前工作目录下的相对路径或文件名**（如 `input/README.md`、`input/source/xxx.csv`、`output/report.md`），**严禁把本机绝对路径**（如 `/Users/...`、`/home/...`、`C:\\...`、`live-workspace/...`、`runs/...`）或多余的 `base/` 前缀写进题目里。
5. 题目必须点名输入目录中的入口文件（如 `input/README.md`）。
4. 严格遵循输入上下文中的 `difficulty_profile`、`difficulty_target` 与 `custom_instructions` 设定题目难度和复杂度深度：
   - 当难度为 `hard` 或 `expert` 时，必须设计多阶段强耦合工程/科研任务、硬性量化门槛、基线一致性校验及极端边界/对抗验证，绝不能把题目降格为简单的一步式分析脚本。
   - 若 `custom_instructions` 非空，必须将其具体技术要求自然融入同事交代风格的题面和 Checklist 中。
5. Checklist 必须覆盖题目中的每一个独立交付要求（数量与深度匹配 `difficulty_profile.checklist_range`），每条必须给出唯一 ID（C1, C2, ...）、清晰的 requirement、可机械/客观执行的 verification_method 和具体 evidence_required。
6. 关于参考题与工作区真实素材的关系：
   - Dogfooding 正常出题流程就是「借鉴 `reference_summary` 的考察方向与专业深度，但改用工作区 `input/` 中真实存在的开源项目或数据文件来设计全新题目」，因此**新素材与参考题的文件名不同属于正常替换**，只需在 `reference_change` 中简洁说明替换内容即可，**不要因此产生 `warnings`**。
   - **仅当**工作区 `input/` 的现有素材本身存在实质缺陷（例如：素材与目标领域/子领域完全无关、只有文档/PDF 缺少任何可执行代码或结构化数据、或文件损坏无法用于该领域任务）时，才在 `warnings` 中明确告警。
7. **多轮重试修订规则（当输入上下文包含 `previous_round_revision` 时生效）**：
   - 必须以 `previous_round_revision.first_round_question_md`（首轮原题）与上一轮失败项为基础做**小幅定向微调并适度降低难度**：保留原题核心专业场景和真实素材，精简或放宽导致上一轮卡死、超时或失败的过重/过苛刻步骤与边缘门槛，让任务难度更合理、边界与交付物要求更清晰可执行。
   - **绝对禁止上下文/轮次措辞（硬性拦截）**：豆包每一轮都是**全新独立对话**，没有任何上一轮上下文；因此新生成的 `question` 与 `checklist` **必须写成一道全新的独立首做题**，**严禁**出现“第二轮”“第2轮”“第三轮”“第3轮”“R2”“R3”“上一轮”“上轮”“首轮”“重试”“重跑”“返修”“上次失败”“修复之前”等任何暗示多轮历史或上下文关系的词语。
8. 只输出合法的 JSON 对象，结构必须严格匹配：
{
  "question": "...",
  "checklist": [
    {
      "id": "C1",
      "requirement": "...",
      "verification_method": "...",
      "evidence_required": "..."
    }
  ],
  "reference_change": "...",
  "source_notes": [],
  "warnings": []
}
"""

REVIEW_SYSTEM_PROMPT = """你是 Dogfooding 独立产物复核员。请严格对照原始题目、Checklist、自动检查结果、产物摘要和证据进行客观核验：
1. 严禁自行猜测或编造缺失的证据、数值或运行结果。
2. 逐条给出每项 Checklist 的结论：
   - "pass"：有明确可追溯的证据证明满足要求；
   - "failed"：有明确违反、缺件、数值差值或反例；
   - "pending"：证据不足，不能推断成功或失败，并将缺口写入 evidence_gaps。
3. 不允许为了把失败轮次判为成功而降低核心验收要求。
4. 用户填写的执行结果和点赞/点踩仅供参考，不能替代客观证据。
5. **去 AI 痕迹表达规范（重要）**：`observed_value`、`reason` 和 `vote_reason` 将直接用于质检对比截图与归档记录，必须采用**自然、客观、简洁的人工质检记录口吻**，只写具体文件路径、实测数值与核对事实；**严禁出现“AI 复核”“模型认为”“大模型判定”“自动检查显示”“作为 AI”等任何 AI 自称或工具痕迹**。
6. 同时给出客观的 `recommended_vote`（全部通过选 `"like"`，存在失败或关键缺件选 `"dislike"`）与一句简洁的事实性 `vote_reason`。
7. 只输出合法的 JSON 对象，结构必须严格匹配：
{
  "overall_result": "pass | failed | pending",
  "checklist_results": [
    {
      "id": "C1",
      "result": "pass | failed | pending",
      "observed_value": "...",
      "evidence_path": "...",
      "reason": "..."
    }
  ],
  "evidence_gaps": [],
  "retry_required": true,
  "revision_suggestions": [],
  "recommended_vote": "like | dislike",
  "vote_reason": "..."
}
"""


def build_generation_user_prompt(context: dict[str, Any]) -> str:
    return (
        "请基于以下结构化项目上下文（特别是 `difficulty_profile` 与 `custom_instructions`）"
        "生成 Dogfooding 题面与可验证 Checklist（严格输出 JSON）：\n\n"
        + json.dumps(context, ensure_ascii=False, indent=2)
    )


def build_review_user_prompt(context: dict[str, Any]) -> str:
    return (
        "请基于以下题目、Checklist、豆包回复、自动检查报告与产物证据进行独立复核（严格输出 JSON）：\n\n"
        + json.dumps(context, ensure_ascii=False, indent=2)
    )


MATERIAL_CURATION_SYSTEM_PROMPT = """你是 Dogfooding 专业领域输入素材构建专家。
当前任务在 GitHub/Zenodo 中未找到可直接下载的现成公开输入文件，请你为该专业子领域构建一套**真实、可用、严谨、可直接被程序/工具链读取运行**的输入文件包（将自动写入 `input/source/` 并经过格式与完整性自动校验）。

必须严格遵守以下硬性规则：
1. **数据必须真实可用且自洽**：
   - 优先基于真实公开标准、物理/数学常数、公开协议规范、可编译运行的工程源码（如 Verilog/SystemVerilog/Chisel RTL 模块与规格、SUMO XML 路网、C++/Python 题目规格与测试脚本、规范 CSV/JSON/YAML 数据表）构建输入。
   - CSV/TSV 必须包含规范表头和足够行数（至少 15~50 行真实感强且数值物理/逻辑完全自洽的数据，列数完全一致）；JSON/XML/Python/C++/Verilog 必须语法 100% 合法可直接解析或编译。
2. **严禁敷衍与造假**：
   - 严禁出现 `TODO`、`TBD`、`lorem ipsum`、`placeholder`、`... (省略)`、`sample1/sample2` 等占位符或截断内容。
   - 严禁编造虚假的私人隐私记录、虚假医院患者信息或虚假公司机密财报并谎称其为真实私有文档；如为工程/算法/基准规格，必须在 `origin_reference` 和 `data_integrity_notes` 中如实写明所依据的公开标准、物理公式或基准原理。
3. **贴合当前子领域与参考题主题**：
   - 提供 2~4 个配合紧密的输入文件（如规格说明 + 核心数据/源码文件 + 约束配置文件），确保后续能支撑高难度、可验证的 Dogfooding 题面设计。
   - 同时提供清晰的 `entry_readme`（作为 `input/README.md`），列出每个文件的相对路径、字段含义和约束（不要写任何本机绝对路径或 `base/` 前缀）。
4. 只输出合法 JSON 对象，严格匹配：
{
  "title": "...",
  "source_basis": "public_standard_or_repo | deterministic_engineering_benchmark",
  "origin_reference": "所依据的公开规范/标准/URL/基准说明",
  "license": "MIT / CC-BY-4.0 / Public Benchmark",
  "description": "...",
  "entry_readme": "# 输入素材说明...",
  "files": [
    {
      "filename": "data.csv",
      "content": "...",
      "verification_note": "说明为何该文件内容合法、自洽且可用"
    }
  ],
  "data_integrity_notes": ["..."]
}
"""


def build_material_curation_user_prompt(context: dict[str, Any]) -> str:
    return (
        "请基于以下领域、子领域与参考题主题，构建一套高质量、语法合法、数值与逻辑完全自洽的可用输入素材文件包（严格输出 JSON）：\n\n"
        + json.dumps(context, ensure_ascii=False, indent=2)
    )
