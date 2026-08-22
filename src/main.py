"""AIJobFinder CLI — entry point."""

from __future__ import annotations

import sys
from pathlib import Path

import click

# Fix Windows GBK encoding issues — force UTF-8 for stdout/stderr
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]

# Ensure the project root is on sys.path for module resolution
_project_root = Path(__file__).resolve().parent.parent
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))

from src.cli.commands import (
    cmd_search,
    cmd_import,
    cmd_list,
    cmd_analyze,
    cmd_analyze_all,
    cmd_apply,
    cmd_status,
    cmd_edit,
    cmd_stats,
    cmd_logs,
    cmd_export,
    cmd_delete,
    cmd_import_resume,
)
from src.cli.display import console
from src.storage.database import Database
from src.storage.models import ApplicationStatus


# ---------------------------------------------------------------------------
# CLIs
# ---------------------------------------------------------------------------
@click.group()
@click.version_option(version="0.1.0", prog_name="AIJobFinder")
def cli() -> None:
    """AIJobFinder -- AI-driven job hunting assistant.

    Automatically fetch BOSS Zhipin job listings, AI-powered analysis,
    and application status tracking.
    """
    # Ensure the DB schema exists on every invocation
    with Database() as db:
        db.init_schema()


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------
@cli.command("search")
@click.argument("keyword")
@click.option("--city", "-c", default="", help="城市名称 (如: 上海, 北京, 深圳)")
@click.option("--pages", "-p", default=3, type=int, help="搜索页数 (默认3)")
@click.option("--all", "crawl_all", is_flag=True,
              help="全量爬取：翻完所有页，拿到全部岗位（忽略 -p 限制）")
@click.option("--api", "api_mode", default=None,
              type=click.Choice(["web", "api"]),
              help="API 模式: web (浏览器) | api (直连HTTP, 更快); 未指定时取 config.yaml")
@click.option("--platform", "-P", "platform", default="boss",
              type=click.Choice(["boss", "zhaopin"]),
              help="招聘平台: boss (BOSS直聘) | zhaopin (智联招聘)")
def search_cmd(keyword: str, city: str, pages: int, crawl_all: bool,
               api_mode: str | None, platform: str) -> None:
    """搜索招聘岗位并入库（支持多平台）。

    \b
    示例:
      aijobfinder search "Python后端" --city 上海
      aijobfinder search 前端开发 -c 北京 -p 5
      aijobfinder search 外贸跟单 --api api   (直连HTTP模式)
      aijobfinder search 外贸跟单 --city 合肥 --all   (全量爬取)
      aijobfinder search "数据分析" --city 北京 --platform zhaopin   (智联招聘)
    """
    # Config file value is the DEFAULT — an explicit --api on the command
    # line must win. The old code applied config even when the user
    # explicitly passed --api web, silently overriding their choice.
    if api_mode is None:
        from src.config import get_config
        api_mode = get_config().scraper.api_mode
    if not cmd_search(keyword, city=city, pages=pages, crawl_all=crawl_all,
                      api_mode=api_mode, platform=platform):
        sys.exit(1)


# ---------------------------------------------------------------------------
# import
# ---------------------------------------------------------------------------
@cli.command("import")
@click.argument("file_path", type=click.Path(exists=True))
def import_cmd(file_path: str) -> None:
    """从 CSV 文件导入岗位。

    CSV 需包含列: title, company_name, salary, location, platform_url 等。
    """
    if not cmd_import(file_path):
        sys.exit(1)


# ---------------------------------------------------------------------------
# import-resume
# ---------------------------------------------------------------------------
@cli.command("import-resume")
@click.argument("file_path", type=click.Path(exists=True))
@click.option("--print", "-p", "print_only", is_flag=True, help="仅打印提取的文本，不保存")
def import_resume_cmd(file_path: str, print_only: bool) -> None:
    """导入简历 (PDF/TXT/MD)，提取文本用于 AI 岗位匹配分析。

    \b
    示例:
      aijobfinder import-resume C:\\Users\\me\\resume.pdf
      aijobfinder import-resume resume.pdf --print    # 预览提取结果
    """
    if not cmd_import_resume(file_path, print_only=print_only):
        sys.exit(1)


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------
@cli.command("list")
@click.option("--status", "-s", default="", help="按状态筛选 (not_applied/applied/interview/offer/rejected)")
@click.option("--sort", "-o", "sort_by", default="fetched_at",
              type=click.Choice(["fetched_at", "match_score", "title", "company"]),
              help="排序方式")
@click.option("--limit", "-n", default=50, type=int, help="显示数量上限")
def list_cmd(status: str, sort_by: str, limit: int) -> None:
    """列出所有目标岗位 (表格)。"""
    if not cmd_list(status=status, sort_by=sort_by, limit=limit):
        sys.exit(1)


