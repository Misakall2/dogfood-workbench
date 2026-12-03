"""Core enumerations and domain taxonomy constants."""

from __future__ import annotations

from enum import StrEnum


class RunStage(StrEnum):
    DRAFT = "draft"
    READY_FOR_DOUBAO = "ready_for_doubao"
    AWAITING_USER_EXECUTION = "awaiting_user_execution"
    READY_FOR_REVIEW = "ready_for_review"
    PENDING_VERIFICATION = "pending_verification"
    REVIEWED = "reviewed"
    FEISHU_UPLOADED = "feishu_uploaded"
    RETRY_REQUIRED = "retry_required"
    NEXT_ROUND = "next_round"
    FINISHED = "finished"


class CheckResult(StrEnum):
    PASS = "pass"
    FAILED = "failed"
    PENDING = "pending"


class AutoCheckStatus(StrEnum):
    PASS = "pass"
    FAILED = "failed"
    SKIPPED = "skipped"
    NOT_RUN = "not_run"


class UserVote(StrEnum):
    LIKE = "like"
    DISLIKE = "dislike"
    NONE = "none"


class AIQuestionStatus(StrEnum):
    PENDING = "pending"
    GENERATED = "generated"
    WARNING = "warning"
    APPROVED = "approved"
    FAILED = "failed"


class DoubaoStatus(StrEnum):
    NOT_STARTED = "not_started"
    WAITING = "waiting"
    IMPORTED = "imported"
    ERROR = "error"


class AIReviewStatus(StrEnum):
    PENDING = "pending"
    AUTO_CHECKED = "auto_checked"
    AI_REVIEWED = "ai_reviewed"
    CONFIRMED = "confirmed"
    FAILED = "failed"


class EventType(StrEnum):
    RUN_CREATED = "run_created"
    MATERIALS_SOURCED = "materials_sourced"
    QUESTION_GENERATED = "question_generated"
    QUESTION_APPROVED = "question_approved"
    DOUBAO_WAITING = "doubao_waiting"
    DOUBAO_RESULT_IMPORTED = "doubao_result_imported"
    AUTOMATED_REVIEW_COMPLETED = "automated_review_completed"
    AI_REVIEW_COMPLETED = "ai_review_completed"
    REVIEW_OVERRIDDEN = "review_overridden"
    REVIEW_CONFIRMED = "review_confirmed"
    FEISHU_UPLOAD_STARTED = "feishu_upload_started"
    FEISHU_UPLOAD_COMPLETED = "feishu_upload_completed"
    RETRY_CREATED = "retry_created"
    AIDP_EXPORTED = "aidp_exported"
    AIDP_SUBMITTED = "aidp_submitted"
    ERROR = "error"


MAX_ROUNDS = 3


# Default domain/subdomain taxonomy aligned with dogfooding-auto SKILL.md
# 17 active subdomains + 2 paused subdomains.
DEFAULT_DOMAIN_CATALOG: list[dict[str, object]] = [
    # 生命科学 (6 active)
    {
        "domain": "生命科学",
        "subdomain": "图像分割与目标检测",
        "domain_slug": "life-sciences",
        "subdomain_slug": "image-segmentation-detection",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": "references/life-sciences.md",
    },
    {
        "domain": "生命科学",
        "subdomain": "生物图像分析",
        "domain_slug": "life-sciences",
        "subdomain_slug": "bioimage-analysis",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": "references/life-sciences.md",
    },
    {
        "domain": "生命科学",
        "subdomain": "图像预处理",
        "domain_slug": "life-sciences",
        "subdomain_slug": "image-preprocessing",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": "references/life-sciences.md",
    },
    {
        "domain": "生命科学",
        "subdomain": "空间转录组学",
        "domain_slug": "life-sciences",
        "subdomain_slug": "spatial-transcriptomics",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": "references/life-sciences.md",
    },
    {
        "domain": "生命科学",
        "subdomain": "细胞分割",
        "domain_slug": "life-sciences",
        "subdomain_slug": "cell-segmentation",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": "references/life-sciences.md",
    },
    {
        "domain": "生命科学",
        "subdomain": "单细胞空间分析",
        "domain_slug": "life-sciences",
        "subdomain_slug": "single-cell-spatial-analysis",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": "references/life-sciences.md",
    },
    # 工程 (5 active + 1 paused)
    {
        "domain": "工程",
        "subdomain": "交通网络建模",
        "domain_slug": "engineering",
        "subdomain_slug": "traffic-network-modeling",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": None,
    },
    {
        "domain": "工程",
        "subdomain": "数字集成电路设计",
        "domain_slug": "engineering",
        "subdomain_slug": "digital-ic-design",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": "references/digital-design.md",
    },
    {
        "domain": "工程",
        "subdomain": "EDA 工具链",
        "domain_slug": "engineering",
        "subdomain_slug": "eda-toolchain",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": "references/digital-design.md",
    },
    {
        "domain": "工程",
        "subdomain": "RTL 综合与优化",
        "domain_slug": "engineering",
        "subdomain_slug": "rtl-synthesis-optimization",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": "references/digital-design.md",
    },
    {
        "domain": "工程",
        "subdomain": "形式验证与语义分析",
        "domain_slug": "engineering",
        "subdomain_slug": "formal-verification-semantic-analysis",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": "references/digital-design.md",
    },
    {
        "domain": "工程",
        "subdomain": "车辆类型与行为参数标定",
        "domain_slug": "engineering",
        "subdomain_slug": "vehicle-behavior-calibration",
        "is_paused": True,
        "pause_reason": "当前规则暂停新出，等待明确恢复",
        "reference_doc": None,
    },
    # 计算机与数学 (6 active + 1 paused)
    {
        "domain": "计算机与数学",
        "subdomain": "复杂度分析",
        "domain_slug": "computing-math",
        "subdomain_slug": "complexity-analysis",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": None,
    },
    {
        "domain": "计算机与数学",
        "subdomain": "竞赛编程",
        "domain_slug": "computing-math",
        "subdomain_slug": "competitive-programming",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": None,
    },
    {
        "domain": "计算机与数学",
        "subdomain": "算法设计与分析",
        "domain_slug": "computing-math",
        "subdomain_slug": "algorithm-design-analysis",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": None,
    },
    {
        "domain": "计算机与数学",
        "subdomain": "字符串算法",
        "domain_slug": "computing-math",
        "subdomain_slug": "string-algorithms",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": None,
    },
    {
        "domain": "计算机与数学",
        "subdomain": "云资源管理",
        "domain_slug": "computing-math",
        "subdomain_slug": "cloud-resource-management",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": None,
    },
    {
        "domain": "计算机与数学",
        "subdomain": "测试数据生成",
        "domain_slug": "computing-math",
        "subdomain_slug": "test-data-generation",
        "is_paused": False,
        "pause_reason": None,
        "reference_doc": None,
    },
    {
        "domain": "计算机与数学",
        "subdomain": "软件保护与破解",
        "domain_slug": "computing-math",
        "subdomain_slug": "software-protection-cracking",
        "is_paused": True,
        "pause_reason": "当前规则暂停新出，等待明确恢复",
        "reference_doc": None,
    },
]
