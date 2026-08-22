"""CLI command implementations — called by the click entry point."""

from __future__ import annotations

import json
import csv as csv_module
import re
from collections import defaultdict
from datetime import datetime
from typing import Any

from src.cli.display import (
    console,
    render_job_detail,
    render_job_table,
    render_logs,
    render_stats,
)
from src.scraper.boss_zhipin import BossZhipinScraper
from src.scraper.api_scraper import BossZhipinAPIScraper
from src.scraper.zhilian import ZhilianScraper
from src.scraper.import_csv import import_csv
from src.analyzer.ai_client import analyze_job, analyze_all_jobs
from src.config import PROJECT_ROOT
from src.parser.resume_parser import parse_resume
from src.storage.database import Database
from src.storage.models import ApplicationStatus
from src.tracker.status import (
    apply_to_job,
    get_application,
    get_stats,
    get_recent_logs,
    update_status,
)


def _esc(text: Any) -> str:
    """Escape Rich markup metacharacters in user-provided text.

    Raw user content (job titles, file paths, keywords) interpolated into
    console.print markup strings raised MarkupError on ``[/`` sequences.
    """
    return str(text).replace("[", r"\[").replace("]", r"\]")


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------
def cmd_search(keyword: str, city: str = "", pages: int = 3, max_new: int = 5,
               crawl_all: bool = False,
               api_mode: str = "web",
               platform: str = "boss") -> bool:
    """Search for jobs and save them to the database.

    Stops after collecting *max_new* new jobs (jobs not already in the DB).
    When *crawl_all* is True, ignores page / max_new limits and fetches
    every available job for the keyword + city combination.

    Args:
        crawl_all: If True, crawl until hasMore=false (安全上限 50 页).
        api_mode: "web" (Playwright browser, default) or "api" (direct HTTP).
        platform: "boss" (BOSS直聘) or "zhaopin" (智联招聘).

    Returns:
        True on success (jobs inserted), False on failure.
    """
    platform_labels = {
        "boss": {"web": "BOSS/Web", "api": "BOSS/API"},
        "zhaopin": {"web": "Zhilian", "api": "Zhilian/API"},
    }
    labels = platform_labels.get(platform, platform_labels["boss"])
    mode_label = labels.get(api_mode, f"{platform}/{api_mode}")
    if crawl_all:
        mode_label += " --all"
    console.print(f"[bold][Search][/bold] {_esc(keyword)}"
                  + (f" @ {_esc(city)}" if city else "")
                  + f"  [dim]({_esc(mode_label)})[/dim]")

    # ── Preload existing job keys to avoid re-scraping known jobs ──
    # Key matches the DB dedup rule: (platform_url, title) when a URL is
    # present, else (title, company_name) — same-title jobs from different
    # companies with no URL must not be treated as duplicates.
    with Database() as db:
        rows = db.conn.execute(
            "SELECT platform_url, title, company_name FROM jobs"
        ).fetchall()
        existing_keys: set[tuple[str, str]] = {
            (r[0], r[1]) if r[0] else (r[1], r[2]) for r in rows
        }

    # ── Platform dispatch ──────────────────────────────────────────
    if platform == "zhaopin":
        scraper = ZhilianScraper()
    elif api_mode == "api":
        scraper = BossZhipinAPIScraper()
    else:
        scraper = BossZhipinScraper()

    try:
        jobs = scraper.search(
            keyword, city=city, pages=pages,
            max_new=max_new, existing_keys=existing_keys,
            crawl_all=crawl_all,
        )
    except Exception as exc:
        console.print(f"[red][ERROR][/red] Search failed: {_esc(exc)}")
        if platform == "zhaopin":
            console.print("[dim]Tip: 请保持浏览器窗口打开，扫描智联招聘二维码登录。[/dim]")
        else:
            console.print("[dim]Tip: Keep the browser window open and complete QR login.[/dim]")
        return False

    if not jobs:
        # Empty can mean "everything already in DB" OR "login failed /
        # anti-bot blocked" — don't claim one explanation (misleading).
        console.print(
            "[yellow][WARN][/yellow] 未获取到新岗位。可能原因：\n"
            "  1. 该关键词+城市没有更多结果，或结果已全部在数据库中\n"
            "  2. 登录失败 / 被反爬拦截（请查看上方日志）"
        )
        return False

    # scraper already filtered out duplicates — just insert
    # (insert_job returns None for duplicates, so new_count is accurate)
    new_count = 0
    with Database() as db:
        for job in jobs:
            jid = db.insert_job(job)
            if jid:
                new_count += 1
            # Ensure a company stub
            db.conn.execute(
                "INSERT OR IGNORE INTO companies (name) VALUES (?)",
                (job.company_name,),
            )
        db.conn.commit()

    if new_count < max_new:
        console.print(
            f"[green]✅ 搜索完成: 新增 {new_count} 个岗位 "
            f"（目标 {max_new} 个，该关键词结果已全部采集完）。[/green]"
        )
    else:
        console.print(
            f"[green]✅ 搜索完成: 新增 {new_count} 个岗位。[/green]"
        )

    # Show quick summary
    if new_count > 0:
        with Database() as db:
            recent = db.list_jobs(limit=min(new_count, 5), sort_by="fetched_at")
        table = render_job_table(recent, title="最新入库岗位", show_index=False)
        console.print(table)

    return True