# ---------------------------------------------------------------------------
# analyze
# ---------------------------------------------------------------------------
@cli.command("analyze")
@click.argument("job_id", type=int)
@click.option("--force", "-f", is_flag=True, help="强制重新分析（忽略缓存）")
def analyze_cmd(job_id: int, force: bool) -> None:
    """AI 深度分析单个岗位（7维度 + 联网搜索公司信息）。"""
    if not cmd_analyze(job_id, force=force):
        sys.exit(1)


@cli.command("analyze-all")
@click.option("--force", "-f", is_flag=True, help="强制重新分析所有岗位")
@click.option("--export", "-e", is_flag=True,
              help="导出分析报告到 data/{城市}_{岗位}.md（--export 单独使用时不分析）")
def analyze_all_cmd(force: bool, export: bool) -> None:
    """AI 批量分析所有未分析的岗位。"""
    if not cmd_analyze_all(force=force, export=export):
        sys.exit(1)


# ---------------------------------------------------------------------------
# apply
# ---------------------------------------------------------------------------
@cli.command("apply")
@click.argument("job_id", type=int)
@click.option("--resume", "-r", default="", help="简历版本标识")
def apply_cmd(job_id: int, resume: str) -> None:
    """标记岗位为"已投递"。"""
    if not cmd_apply(job_id, resume=resume):
        sys.exit(1)


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------
@cli.command("status")
@click.argument("job_id", type=int)
@click.argument("new_status", type=click.Choice(ApplicationStatus.choices()))
def status_cmd(job_id: int, new_status: str) -> None:
    """更新岗位投递状态。

    \b
    可用状态:
      not_applied, applied, interview, offer, accepted, rejected

    \b
    示例:
      aijobfinder status 3 interview
    """
    if not cmd_status(job_id, new_status):
        sys.exit(1)


# ---------------------------------------------------------------------------
# edit
# ---------------------------------------------------------------------------
@cli.command("edit")
@click.argument("job_id", type=int)
def edit_cmd(job_id: int) -> None:
    """交互式编辑岗位信息和投递状态。"""
    if not cmd_edit(job_id):
        sys.exit(1)


# ---------------------------------------------------------------------------
# stats
# ---------------------------------------------------------------------------
@cli.command("stats")
def stats_cmd() -> None:
    """展示投递统计面板。"""
    if not cmd_stats():
        sys.exit(1)


# ---------------------------------------------------------------------------
# logs
# ---------------------------------------------------------------------------
@cli.command("logs")
@click.option("--job-id", "-j", type=int, default=0, help="按岗位ID筛选")
@click.option("--days", "-d", type=int, default=7, help="最近N天 (默认7)")
def logs_cmd(job_id: int, days: int) -> None:
    """查看状态变更日志。"""
    if not cmd_logs(job_id=job_id if job_id else 0, days=days):
        sys.exit(1)


# ---------------------------------------------------------------------------
# delete
# ---------------------------------------------------------------------------
@cli.command("delete")
@click.argument("job_id", type=int, required=False, default=0)
@click.option("--all", "-a", "delete_all", is_flag=True, help="删除全部岗位")
@click.option("--force", "-f", is_flag=True, help="跳过确认提示")
def delete_cmd(job_id: int, delete_all: bool, force: bool) -> None:
    """删除岗位 (及其关联的分析、投递记录)。

    \b
    示例:
      aijobfinder delete 5            # 删除岗位 #5 (需确认)
      aijobfinder delete 5 --force    # 删除岗位 #5 (跳过确认)
      aijobfinder delete --all        # 删除全部岗位 (需二次确认)
      aijobfinder delete --all --force # 删除全部岗位 (跳过确认)
    """
    if not cmd_delete(job_id=job_id, delete_all=delete_all, force=force):
        sys.exit(1)


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------
@cli.command("export")
@click.option("--format", "-f", "fmt", default="csv",
              type=click.Choice(["csv", "json"]), help="导出格式")
@click.option("--limit", "-n", default=1000, type=int, help="导出行数上限 (默认1000)")
def export_cmd(fmt: str, limit: int) -> None:
    """导出岗位数据为 CSV 或 JSON。"""
    if not cmd_export(format=fmt, limit=limit):
        sys.exit(1)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main() -> None:
    try:
        cli()
    except KeyboardInterrupt:
        console.print("\n[dim]已中断。[/dim]")
        sys.exit(130)
    except click.exceptions.Abort:
        console.print("\n[dim]已中断。[/dim]")
        sys.exit(130)


if __name__ == "__main__":
    main()
