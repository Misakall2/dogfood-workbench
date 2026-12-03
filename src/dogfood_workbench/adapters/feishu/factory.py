"""Factory selecting Feishu Base (Bitable) or Wiki Sheet adapter."""

from __future__ import annotations

from dogfood_workbench.adapters.feishu.base import (
    CommandRunner,
    FeishuAdapter,
    default_command_runner,
)
from dogfood_workbench.adapters.feishu.lark_base import LarkCliBaseAdapter
from dogfood_workbench.adapters.feishu.lark_sheet import LarkCliSheetAdapter
from dogfood_workbench.config.models import FeishuConfig


def create_feishu_adapter(
    config: FeishuConfig,
    *,
    runner: CommandRunner = default_command_runner,
) -> FeishuAdapter:
    if config.table_type == "sheet":
        return LarkCliSheetAdapter(config, runner=runner)
    return LarkCliBaseAdapter(config, runner=runner)
