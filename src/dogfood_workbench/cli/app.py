"""Cross-platform Typer CLI (`dogfood`) covering the entire Dogfooding Workbench flow."""

from __future__ import annotations

import json
import webbrowser
from pathlib import Path

import typer
import uvicorn
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from dogfood_workbench.config.credentials import CredentialStore
from dogfood_workbench.config.loader import resolve_workspace_root
from dogfood_workbench.domain.enums import CheckResult, UserVote
from dogfood_workbench.domain.models import CandidateInput
from dogfood_workbench.domain.state_machine import WorkbenchError
from dogfood_workbench.server.app import create_app
from dogfood_workbench.services.context import WorkbenchContext
from dogfood_workbench.services.workflow_service import WorkflowService

console = Console()
err_console = Console(stderr=True)

app = typer.Typer(
    name="dogfood",
    help="Dogfooding Workbench — 跨平台 CLI 与实时浏览器工作台工具",
    no_args_is_help=True,
)
doubao_app = typer.Typer(help="豆包执行包导出与人工执行结果导入")
feishu_app = typer.Typer(help="飞书上传打包与回读验证")
aidp_app = typer.Typer(help="AIDP 上传清单导出与平台题目 ID 回写")

app.add_typer(doubao_app, name="doubao")
app.add_typer(feishu_app, name="feishu")
app.add_typer(aidp_app, name="aidp")


def _open_service(workspace: Path | None) -> WorkflowService:
    ctx = WorkbenchContext.open(workspace)
    return WorkflowService(ctx)


def _print_json(data: object) -> None:
    typer.echo(json.dumps(data, ensure_ascii=False, indent=2))


def _handle_error(exc: Exception) -> None:
    if isinstance(exc, WorkbenchError):
        err_console.print(f"[bold red][{exc.error_code}][/bold red] {exc.message}")
    else:
        err_console.print(f"[bold red]Error:[/bold red] {exc}")
    raise typer.Exit(code=1)


# ------------------------------------------------------------------ init & doctor & credentials