# ---------------------------------------------------------------------------
# import (CSV)
# ---------------------------------------------------------------------------
def cmd_import(file_path: str) -> bool:
    """Import jobs from a CSV file."""
    console.print(f"[bold]📥 导入:[/bold] {_esc(file_path)}")

    try:
        jobs = import_csv(file_path)
    except FileNotFoundError:
        console.print(f"[red]❌ 文件不存在: {_esc(file_path)}[/red]")
        return False
    except ValueError as exc:
        console.print(f"[red]❌ CSV 格式错误: {_esc(exc)}[/red]")
        return False

    if not jobs:
        console.print("[yellow]⚠️  未从 CSV 中解析到有效岗位。[/yellow]")
        return False

    # insert_job returns None for duplicates — its dedup key now matches
    # the rest of the codebase (URL-less jobs dedup by title+company_name)
    new_count = 0
    with Database() as db:
        for job in jobs:
            jid = db.insert_job(job)
            if jid:
                new_count += 1
                db.conn.execute(
                    "INSERT OR IGNORE INTO companies (name) VALUES (?)",
                    (job.company_name,),
                )
        db.conn.commit()

    console.print(f"[green]✅ 导入完成: 新增 {new_count} 个岗位。[/green]")
    return True


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------
def cmd_list(status: str = "", sort_by: str = "fetched_at", limit: int = 50) -> bool:
    """List jobs in a table."""
    with Database() as db:
        rows = db.list_jobs(
            status=status if status else None,
            sort_by=sort_by,
            limit=limit,
        )

    if not rows:
        console.print("[yellow]📭 没有找到岗位。请先使用 search 或 import 命令添加。[/yellow]")
        return False

    table = render_job_table(rows, title=f"岗位列表 ({len(rows)} 个)")
    console.print(table)
    return True


# ---------------------------------------------------------------------------
# analyze
# ---------------------------------------------------------------------------
def _resolve_job(db: Database, num: int) -> tuple[int, dict | None]:
    """Resolve a user-facing number (seq or id) to a database job id.

    Returns (db_id, job_dict | None).
    """
    db_id = db.resolve_job_id(num)
    if db_id is None:
        return 0, None
    job = db.get_job(db_id)
    return db_id, job.model_dump() if job else None


def cmd_analyze(job_id: int, force: bool = False) -> bool:
    """Run AI analysis on a single job."""
    with Database() as db:
        resolved_id, job = _resolve_job(db, job_id)
        if resolved_id == 0:
            console.print(f"[red]❌ 未找到匹配的岗位: #{job_id}[/red]")
            return False
        job_id = resolved_id

    console.print(f"[bold]🤖 AI 分析:[/bold] #{job_id}")
    if job:
        console.print(f"   {_esc(job.get('title', '-'))} @ {_esc(job.get('company_name', '-'))}")

    if force:
        # Delete cached analysis so it's re-fetched
        with Database() as db:
            db.conn.execute("DELETE FROM job_analyses WHERE job_id = ?", (job_id,))
            db.conn.commit()
        console.print("[yellow]🗑️  已清除缓存，将重新分析。[/yellow]")

    result = analyze_job(job_id)
    if result is None:
        console.print("[red]❌ 分析失败。[/red]")
        return False

    with Database() as db:
        job = db.get_job(job_id)

    if job:
        job_dict = job.model_dump()
        analysis_dict = result.model_dump()
        panel = render_job_detail(job_dict, analysis_dict)
        console.print(panel)
    return True


