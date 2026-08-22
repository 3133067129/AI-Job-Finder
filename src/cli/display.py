"""Rich-based table and panel rendering for the CLI."""

from __future__ import annotations

from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

console = Console()


# ---------------------------------------------------------------------------
# Status styling
# ---------------------------------------------------------------------------
STATUS_STYLES: dict[str, str] = {
    "not_applied": "dim white",
    "applied": "bold yellow",
    "interview": "bold cyan",
    "offer": "bold green",
    "accepted": "bold bright_green",
    "rejected": "red",
}

STATUS_LABELS: dict[str, str] = {
    "not_applied": "未投递",
    "applied": "已投递",
    "interview": "面试中",
    "offer": "已Offer",
    "accepted": "已入职",
    "rejected": "已拒",
}


def _status_text(status: str) -> Text:
    style = STATUS_STYLES.get(status, "white")
    label = STATUS_LABELS.get(status, status)
    return Text(label, style=style)


# ---------------------------------------------------------------------------
# Job list table
# ---------------------------------------------------------------------------
def render_job_table(
    rows: list[dict[str, Any]],
    title: str = "岗位列表",
    show_index: bool = True,
) -> Table:
    """Render a Rich table of job listings."""
    table = Table(
        title=title,
        show_header=True,
        header_style="bold bright_blue",
        border_style="grey50",
    )

    if show_index:
        table.add_column("#", style="dim", width=4, no_wrap=True)
    table.add_column("岗位名称", style="bold", min_width=20)
    table.add_column("公司", min_width=14)
    table.add_column("薪资", style="green", min_width=10)
    table.add_column("地点", style="cyan", min_width=8)
    table.add_column("匹配度", style="magenta", width=7, justify="center")
    table.add_column("状态", width=8, justify="center")
    table.add_column("链接", style="underline blue", min_width=20)

    for i, row in enumerate(rows, 1):
        status = row.get("app_status") or "not_applied"
        match_score = row.get("match_score")
        score_str = str(match_score) if match_score is not None else "-"
        url = row.get("platform_url", "")
        seq = row.get("seq")
        seq_str = str(seq) if seq is not None else str(i)

        row_data = [
            Text(seq_str, style="dim"),
            Text(row.get("title", "")[:40]),
            Text(row.get("company_name", "")[:20]),
            Text(row.get("salary", "-")),
            Text(row.get("location", "-")),
            Text(score_str),
            _status_text(status),
            Text(url[:45] + ("..." if len(url) > 45 else "")) if url else Text("-", style="dim"),
        ]

        if not show_index:
            row_data = row_data[1:]

        # Row styling by status
        row_style = None
        if status == "interview":
            row_style = "bold"
        elif status == "offer":
            row_style = "bold green"
        elif status == "rejected":
            row_style = "dim"

        table.add_row(*row_data, style=row_style)

    return table


# ---------------------------------------------------------------------------
# Stats panel
# ---------------------------------------------------------------------------
def render_stats(stats: dict[str, int]) -> Panel:
    """Render a statistics summary panel."""
    total = stats.get("total_jobs", 0)
    applied = stats.get("applied", 0)
    interview = stats.get("interview", 0)
    offer = stats.get("offer", 0)
    accepted = stats.get("accepted", 0)
    rejected = stats.get("rejected", 0)
    unanalyzed = stats.get("unanalyzed", 0)

    content = Text()
    content.append(f"  总岗位数        ", style="bold")
    content.append(f"{total}\n")

    content.append(f"  已投递          ", style="bold yellow")
    pct = f" ({applied / total * 100:.1f}%)" if total > 0 else ""
    content.append(f"{applied}{pct}\n")

    content.append(f"  面试中          ", style="bold cyan")
    pct = f" ({interview / total * 100:.1f}%)" if total > 0 else ""
    content.append(f"{interview}{pct}\n")

    content.append(f"  Offer           ", style="bold green")
    pct = f" ({offer / total * 100:.1f}%)" if total > 0 else ""
    content.append(f"{offer}{pct}\n")

    content.append(f"  已入职          ", style="bold bright_green")
    content.append(f"{accepted}\n")

    content.append(f"  已拒            ", style="red")
    content.append(f"{rejected}\n")

    content.append(f"  待AI分析        ", style="dim")
    content.append(f"{unanalyzed}")

    return Panel(content, title="📊 投递统计", border_style="green")