@app.command("init")
def cmd_init(
    workspace: Path | None = typer.Option(None, "--workspace", "-w", help="工作区根目录（默认当前目录）"),
    claim_snapshot: Path | None = typer.Option(None, "--claim-snapshot", help="可选：导入本地认领表 CSV/JSON 快照"),
    force: bool = typer.Option(False, "--force", help="覆盖已有的 config.toml 模板"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 格式输出"),
) -> None:
    """初始化本地工作目录、SQLite 数据库与 config.toml 模板。"""
    try:
        root = resolve_workspace_root(workspace)
        info = WorkflowService.init_workspace(root, claim_snapshot_source=claim_snapshot, force=force)
        if as_json:
            _print_json(info)
            return
        console.print(
            Panel.fit(
                f"工作目录：{info['workspace_root']}\n"
                f"配置文件：{info['config_path']}\n"
                f"SQLite 库：{info['db_path']}\n"
                f"AI Provider：{info['ai_provider']} (凭据已配置: {info['ai_credentials_configured']})\n"
                f"飞书在线模式：{info['feishu_enabled']}\n"
                f"已加载认领条目：{info['claims_loaded']}",
                title="Dogfooding Workbench 初始化完成",
                border_style="green",
            )
        )
    except Exception as exc:
        _handle_error(exc)


@app.command("doctor")
def cmd_doctor(
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    reindex: bool = typer.Option(False, "--reindex", help="从 runs/ 目录重建 SQLite 索引（断点恢复）"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """检查本地环境状态或执行断点索引恢复。"""
    try:
        svc = _open_service(workspace)
        info = svc.doctor(reindex=reindex)
        if as_json:
            _print_json(info)
            return
        console.print(info)
    except Exception as exc:
        _handle_error(exc)


@app.command("set-secret")
def cmd_set_secret(
    key: str = typer.Argument(..., help="凭据名称，例如 ai_api_key"),
    value: str = typer.Option(..., "--value", prompt=True, hide_input=True, help="密钥内容"),
) -> None:
    """将 API Key 等敏感凭据安全存入系统凭据库（不写入 config.toml 或状态文件）。"""
    try:
        CredentialStore().set_secret(key, value)
        console.print(f"[green]已将凭据 '{key}' 保存至系统凭据库。[/green]")
    except Exception as exc:
        _handle_error(exc)


# ------------------------------------------------------------------ select & prepare


@app.command("select")
def cmd_select(
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    domain: str | None = typer.Option(None, "--domain", help="按领域筛选"),
    subdomain: str | None = typer.Option(None, "--subdomain", help="按子领域筛选"),
    include_paused: bool = typer.Option(False, "--include-paused", help="同时显示已暂停子领域"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """展示可用领域、子领域覆盖数量及认领表候选参考题。"""
    try:
        svc = _open_service(workspace)
        svc.sync_catalog_snapshots()
        data = svc.select_candidates(domain=domain, subdomain=subdomain, include_paused=include_paused)
        if as_json:
            _print_json(data)
            return
        table = Table(title="可用领域与子领域覆盖情况（按覆盖数升序）")
        table.add_column("领域", style="cyan")
        table.add_column("子领域", style="bold")
        table.add_column("已有运行", justify="right")
        table.add_column("认领候选", justify="right")
        table.add_column("状态")
        for d in data["domains"]:
            status = "[yellow]暂停[/yellow]" if d["is_paused"] else "[green]可用[/green]"
            table.add_row(d["domain"], d["subdomain"], str(d["run_count"]), str(d["claim_count"]), status)
        console.print(table)
        if data["claims"]:
            ct = Table(title=f"认领表候选（展示前 15 条，共 {len(data['claims'])} 条）")
            ct.add_column("reference_id", style="magenta")
            ct.add_column("领域")
            ct.add_column("子领域")
            ct.add_column("参考标题")
            for c in data["claims"][:15]:
                ct.add_row(c["reference_id"], c["domain"], c["subdomain"], c["title"][:40])
            console.print(ct)
    except Exception as exc:
        _handle_error(exc)


@app.command("prepare")
def cmd_prepare(
    candidate: Path = typer.Option(..., "--candidate", "-c", exists=True, help="候选 JSON 文件路径"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    actor: str = typer.Option("cli", "--actor"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """根据 candidate.json 核验真实素材与入口文件，创建唯一 run_id 与第一轮目录。"""
    try:
        svc = _open_service(workspace)
        raw = json.loads(candidate.read_text(encoding="utf-8"))
        cand = CandidateInput.model_validate(raw)
        state = svc.prepare_run(cand, actor=actor)
        if as_json:
            _print_json(state.model_dump(mode="json"))
            return
        console.print(f"[green]已创建运行：[/green]{state.run_id} (stage={state.stage.value})")
        if state.question.validation_errors:
            err_console.print("[yellow]素材校验存在阻塞错误（请修复后再出题）：[/yellow]")
            for e in state.question.validation_errors:
                err_console.print(f"  - {e}")
    except Exception as exc:
        _handle_error(exc)


# ------------------------------------------------------------------ generate-question & approve-question


@app.command("generate-question")
def cmd_generate_question(
    run_id: str = typer.Argument(..., help="运行 ID"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    manual_export: bool = typer.Option(False, "--manual-export", help="强制导出离线提示词供外部调用模型"),
    manual_import: Path | None = typer.Option(None, "--manual-import", exists=True, help="导入人工调用模型返回的 JSON 响应"),
    actor: str = typer.Option("cli", "--actor"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """调用 AI（或离线导入 JSON）生成中文口语化题目与可验证 Checklist。"""
    try:
        svc = _open_service(workspace)
        import_data = json.loads(manual_import.read_text(encoding="utf-8")) if manual_import else None
        res = svc.generate_question(
            run_id,
            manual_export=manual_export,
            manual_import_data=import_data,
            actor=actor,
        )
        if as_json:
            _print_json(res)
            return
        if res["status"] == "manual_prompt_exported":
            console.print(Panel(f"提示词已导出：{res['prompt_path']}\n\n回灌命令：\n{res['import_hint']}", title="离线 AI 出题模式", border_style="yellow"))
            return
        console.print(f"[green]AI 出题完成：[/green]{run_id}")
        if res["validation_errors"]:
            err_console.print("[red]阻塞级确定性校验错误：[/red]")
            for e in res["validation_errors"]:
                err_console.print(f"  - {e}")
        else:
            console.print(f"确定性校验全部通过。下一步可执行：[bold]dogfood approve-question {run_id}[/bold]")
    except Exception as exc:
        _handle_error(exc)


@app.command("approve-question")
def cmd_approve_question(
    run_id: str = typer.Argument(...),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    actor: str = typer.Option("annotator", "--actor"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """确认题目与 Checklist，通过确定性门禁后进入 ready_for_doubao。"""
    try:
        svc = _open_service(workspace)
        state = svc.approve_question(run_id, actor=actor)
        if as_json:
            _print_json(state.model_dump(mode="json"))
            return
        console.print(f"[green]题目已确认：[/green]{run_id} → {state.stage.value}")
        console.print(f"下一步：[bold]dogfood doubao export {run_id} --round {state.current_round}[/bold]")
    except Exception as exc:
        _handle_error(exc)


# ------------------------------------------------------------------ doubao export & import


@doubao_app.command("export")
def cmd_doubao_export(
    run_id: str = typer.Argument(...),
    round_no: int | None = typer.Option(None, "--round", "-r"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    actor: str = typer.Option("cli", "--actor"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """导出隔离的豆包执行包，流转至 awaiting_user_execution。"""
    try:
        svc = _open_service(workspace)
        res = svc.export_doubao_package(run_id, round_no=round_no, actor=actor)
        if as_json:
            _print_json(res)
            return
        console.print(
            Panel(
                f"项目名：{res['doubao_project_name']}\n"
                f"执行说明包：{res['package_path']}\n"
                f"只读输入目录：{res['input_dir']}\n"
                f"本轮输出目录：{res['output_dir']}\n\n"
                f"豆包执行完成后请运行：\n{res['import_command']}",
                title=f"豆包执行包已导出 (Round {res['round']})",
                border_style="cyan",
            )
        )
    except Exception as exc:
        _handle_error(exc)


@doubao_app.command("import")
def cmd_doubao_import(
    run_id: str = typer.Argument(...),
    round_no: int = typer.Option(1, "--round", "-r"),
    output_dir: Path | None = typer.Option(None, "--output-dir", help="豆包产物目录"),
    feedback: Path | None = typer.Option(None, "--feedback", help="从「反馈与举报」复制的原始文本文件"),
    result: Path | None = typer.Option(None, "--result", help="豆包最终回复 Markdown 文件"),
    screenshots: Path | None = typer.Option(None, "--screenshots", help="截图目录"),
    missing_reason: str | None = typer.Option(None, "--missing-feedback-reason", help="若无法获取分享链接或日志 ID，必填缺失说明"),
    duration: int | None = typer.Option(None, "--duration-seconds", help="豆包原生用时（秒）"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    actor: str = typer.Option("cli", "--actor"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """导入人工在豆包中执行的产物、截图、回复和原始反馈文本。"""
    try:
        svc = _open_service(workspace)
        state = svc.import_doubao_result(
            run_id,
            round_no=round_no,
            output_dir=output_dir,
            feedback_raw_file=feedback,
            doubao_result_file=result,
            screenshots_dir=screenshots,
            missing_feedback_reason=missing_reason,
            work_duration_seconds=duration,
            actor=actor,
        )
        if as_json:
            _print_json(state.model_dump(mode="json"))
            return
        rnd = state.get_round(round_no)
        console.print(
            f"[green]Round {round_no} 结果已导入：[/green]log_id={rnd.doubao.log_id}, share_link={rnd.doubao.share_link}"
        )
        console.print(f"下一步：[bold]dogfood review {run_id} --round {round_no} --ai[/bold]")
    except Exception as exc:
        _handle_error(exc)


# ------------------------------------------------------------------ review, override, confirm


@app.command("review")
def cmd_review(
    run_id: str = typer.Argument(...),
    round_no: int = typer.Option(1, "--round", "-r"),
    ai: bool = typer.Option(False, "--ai", help="同时运行 AI 独立复核"),
    manual_export: bool = typer.Option(False, "--manual-export"),
    manual_import: Path | None = typer.Option(None, "--manual-import", exists=True),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    actor: str = typer.Option("cli", "--actor"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """运行确定性自动检查与可选的 AI 独立复核。"""
    try:
        svc = _open_service(workspace)
        import_data = json.loads(manual_import.read_text(encoding="utf-8")) if manual_import else None
        res = svc.run_review(
            run_id,
            round_no=round_no,
            use_ai=ai or (import_data is not None) or manual_export,
            manual_export=manual_export,
            manual_import_data=import_data,
            actor=actor,
        )
        if as_json:
            _print_json(res)
            return
        if res["status"] == "manual_prompt_exported":
            console.print(Panel(f"复核提示词已导出：{res['prompt_path']}\n\n回灌命令：\n{res['import_hint']}", title="离线 AI 复核模式", border_style="yellow"))
            return
        rev = res["execution_review"]
        table = Table(title=f"{run_id} Round {round_no} Checklist 复核结果")
        table.add_column("ID", style="cyan")
        table.add_column("AI 结论")
        table.add_column("最终结论")
        table.add_column("实测值 / 说明")
        for item in rev["checklist_results"]:
            table.add_row(
                item["id"],
                str(item["ai_status"] or "-"),
                str(item["final_status"] or "-"),
                (item["observed_value"] or item["reason"] or "")[:70],
            )
        console.print(table)
    except Exception as exc:
        _handle_error(exc)


@app.command("override-review")
def cmd_override_review(
    run_id: str = typer.Argument(...),
    round_no: int = typer.Option(1, "--round", "-r"),
    item_id: str = typer.Option(..., "--item", help="Checklist 条目 ID，如 C1"),
    status: CheckResult = typer.Option(..., "--status", help="pass | failed | pending"),
    reason: str = typer.Option(..., "--reason", help="必填：修改原因"),
    actor: str = typer.Option("annotator", "--actor", help="必填：修改人"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """修改单条 Checklist AI 结论并强制写入审计记录。"""
    try:
        svc = _open_service(workspace)
        rev = svc.override_checklist_item(
            run_id, round_no=round_no, item_id=item_id, after_status=status, reason=reason, actor=actor
        )
        if as_json:
            _print_json(rev.model_dump(mode="json"))
            return
        console.print(f"[green]已记录修改审计：[/green]{item_id} → {status.value} (actor={actor})")
    except Exception as exc:
        _handle_error(exc)


@app.command("confirm-review")
def cmd_confirm_review(
    run_id: str = typer.Argument(...),
    round_no: int = typer.Option(1, "--round", "-r"),
    vote: UserVote = typer.Option(..., "--vote", help="like | dislike | none"),
    reason: str = typer.Option("", "--reason", help="体验或点踩说明（点踩必填）"),
    actor: str = typer.Option("annotator", "--actor"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """人工确认本轮复核结论与点赞/点踩，由规则引擎判定状态。"""
    try:
        svc = _open_service(workspace)
        res = svc.confirm_review(run_id, round_no=round_no, user_vote=vote, vote_reason=reason, actor=actor)
        if as_json:
            _print_json(res)
            return
        v = res["verdict"]
        console.print(f"[green]复核已确认：[/green]overall={v['overall_result']}, stage={v['post_confirm_stage']}")
        console.print(f"规则判定说明：{v['reason']}")
    except Exception as exc:
        _handle_error(exc)


# ------------------------------------------------------------------ feishu status, sync, screenshot, upload & verify


@feishu_app.command("status")
def cmd_feishu_status(
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    fetch_fields: bool = typer.Option(True, "--fields/--no-fields", help="是否读取目标表字段 Schema"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """检查 lark-cli 用户态授权并读取目标飞书多维表格/Wiki 表格字段。"""
    try:
        svc = _open_service(workspace)
        info = svc.check_feishu_status(fetch_fields=fetch_fields)
        if as_json:
            _print_json(info)
            return
        console.print(
            Panel.fit(
                f"在线模式启用：{info['enabled']} | 表格类型：{info['table_type']} | 身份：{info['identity']}\n"
                f"目标坐标：app_token={info['app_token'] or '-'} table_id={info['table_id'] or '-'} base_url={info['base_url'] or '-'}\n"
                f"授权状态：{info['auth']}\n"
                f"字段数量：{len(info['fields'])}\n"
                + (f"[red]错误：{info['error']}[/red]" if info["error"] else ""),
                title="飞书连接与表结构检查",
                border_style="cyan",
            )
        )
    except Exception as exc:
        _handle_error(exc)


@feishu_app.command("sync-claims")
def cmd_feishu_sync_claims(
    url: str = typer.Option("", "--url", help="认领表 Wiki URL（留空使用 config.toml 配置）"),
    sheet_id: str = typer.Option("", "--sheet-id", help="认领表 sheet_id（留空使用 config.toml 配置）"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """从飞书 Wiki 认领表拉取最新参考题目并同步到本地 SQLite。"""
    try:
        svc = _open_service(workspace)
        res = svc.sync_online_claims(url=url, sheet_id=sheet_id)
        if as_json:
            _print_json(res)
            return
        console.print(f"[green]已同步在线认领表：[/green]{res['claims_synced']} 条记录")
    except Exception as exc:
        _handle_error(exc)


@feishu_app.command("screenshot")
def cmd_feishu_screenshot(
    run_id: str = typer.Argument(...),
    round_no: int = typer.Option(1, "--round", "-r"),
    overwrite: bool = typer.Option(True, "--overwrite/--keep-existing"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """基于本轮复核记录生成标准三列 Checklist 对照图 (checklist-comparison.png)。"""
    try:
        svc = _open_service(workspace)
        out = svc.compose_comparison_screenshot(run_id, round_no, overwrite=overwrite)
        if as_json:
            _print_json({"path": str(out) if out else None})
            return
        if out:
            console.print(f"[green]已生成三列对照截图：[/green]{out}")
        else:
            err_console.print("[yellow]尚未生成复核记录，无法合成对照图。[/yellow]")
    except Exception as exc:
        _handle_error(exc)


@feishu_app.command("upload")
def cmd_feishu_upload(
    run_id: str = typer.Argument(...),
    round_no: int | None = typer.Option(None, "--round", "-r"),
    dry_run: bool = typer.Option(False, "--dry-run", help="仅预览待上传目标表、字段与查重结果，不执行写入"),
    online: bool | None = typer.Option(None, "--online/--local-only", help="在线写入飞书或本地打包闭环（默认随 config.toml feishu.enabled）"),
    verify_download: bool = typer.Option(False, "--verify-download", help="上传后下载附件比对 SHA-256"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    actor: str = typer.Option("cli", "--actor"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """打包并上传飞书记录、素材 ZIP、产物 ZIP 与三列对照截图，上传后自动回读验证。"""
    try:
        svc = _open_service(workspace)
        local_only = (not online) if online is not None else None
        res = svc.upload_feishu(
            run_id,
            round_no=round_no,
            dry_run=dry_run,
            local_only=local_only,
            verify_download=verify_download,
            actor=actor,
        )
        if as_json:
            _print_json(res)
            return
        if dry_run:
            _print_json(res)
            return
        console.print(
            f"[green]飞书上传并回读核验完成 ({res['mode']})：[/green]record_id={res['record_id']} → stage={res['stage']} ({res['verdict_reason']})"
        )
    except Exception as exc:
        _handle_error(exc)


@feishu_app.command("verify")
def cmd_feishu_verify(
    run_id: str = typer.Argument(...),
    round_no: int | None = typer.Option(None, "--round", "-r"),
    verify_download: bool = typer.Option(False, "--verify-download", help="下载线上附件核对 SHA-256"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    actor: str = typer.Option("cli", "--actor"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """实时回读飞书记录并逐项核对字段、原 ID 与附件。"""
    try:
        svc = _open_service(workspace)
        out = svc.verify_feishu(run_id, round_no=round_no, verify_download=verify_download, actor=actor)
        if as_json:
            _print_json(out)
            return
        status_txt = "[green]通过[/green]" if out["verified"] else "[red]存在差异[/red]"
        console.print(f"飞书回读核验（{out['mode']} · {out['record_id']}）：{status_txt}")
        rb = out.get("readback") or {}
        if rb.get("field_diffs") or rb.get("attachment_diffs"):
            _print_json({"field_diffs": rb.get("field_diffs"), "attachment_diffs": rb.get("attachment_diffs")})
    except Exception as exc:
        _handle_error(exc)


# ------------------------------------------------------------------ retry & create-round


@app.command("retry")
def cmd_retry(
    run_id: str = typer.Argument(...),
    reason: str = typer.Option(..., "--reason", help="本轮失败原因与修订目标"),
    summary: str = typer.Option("", "--summary", help="修订内容摘要"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    actor: str = typer.Option("annotator", "--actor"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """失败或点踩后创建隔离的下一轮环境（最多 3 轮）。"""
    try:
        svc = _open_service(workspace)
        state = svc.create_next_round(run_id, reason=reason, summary=summary, actor=actor)
        if as_json:
            _print_json(state.model_dump(mode="json"))
            return
        console.print(f"[green]已创建隔离的 Round {state.current_round}：[/green]{run_id} (stage={state.stage.value})")
    except Exception as exc:
        _handle_error(exc)


@app.command("create-round")
def cmd_create_round(
    run_id: str = typer.Argument(...),
    next_round: bool = typer.Option(True, "--next", help="创建下一轮"),
    reason: str = typer.Option(..., "--reason"),
    summary: str = typer.Option("", "--summary"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    actor: str = typer.Option("annotator", "--actor"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """create-round --next 命令（与 retry 等价，严格遵守三轮上限和环境隔离）。"""
    if not next_round:
        err_console.print("请指定 --next 创建下一轮。")
        raise typer.Exit(code=1)
    cmd_retry(run_id=run_id, reason=reason, summary=summary, workspace=workspace, actor=actor, as_json=as_json)


# ------------------------------------------------------------------ aidp export, batch, reconcile & verify


@aidp_app.command("export")
def cmd_aidp_export(
    run_id: str = typer.Argument(...),
    round_no: int | None = typer.Option(None, "--round", "-r"),
    all_rounds: bool = typer.Option(False, "--all-rounds", help="一次导出该题全部已复核轮次的独立 AIDP 清单"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    actor: str = typer.Option("cli", "--actor"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """导出可供独立 AIDP Skill 消费的 aidp-upload.json 上传清单。"""
    try:
        svc = _open_service(workspace)
        res = svc.export_aidp_manifest(run_id, round_no=round_no, all_rounds=all_rounds, actor=actor)
        if as_json:
            _print_json(res)
            return
        if all_rounds:
            console.print(f"[green]已批量导出 {res['exported_count']} 轮 AIDP 清单。[/green]")
        else:
            console.print(f"[green]已导出 AIDP 清单：[/green]{res['manifest_path']}")
            console.print(f"提交后回写命令：[bold]{res['manifest']['reconcile_command']}[/bold]")
    except Exception as exc:
        _handle_error(exc)


@aidp_app.command("batch-export")
def cmd_aidp_batch_export(
    output: Path | None = typer.Option(None, "--output", "-o", help="批量清单输出路径"),
    include_submitted: bool = typer.Option(False, "--include-submitted", help="包含已提交 AIDP 的轮次"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    actor: str = typer.Option("cli", "--actor"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """扫描整个工作区，为所有待上传轮次导出批量 AIDP 上传清单（aidp-batch-manifest.json）。"""
    try:
        svc = _open_service(workspace)
        res = svc.batch_export_aidp(
            output_path=output, only_unsubmitted=(not include_submitted), actor=actor
        )
        if as_json:
            _print_json(res)
            return
        console.print(
            f"[green]已导出批量 AIDP 清单：[/green]{res['batch_manifest_path']}（共 {res['total_items']} 条）"
        )
    except Exception as exc:
        _handle_error(exc)


@aidp_app.command("reconcile")
def cmd_aidp_reconcile(
    run_id: str = typer.Argument(...),
    task_id: str = typer.Option(..., "--task-id", help="AIDP 平台提交后返回的题目 ID"),
    round_no: int | None = typer.Option(None, "--round", "-r", help="指定回写轮次（默认当前轮次）"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    actor: str = typer.Option("cli", "--actor"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """回写指定轮次的 AIDP 平台题目 ID 并将飞书状态置为「平台提交」。"""
    try:
        svc = _open_service(workspace)
        state = svc.reconcile_aidp(run_id, task_id=task_id, round_no=round_no, actor=actor)
        if as_json:
            _print_json(state.model_dump(mode="json"))
            return
        r_eff = round_no if round_no is not None else state.current_round
        rnd = state.get_round(r_eff)
        console.print(
            f"[green]已回写 Round {r_eff} AIDP 题目 ID：[/green]{rnd.aidp.task_id}（状态：{rnd.feishu.status}）"
        )
    except Exception as exc:
        _handle_error(exc)


@aidp_app.command("batch-reconcile")
def cmd_aidp_batch_reconcile(
    receipts: Path = typer.Option(..., "--receipts", exists=True, help="独立 AIDP Skill 输出的回执 JSON 文件"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    actor: str = typer.Option("cli", "--actor"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """根据 aidp-receipts.json 批量回写 AIDP 平台题目 ID 并更新飞书状态。"""
    try:
        from dogfood_workbench.adapters.aidp.manifest import AidpReceiptItem

        svc = _open_service(workspace)
        raw = json.loads(receipts.read_text(encoding="utf-8"))
        items = [AidpReceiptItem.model_validate(item) for item in raw]
        res = svc.batch_reconcile_aidp(items, actor=actor)
        if as_json:
            _print_json(res)
            return
        console.print(
            f"[green]批量回写完成：[/green]成功 {res['succeeded']} 条，失败 {res['failed']} 条"
        )
    except Exception as exc:
        _handle_error(exc)


@aidp_app.command("verify")
def cmd_aidp_verify(
    run_id: str = typer.Argument(...),
    round_no: int | None = typer.Option(None, "--round", "-r"),
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    actor: str = typer.Option("cli", "--actor"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """执行 AIDP 最终状态与防篡改对账核验（核对清单哈希、题目ID、原ID与飞书线上状态）。"""
    try:
        svc = _open_service(workspace)
        report = svc.verify_aidp(run_id, round_no=round_no, actor=actor)
        if as_json:
            _print_json(report.model_dump(mode="json"))
            return
        table = Table(title=f"AIDP 最终状态核对 ({report.run_id} · Round {report.round})")
        table.add_column("核对项", style="cyan")
        table.add_column("结果")
        table.add_column("详情")
        for chk in report.checks:
            st = "[green]PASS[/green]" if chk.passed else "[red]FAIL[/red]"
            table.add_row(chk.name, st, chk.detail)
        console.print(table)
        if not report.passed:
            raise typer.Exit(code=1)
    except Exception as exc:
        _handle_error(exc)


# ------------------------------------------------------------------ serve


@app.command("serve")
def cmd_serve(
    workspace: Path | None = typer.Option(None, "--workspace", "-w"),
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8765, "--port"),
    open_browser: bool = typer.Option(False, "--open", help="启动后自动打开浏览器"),
) -> None:
    """启动本地实时工作台服务（REST API + SSE + 内置浏览器前端）。"""
    try:
        root = resolve_workspace_root(workspace)
        fastapi_app = create_app(root)
        url = f"http://{host}:{port}"
        console.print(f"[bold green]Dogfooding Workbench 已启动：[/bold green]{url}（工作区：{root}）")
        if open_browser:
            webbrowser.open(url)
        uvicorn.run(fastapi_app, host=host, port=port, log_level="info")
    except Exception as exc:
        _handle_error(exc)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