def _fetch_analyzed_rows(job_ids: list[int]) -> list[dict[str, Any]]:
    """Fetch job rows with analysis data for a set of job IDs."""
    if not job_ids:
        return []
    with Database() as db:
        placeholders = ",".join("?" for _ in job_ids)
        rows = db.conn.execute(
            f"SELECT j.*, a.status AS app_status, ja.match_score "
            f"FROM jobs j "
            f"LEFT JOIN applications a ON j.id = a.job_id "
            f"LEFT JOIN job_analyses ja ON j.id = ja.job_id "
            f"WHERE j.id IN ({placeholders}) "
            f"ORDER BY j.seq, j.id",
            job_ids,
        ).fetchall()
        return [dict(r) for r in rows]


def cmd_analyze_all(force: bool = False, export: bool = False) -> bool:
    """Run AI analysis on all unanalyzed jobs.

    Modes:
      default    — analyze only unanalyzed jobs
      --force    — clear cached analyses, re-analyze ALL jobs
      --export   — export existing analyses to data/{城市}_{岗位}.md (no re-analysis)
    """
    console.print("[bold]🤖 AI 批量分析[/bold]")

    # ---- Path A: --force (re-analyze everything) ----
    if force:
        console.print("[yellow]⚠️  --force: 清除缓存并重新分析全部岗位。[/yellow]")

        with Database() as db:
            deleted = db.clear_all_analyses()
        console.print(f"[yellow]🗑️  已清除 {deleted} 条缓存分析。[/yellow]")

        results = analyze_all_jobs(force=True)
        if not results:
            return False

        console.print(f"\n[green]✅ 完成 {len(results)} 个岗位的分析。[/green]\n")
        rows = _fetch_analyzed_rows([r.job_id for r in results])
        if rows:
            table = render_job_table(rows, title="📊 AI 分析结果", show_index=True)
            console.print(table)

        if export:
            _export_analyses_markdown(rows)
        return True

    # ---- Path B: --export only (no analysis) ----
    if export:
        with Database() as db:
            rows = db.get_analyzed_jobs()
        if not rows:
            console.print("[yellow]📭 没有已分析的岗位可导出。[/yellow]")
            return False
        console.print(f"📊 已分析 {len(rows)} 个岗位")
        table = render_job_table(rows, title="📊 已有分析结果", show_index=True)
        console.print(table)
        _export_analyses_markdown(rows)
        return True

    # ---- Path C: default (analyze unanalyzed only) ----
    results = analyze_all_jobs(force=False)
    if not results:
        return False

    console.print(f"\n[green]✅ 完成 {len(results)} 个岗位的分析。[/green]\n")
    rows = _fetch_analyzed_rows([r.job_id for r in results])
    if rows:
        table = render_job_table(rows, title="📊 AI 分析结果", show_index=True)
        console.print(table)
    return True


# ---------------------------------------------------------------------------
# apply
# ---------------------------------------------------------------------------
def cmd_apply(job_id: int, resume: str = "") -> bool:
    """Mark a job as applied."""
    with Database() as db:
        resolved_id, _job = _resolve_job(db, job_id)
        if resolved_id == 0:
            console.print(f"[red]❌ 未找到匹配的岗位: #{job_id}[/red]")
            return False
        job_id = resolved_id
        job = db.get_job(job_id)
        if job is None:
            console.print(f"[red]❌ 岗位 #{job_id} 不存在。[/red]")
            return False

    app = apply_to_job(job_id, resume_version=resume)
    console.print(
        f"[green]✅ 已投递:[/green] {_esc(job.title)} @ {_esc(job.company_name)}\n"
        f"   状态: {app.status} | 时间: {app.updated_at}"
    )
    return True


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------
def cmd_status(job_id: int, new_status: str) -> bool:
    """Update application status for a job."""
    with Database() as db:
        resolved_id, _job = _resolve_job(db, job_id)
        if resolved_id == 0:
            console.print(f"[red]❌ 未找到匹配的岗位: #{job_id}[/red]")
            return False
        job_id = resolved_id
        job = db.get_job(job_id)
        if job is None:
            console.print(f"[red]❌ 岗位 #{job_id} 不存在。[/red]")
            return False

    result = update_status(job_id, new_status)
    if result is None:
        # Invalid status value — previously this failed silently
        # (update_status only printed to bare stdout, no CLI feedback)
        valid = ", ".join(s.value for s in ApplicationStatus)
        console.print(f"[red]❌ 无效状态: {_esc(new_status)}[/red]")
        console.print(f"[dim]可用状态: {valid}[/dim]")
        return False
    console.print(
        f"[green]✅ 状态更新:[/green] {_esc(job.title)} @ {_esc(job.company_name)}\n"
        f"   新状态: {_esc(new_status)}"
    )
    return True