# ---------------------------------------------------------------------------
# Log entries
# ---------------------------------------------------------------------------
def render_logs(logs: list[dict[str, Any]]) -> Table:
    """Render status-change log entries."""
    table = Table(
        title="📋 状态变更日志",
        show_header=True,
        header_style="bold bright_blue",
    )
    table.add_column("时间", style="dim", min_width=19)
    table.add_column("类型", width=8, justify="center")
    table.add_column("岗位", min_width=18)
    table.add_column("公司", min_width=12)
    table.add_column("变更", min_width=14)
    table.add_column("来源", width=6, justify="center")

    for log in logs:
        changed_at = log.get("changed_at", "")
        if changed_at and len(changed_at) >= 16:
            changed_at = changed_at[:16].replace("T", " ")

        old_s = log.get("old_status", "")
        new_s = log.get("new_status", "")

        if new_s == "job_added":
            log_type = Text("新增", style="bold green")
            change = Text("入库")
        elif old_s == "not_applied" and new_s == "applied":
            log_type = Text("投递", style="bold yellow")
            change = Text(f"{STATUS_LABELS.get(old_s, old_s)} → {STATUS_LABELS.get(new_s, new_s)}")
        else:
            log_type = Text("状态", style="bold cyan")
            change = Text(f"{STATUS_LABELS.get(old_s, old_s)} → {STATUS_LABELS.get(new_s, new_s)}")

        source = Text(log.get("source", "")[:6])

        table.add_row(
            changed_at,
            log_type,
            Text(log.get("title", "")[:25]),
            Text(log.get("company_name", "")[:18]),
            change,
            source,
        )

    return table


# ---------------------------------------------------------------------------
# Detail view
# ---------------------------------------------------------------------------
def render_job_detail(job: dict[str, Any], analysis: dict[str, Any] | None = None) -> Panel:
    """Render a single job's full detail as a panel."""
    content = Text()
    content.append("岗位: ", style="bold")
    content.append(f"{job.get('title', '-')}\n")
    content.append("公司: ", style="bold")
    content.append(f"{job.get('company_name', '-')}\n")
    content.append("薪资: ", style="bold green")
    content.append(f"{job.get('salary', '-')}\n")
    content.append("地点: ", style="bold cyan")
    content.append(f"{job.get('location', '-')}\n")
    content.append("经验: ", style="bold")
    content.append(f"{job.get('experience', '-')}\n")
    content.append("学历: ", style="bold")
    content.append(f"{job.get('education', '-')}\n")
    content.append("链接: ", style="bold")
    url = job.get("platform_url", "")
    content.append(f"{url}\n", style="underline blue")
    content.append("\n描述:\n", style="bold")
    desc = job.get("description", "无")[:500]
    content.append(f"{desc}\n", style="dim")

    if analysis:
        content.append("\n" + "─" * 60 + "\n")
        content.append("🤖 AI 深度分析（7维度）\n", style="bold bright_magenta")

        # Match score header (defensive: score may be "-", missing or non-numeric)
        raw_score = analysis.get("match_score", 0)
        try:
            match_score = int(raw_score)
        except (TypeError, ValueError):
            match_score = 0
            score_display, score_style = "—", "dim"
        else:
            score_display = f"{match_score}/100"
            score_style = "green" if match_score >= 70 else ("yellow" if match_score >= 40 else "red")
        content.append("\n综合匹配度: ", style="bold")
        content.append(f"{score_display}\n", style=score_style)

        # 1. Company analysis
        company = analysis.get("company_analysis", "")
        if company:
            content.append("\n━━━ 🏢 公司分析 ━━━\n", style="bold blue")
            content.append(f"{company}\n", style="dim")

        # 2. Job analysis
        job_a = analysis.get("job_analysis", "")
        if job_a:
            content.append("\n━━━ 📋 岗位分析 ━━━\n", style="bold cyan")
            content.append(f"{job_a}\n")

        # 3. Match detail
        match_d = analysis.get("match_detail", "")
        if match_d:
            content.append("\n━━━ 🎯 匹配度分析 ━━━\n", style="bold yellow")
            content.append(f"{match_d}\n")

        # 4. Comparison
        comp = analysis.get("comparison", "")
        if comp:
            content.append("\n━━━ 📊 岗位对比 ━━━\n", style="bold green")
            content.append(f"{comp}\n")

        # 5. Action advice
        advice = analysis.get("action_advice", "")
        if advice:
            content.append("\n━━━ 💡 行动建议 ━━━\n", style="bold bright_yellow")
            content.append(f"{advice}\n")

        # 6. Summary
        summary = analysis.get("summary", "")
        if summary:
            content.append("\n━━━ ✅ 总结 ━━━\n", style="bold bright_green")
            content.append(f"{summary}\n")

        # Legacy fields (kept for backward compat, shown if new fields are empty)
        if not company and not job_a:
            content.append(f"优势: {analysis.get('pros', '-')}\n", style="green")
            content.append(f"劣势: {analysis.get('cons', '-')}\n", style="red")
            content.append(f"关键词: {analysis.get('keywords', '[]')}\n", style="cyan")
            content.append(f"匹配理由: {analysis.get('fit_reason', '-')}\n")

        content.append("\n" + "─" * 60 + "\n")

    return Panel(content, title=f"#{job.get('seq', job.get('id', '?'))} {job.get('title', '?')}", border_style="blue")
