# AIDP Manifest & Receipt Schema Reference

## 1. Per-Round Manifest (`aidp-upload-round-<N>.json` / `aidp-upload.json`)

```json
{
  "schema_version": "1.0",
  "generated_at": "2026-11-27T10:30:00+08:00",
  "run_id": "01-engineering-traffic-gtfs-closure",
  "round": 2,
  "feishu_record_id": "recEXAMPLE000001",
  "domain": "工程",
  "subdomain": "交通网络建模",
  "software": "Python / GTFS",
  "reference_id": "engineering/gtfs_closure_1",
  "reference_change": "改为某城市真实 GTFS 停站改道影响评估",
  "log_id": "20261126...",
  "first_round_log_id": "20261125...",
  "share_link": "https://www.doubao.com/thread/...",
  "execution_result": "成功",
  "user_vote": "点赞",
  "feedback_summary": "...",
  "question_path": "question.md",
  "checklist_path": "checklist.json",
  "attachments": ["exports/input-round-2.zip"],
  "products": ["exports/product-round-2.zip"],
  "screenshots": ["rounds/round-2/screenshots/checklist-comparison.png"],
  "artifact_specs": [
    {
      "role": "attachment",
      "rel_path": "exports/input-round-2.zip",
      "filename": "input-round-2.zip",
      "sha256": "...",
      "size_bytes": 5227
    }
  ],
  "immutable_guard": {
    "question_sha256": "...",
    "checklist_sha256": "...",
    "input_zip_sha256": "...",
    "product_zip_sha256": "...",
    "overall_result": "pass",
    "user_vote": "like"
  },
  "reconcile_command": "dogfood aidp reconcile 01-engineering-traffic-gtfs-closure --round 2 --task-id <aidp_task_id>"
}
```

## 2. Batch Receipt Format (`aidp-receipts.json`)

```json
[
  {
    "run_id": "01-engineering-traffic-gtfs-closure",
    "round": 1,
    "task_id": "7700000000000000001",
    "feishu_record_id": "recEXAMPLE000001",
    "log_id": "20261125..."
  }
]
```

## 3. Immutable Guard Guarantees

`dogfood aidp reconcile` and `dogfood aidp verify` enforce:
- `round == 1` => `first_round_log_id == ""`
- `round in {2, 3}` => `first_round_log_id` equals Round 1's Doubao `log_id`
- `task_id` is globally unique across all runs/rounds
- Confirmed `question.md`, `checklist.json`, `input-round-N.zip`, `product-round-N.zip`, `overall_result`, and `user_vote` hashes remain untouched
- Only Feishu `题目ID` and `状态 = 平台提交` are written back