# ---------------------------------------------------------------------------
# edit
# ---------------------------------------------------------------------------
def cmd_edit(job_id: int) -> bool:
    """Manual edit a job's fields or application status (interactive prompt)."""
    with Database() as db:
        resolved_id, _job = _resolve_job(db, job_id)
        if resolved_id == 0:
            console.print(f"[red]❌ 未找到匹配的岗位: #{job_id}[/red]")
            return False
        job_id = resolved_id
        job = db.get_job(job_id)
        if job is None:
            console.print(f"[red]❌ 岗位 #{job_id} 不存在。[/red]")
            return False

        app = db.get_application(job_id)

    # Show current
    job_dict = job.model_dump()
    panel = render_job_detail(
        job_dict,
        {"match_score": "-", "pros": "", "cons": "", "keywords": "[]", "fit_reason": ""},
    )
    console.print(panel)

    if app:
        console.print(f"当前状态: [bold]{app.status}[/bold]")

    console.print("\n[bold]可编辑字段 (直接回车跳过):[/bold]")

    try:
        new_title = input(f"  岗位名称 [{job.title}]: ").strip()
        new_salary = input(f"  薪资 [{job.salary}]: ").strip()
        new_location = input(f"  地点 [{job.location}]: ").strip()
        new_status = input(f"  状态 [{app.status if app else 'not_applied'}]: ").strip()
        new_notes = input(f"  备注 [{app.notes if app else ''}]: ").strip()
    except (EOFError, KeyboardInterrupt):
        console.print("\n[dim]已取消编辑。[/dim]")
        return

    updates = {}
    if new_title:
        updates["title"] = new_title
    if new_salary:
        updates["salary"] = new_salary
    if new_location:
        updates["location"] = new_location

    if updates:
        with Database() as db:
            db.update_job(job_id, **updates)
            console.print("[green]✅ 岗位信息已更新。[/green]")

    # Independent ifs — the old elif silently dropped notes when the user
    # edited both status and notes in one session
    if new_status and app:
        result = update_status(job_id, new_status)
        if result is None:
            console.print(f"[red]❌ 无效状态: {_esc(new_status)}[/red]")
        else:
            console.print("[green]✅ 状态已更新。[/green]")
    if new_notes and app:
        with Database() as db:
            db.update_application(job_id, app.status, notes=new_notes)
            console.print("[green]✅ 备注已更新。[/green]")
    return True


# ---------------------------------------------------------------------------
# stats
# ---------------------------------------------------------------------------
def cmd_stats() -> bool:
    """Show aggregate statistics."""
    stats = get_stats()
    panel = render_stats(stats)
    console.print(panel)
    return True


# ---------------------------------------------------------------------------
# logs
# ---------------------------------------------------------------------------
def cmd_logs(job_id: int = 0, days: int = 7) -> bool:
    """Show status change logs."""
    # job_id is pushed into the SQL query — filtering in Python after
    # LIMIT 50 silently dropped logs for jobs outside the recent window
    resolved_job_id: int | None = None
    if job_id:
        with Database() as db:
            resolved_id, _ = _resolve_job(db, job_id)
            if resolved_id:
                resolved_job_id = resolved_id
    logs = get_recent_logs(days=days, job_id=resolved_job_id)

    if not logs:
        console.print("[yellow]📭 最近无状态变更记录。[/yellow]")
        return False

    table = render_logs(logs)
    console.print(table)
    return True


