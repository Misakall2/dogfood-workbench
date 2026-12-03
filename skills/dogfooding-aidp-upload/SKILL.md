---
name: dogfooding-aidp-upload
description: Consume Dogfooding Workbench AIDP upload manifests (single-round or batch), submit tasks and attachments to the AIDP platform without re-running Doubao or mutating confirmed evidence, and reconcile returned platform task IDs back to Workbench and Feishu.
metadata:
  short-description: 独立 AIDP 平台上传与题目 ID 回写对账
---

# Dogfooding 独立 AIDP 平台上传 Skill

本 Skill 专门承接 **Dogfooding Workbench（MVP-3）** 的平台提交阶段：读取 Workbench 导出的可追溯上传清单（`aidp-upload.json` 或 `aidp-batch-manifest.json`），在 AIDP 平台逐条创建独立作业、上传素材/产物/截图附件、捕获平台返回的 `题目ID`，并通过 `dogfood aidp reconcile` 与 `dogfood aidp verify` 完成飞书回写与最终防篡改对账。

## 绝对边界与禁止事项

1. **禁止重新运行豆包**：本 Skill 只负责平台搬运与状态回写，不得重新打开或重跑豆包会话。
2. **禁止改写已确认数据**：不得修改已确认的题目（`question.md`）、Checklist（`checklist.json`）、素材 ZIP、产物 ZIP、执行结果、点赞/点踩、日志 ID 或飞书质检字段。
3. **严格遵守多轮「原ID」规则**：
   - 多轮试标题在 AIDP 上必须是**多条独立作业**（Round 1、Round 2、Round 3 各建一条）。
   - **第一轮（`round == 1`）**：AIDP 的「原ID」字段**必须留空**（`""`）。
   - **第二轮与第三轮（`round == 2` 或 `3`）**：AIDP 的「原ID」字段固定填写清单中的 `first_round_log_id`（即同一题第一轮的豆包日志 ID）。
   - **严禁**把飞书 `record_id` 或上一轮 AIDP 的 `题目ID` 填入「原ID」。
4. **严格按多维标识匹配飞书记录**：回写前必须核对 `feishu_record_id`、`domain`、`subdomain`、`log_id` 与 `share_link`，不得仅凭题目标题猜测记录。若任一标识无法核实，立即暂停该条回写并报告异常。

## 标准执行流程（SOP）

### 1. 读取并校验上传清单

- 单轮上传：读取 `runs/<run_id>/exports/aidp-upload-round-<N>.json`（或最新 `aidp-upload.json`）。
- 批量上传：读取 `dogfood aidp batch-export` 生成的 `aidp-batch-manifest.json`。
- 上传前核对每条清单中的：
  - `feishu_record_id` 非空且状态允许提交；
  - `log_id` 非空；若 `round > 1`，`first_round_log_id` 必须非空；
  - `artifact_specs` 中的 `input-round-N.zip`、`product-round-N.zip`（以及可选 `checklist-comparison.png`）全部存在且与本地 SHA-256 一致。

### 2. 在 AIDP 平台提交单条作业

按清单字段逐项填写 AIDP 表单：
- **领域 / 子领域**：`domain`、`subdomain`
- **参考题面 ID / 参考变动**：`reference_id`、`reference_change`
- **题目正文**：优先使用清单中的 `question_plain_text`（若为空则读取 `question_path` 并去除 `**`、反引号 `` ` `` 等 Markdown 富文本符号），确保与豆包页面渲染显示的正文逐字一致，不带 `**加粗**` 或反引号等额外符号。
- **Checklist**：读取 `checklist_path`（按原顺序格式化）
- **豆包分享链接 / 日志 ID**：`share_link`、`log_id`
- **原ID**：`round == 1` 留空；`round >= 2` 填 `first_round_log_id`
- **执行结果 / 点踩或点赞 / 反馈**：`execution_result`、`user_vote`、`feedback_summary`
- **附件上传**：
  - 素材附件：`attachments`（`input-round-N.zip`）
  - 产物附件：`products`（`product-round-N.zip`）
  - 对照截图（若平台表单有截图栏位）：`screenshots`（`checklist-comparison.png`）

提交成功后，读取 AIDP 页面明确返回的当前作业 **`题目ID`**（如 `770430...`），保留提交成功截图或页面回执。

### 3. 回写题目 ID 并更新飞书状态为「平台提交」

#### 单条回写
直接执行清单中提供的 `reconcile_command`：

```bash
dogfood aidp reconcile <run_id> --round <N> --task-id <aidp_task_id> --workspace <workspace_root>
```

#### 批量回写
将本批次全部成功提交结果整理为 `aidp-receipts.json`：

```json
[
  {
    "run_id": "01-engineering-traffic-gtfs-closure",
    "round": 1,
    "task_id": "7700000000000000001",
    "feishu_record_id": "recEXAMPLE000001",
    "log_id": "20261125000000EXAMPLE00000000001"
  }
]
```

然后执行批量回写：

```bash
dogfood aidp batch-reconcile --receipts aidp-receipts.json --workspace <workspace_root>
```

`reconcile` 会自动执行：
1. `task_id` 全局去重检查（防止误把同一平台 ID 写到多条轮次）；
2. 飞书在线模式下，先读回目标记录核验 `领域 / 子领域 / 日志ID / 分享链接` 完全匹配；
3. 校验 `immutable_guard` 哈希，确认本地题面、Checklist、产物 ZIP 未被篡改；
4. 仅向飞书写回 `题目ID` 与 `状态 = 平台提交`，并立即回读核验。

### 4. 最终状态对账（Mandatory Final Audit）

回写完成后，运行最终对账命令确认本地清单、SQLite、磁盘产物哈希与飞书线上记录完全一致：

```bash
dogfood aidp verify <run_id> --round <N> --workspace <workspace_root>
```

全部检查项为 `PASS` 即视为本轮 AIDP 平台提交彻底闭环。