# ---------------------------------------------------------------------------
# import-resume
# ---------------------------------------------------------------------------
def _resume_yaml_block(text: str) -> str:
    """Render resume text as a YAML literal block scalar (preserves newlines).

    The old flow did a full yaml.dump() of the config file, destroying every
    comment and reformatting the layout. Also, the previous single-quoted
    scalar FOLDED newlines into spaces, losing the resume's line structure.
    """
    indent = "  "
    body = text.rstrip("\n").splitlines()
    # Literal block scalar: content lines must be indented deeper than
    # the key line (which sits at 2 spaces under user_profile:).
    lines = [indent + "  " + (line if line else "") for line in body]
    return "  resume_summary: |\n" + "\n".join(lines)


def _write_resume_to_config(text: str) -> Path:
    """Write resume text into config.yaml, preserving everything else.

    Replaces only the ``resume_summary:`` value (or appends it under
    user_profile: if absent). Any keys AFTER the old resume_summary block
    are kept. A .bak backup is written first.
    """
    config_path = PROJECT_ROOT / "config.yaml"
    if not config_path.exists():
        config_path.write_text(
            "user_profile:\n" + _resume_yaml_block(text),
            encoding="utf-8",
        )
        return config_path

    import shutil

    shutil.copy2(config_path, config_path.with_suffix(".yaml.bak"))

    lines = config_path.read_text(encoding="utf-8").splitlines()
    idx = next(
        (i for i, l in enumerate(lines) if l.strip().startswith("resume_summary:")),
        None,
    )
    if idx is not None:
        # Skip the old value block — it runs until the next top-level key
        # (no leading whitespace) or end of file
        j = idx + 1
        while j < len(lines):
            s = lines[j].strip()
            if s and not s.startswith("#") and not lines[j][:1] in (" ", "\t"):
                break
            j += 1
        out = lines[:idx] + [_resume_yaml_block(text)] + lines[j:]
    else:
        out = list(lines)
        if not any(l.strip() == "user_profile:" for l in out):
            out.append("user_profile:")
        out.append(_resume_yaml_block(text))

    config_path.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
    return config_path


def cmd_import_resume(file_path: str, print_only: bool = False) -> bool:
    """Import a resume (PDF/TXT/MD) and store the text for AI analysis.

    Args:
        file_path: Path to the resume file.
        print_only: If True, only print the extracted text (don't save).

    Returns:
        True on success, False on failure.
    """
    try:
        text = parse_resume(file_path)
    except FileNotFoundError as exc:
        console.print(f"[red]❌ {_esc(exc)}[/red]")
        return False
    except ValueError as exc:
        console.print(f"[red]❌ {_esc(exc)}[/red]")
        return False

    if not text.strip():
        console.print("[red]❌ 未能从文件中提取到任何文本。[/red]")
        return False

    if print_only:
        console.print(f"\n[bold]📄 提取的简历文本 ({len(text)} 字符):[/bold]\n")
        console.print(text, markup=False)  # resume may contain "[/..." sequences
        return True

    # Replace only the resume_summary value in config.yaml (no full rewrite)
    config_path = _write_resume_to_config(text)

    console.print(
        f"[green]✅ 简历已导入: {len(text)} 字符[/green]\n"
        f"   已写入 {_esc(config_path)} → user_profile.resume_summary\n\n"
        f"[dim]后续 analyze / analyze-all 将自动使用简历内容评估匹配度。[/dim]"
    )
    return True


# ---------------------------------------------------------------------------
# delete
# ---------------------------------------------------------------------------
def cmd_delete(job_id: int = 0, delete_all: bool = False, force: bool = False) -> bool:
    """Delete jobs from the database.

    Args:
        job_id: Single job ID to delete (0 = not used).
        delete_all: If True, delete ALL jobs.
        force: Skip confirmation prompt.

    Returns:
        True on success, False on failure/cancellation.
    """
    with Database() as db:
        if delete_all:
            total = db.count_jobs()
            if total == 0:
                console.print("[yellow]📭 数据库中没有岗位，无需删除。[/yellow]")
                return False

            if not force:
                console.print(
                    f"[bold red]⚠️  即将删除全部 {total} 个岗位[/bold red] "
                    f"(包括关联的分析、投递记录和状态日志)"
                )
                try:
                    answer = input("确认删除? 输入 yes 继续: ").strip()
                except (EOFError, KeyboardInterrupt):
                    console.print("\n[dim]已取消。[/dim]")
                    return False
                if answer.lower() != "yes":
                    console.print("[dim]已取消删除。[/dim]")
                    return False

            # Delete all jobs (CASCADE handles child tables)
            db.conn.execute("DELETE FROM jobs")
            db.conn.commit()
            console.print(f"[green]✅ 已删除全部 {total} 个岗位。[/green]")
            return True

        # Delete single job by ID (resolved from seq or id)
        resolved_id, _job = _resolve_job(db, job_id)
        if resolved_id == 0:
            console.print(f"[red]❌ 未找到匹配的岗位: #{job_id}[/red]")
            return False
        job_id = resolved_id
        job = db.get_job(job_id)
        if job is None:
            console.print(f"[red]❌ 岗位 #{job_id} 不存在。[/red]")
            return False

        job_seq = job.seq

        if not force:
            console.print(
                f"[bold yellow]即将删除:[/bold yellow] #{job_seq} "
                f"{_esc(job.title)} @ {_esc(job.company_name)}"
            )
            try:
                answer = input("确认删除? (y/n): ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                console.print("\n[dim]已取消。[/dim]")
                return False
            if answer not in ("y", "yes"):
                console.print("[dim]已取消删除。[/dim]")
                return False

        db.delete_job(job_id)
        console.print(
            f"[green]✅ 已删除:[/green] #{job_seq} {_esc(job.title)} @ {_esc(job.company_name)}"
        )
        return True


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------
def _clean_markdown_cell(text: str) -> str:
    """Remove markdown formatting noise from AI analysis text.

    The AI returns content with its own # headings, **bold**, */- list markers,
    and horizontal rules. Since we wrap it in our own markdown structure,
    these nested markers create visual noise. This function strips them.
    """
    lines = text.split("\n")
    cleaned: list[str] = []

    for line in lines:
        stripped = line

        # Skip standalone horizontal rules (we add our own between sections)
        if stripped.strip() == "---":
            continue

        # Strip leading # marks (h1-h6) — keep the heading text
        stripped = re.sub(r"^#{1,6}\s*", "", stripped)

        # Remove **bold** markers
        stripped = stripped.replace("**", "")

        # Remove leading * or - list markers (but not table rows starting with |)
        stripped = re.sub(r"^\s*[\*\-]\s+", "", stripped)

        cleaned.append(stripped)

    result = "\n".join(cleaned)

    # Collapse 3+ consecutive blank lines into 2
    result = re.sub(r"\n{3,}", "\n\n", result)

    return result.strip()


def _sanitize_filename(name: str) -> str:
    """Replace characters unsafe for filenames with underscores."""
    return re.sub(r'[\\/:*?"<>|]', '_', name).strip().replace(' ', '_')


def _export_analyses_markdown(rows: list[dict[str, Any]]) -> None:
    """Export analyzed jobs to per-city+keyword markdown report files.

    Jobs are grouped by (location, search_keyword).  Each group is written
    to ``data/{city}_{keyword}.md`` — e.g. ``data/合肥_外贸跟单.md``.

    Cleans AI-generated markdown noise (#, **, * -, ---) from analysis
    content before writing.
    """
    # Export under the project's data/ dir — a CWD-relative "data" would
    # split reports away from the database when running from elsewhere
    export_dir = PROJECT_ROOT / "data"
    export_dir.mkdir(parents=True, exist_ok=True)

    # ── Group rows by (location, search_keyword) ─────────────────
    groups: defaultdict[tuple[str, str], list[dict[str, Any]]] = \
        defaultdict(list)
    for row in rows:
        loc = (row.get("location") or "").strip()
        kw = (row.get("search_keyword") or "").strip()
        groups[(loc, kw)].append(row)

    if not groups:
        console.print("[yellow]📭 没有可导出的分析数据。[/yellow]")
        return

    now_str = datetime.now().strftime('%Y-%m-%d %H:%M')
    files_written: list[str] = []

    with Database() as db:
        for (location, keyword), group_rows in sorted(
            groups.items(), key=lambda x: f"{x[0][0]}_{x[0][1]}"
        ):
            # ── Build filename ──────────────────────────────────
            city_part = _sanitize_filename(location) if location else "unknown"
            kw_part = _sanitize_filename(keyword) if keyword else "unknown"
            filename = f"{city_part}_{kw_part}.md"
            filepath = export_dir / filename

            lines = [
                f"# 🤖 AIJobFinder 岗位分析报告",
                "",
                f"**城市**: {location or '(未指定)'}　　**岗位**: {keyword or '(未指定)'}",
                f"生成时间：{now_str}",
                f"共 {len(group_rows)} 个岗位",
                "",
                "| # | 岗位 | 公司 | 薪资 | 地点 | 匹配度 |",
                "|---|------|------|------|------|--------|",
            ]
            for row in group_rows:
                seq = row.get("seq", "?")
                title = (row.get("title") or "")[:30]
                company = (row.get("company_name") or "")[:16]
                salary = (row.get("salary") or "-")[:14]
                jloc = (row.get("location") or "")[:8]
                score = row.get("match_score")
                score_str = str(score) if score is not None else "-"
                lines.append(
                    f"| {seq} | {title} | {company} | "
                    f"{salary} | {jloc} | {score_str} |"
                )

            lines.append("")
            lines.append("---")
            lines.append("")

            # ── Detail sections per job ──────────────────────────
            for row in group_rows:
                job_id = row.get("id")
                if not job_id:
                    continue
                analysis = db.get_analysis(job_id)
                if not analysis or not analysis.raw_response:
                    continue

                seq = row.get("seq", "?")
                title = row.get("title", "?")
                company = row.get("company_name", "?")

                lines.append(f"## #{seq} {title} @ {company}")
                lines.append("")

                platform_url = row.get("platform_url", "")
                if platform_url:
                    lines.append(f"[岗位链接]({platform_url})")
                    lines.append("")

                if analysis.company_analysis:
                    lines.append("### 🏢 公司分析")
                    lines.append(_clean_markdown_cell(analysis.company_analysis))
                    lines.append("")
                if analysis.job_analysis:
                    lines.append("### 📋 岗位分析")
                    lines.append(_clean_markdown_cell(analysis.job_analysis))
                    lines.append("")
                if analysis.match_detail:
                    lines.append("### 🎯 匹配度分析")
                    lines.append(_clean_markdown_cell(analysis.match_detail))
                    lines.append("")
                if analysis.comparison:
                    lines.append("### 📊 岗位对比")
                    lines.append(_clean_markdown_cell(analysis.comparison))
                    lines.append("")
                if analysis.action_advice:
                    lines.append("### 💡 行动建议")
                    lines.append(_clean_markdown_cell(analysis.action_advice))
                    lines.append("")
                if analysis.summary:
                    lines.append("### ✅ 总结")
                    lines.append(_clean_markdown_cell(analysis.summary))
                    lines.append("")

                lines.append("---")
                lines.append("")

            with open(filepath, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines))

            files_written.append(str(filepath))

    console.print(
        f"[green]📄 分析报告已导出 "
        f"({len(files_written)} 个文件):[/green]"
    )
    for fp in files_written:
        console.print(f"     {_esc(fp)}")


def cmd_export(format: str = "csv", limit: int = 1000) -> bool:
    """Export jobs data to a file."""
    with Database() as db:
        rows = db.list_jobs(limit=limit)

    if not rows:
        console.print("[yellow]📭 无数据可导出。[/yellow]")
        return False

    # Export under the project's data/ dir (CWD-independent, matches DB)
    export_dir = PROJECT_ROOT / "data"
    export_dir.mkdir(parents=True, exist_ok=True)

    if format == "csv":
        filepath = export_dir / "jobs_export.csv"
        # All columns, so CSV → import round-trips without data loss
        fieldnames = [
            "seq", "id", "title", "company_name", "salary", "location",
            "experience", "education", "description", "boss_name",
            "platform_url", "source", "search_keyword", "fetched_at",
            "app_status", "match_score",
        ]
        with open(filepath, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv_module.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                writer.writerow({
                    k: row.get(k, "") for k in fieldnames
                })
        console.print(f"[green]✅ 导出到: {filepath}[/green]")

    elif format == "json":
        filepath = export_dir / "jobs_export.json"
        with open(filepath, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, ensure_ascii=False, indent=2, default=str)
        console.print(f"[green]✅ 导出到: {filepath}[/green]")

    else:
        console.print(f"[red]❌ 不支持的格式: {_esc(format)} (支持 csv, json)[/red]")
        return False

    if len(rows) >= limit:
        console.print(
            f"[yellow]⚠️ 已达到 {limit} 条上限，可能存在更多数据未导出 "
            f"（可用 --limit 调大）。[/yellow]"
        )
    return True
