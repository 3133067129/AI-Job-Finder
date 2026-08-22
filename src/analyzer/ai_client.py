"""AI client for job analysis — supports Anthropic (Claude) and DeepSeek (native API with web_search).

DeepSeek calls use the OpenAI SDK pointed at https://api.deepseek.com/v1 with the
web_search tool enabled, so the AI searches for company information itself.
Anthropic calls fall back to DuckDuckGo pre-search.
"""

from __future__ import annotations

import asyncio
import json
import random
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from anthropic import Anthropic
from anthropic.types import TextBlock
from openai import OpenAI

from src.config import get_api_key, get_config
from src.storage.database import Database
from src.storage.models import JobAnalysis
from src.analyzer.prompts import SYSTEM_PROMPT, build_user_prompt


# ---------------------------------------------------------------------------
# Provider → default base URL mapping
# ---------------------------------------------------------------------------
PROVIDER_BASE_URLS: dict[str, str] = {
    "anthropic": "https://api.anthropic.com",
    "deepseek": "https://api.deepseek.com/v1",  # native API (not /anthropic)
}


def _create_client(config):
    """Create a client for the configured provider.

    Returns (provider_name, client) — DeepSeek gets an OpenAI client,
    Anthropic gets an Anthropic client.
    """
    analyzer_cfg = config.analyzer
    provider = analyzer_cfg.provider
    api_key = get_api_key(provider)
    base_url = analyzer_cfg.api_base_url or PROVIDER_BASE_URLS.get(provider, "")

    # Explicit 180s timeout — SDK defaults (600s) let a hung request stall a
    # batch run for 10 minutes per retry.
    request_timeout = 180.0

    if provider == "deepseek":
        client = OpenAI(api_key=api_key, base_url=base_url, timeout=request_timeout)
    else:
        if base_url:
            client = Anthropic(api_key=api_key, base_url=base_url, timeout=request_timeout)
        else:
            client = Anthropic(api_key=api_key, timeout=request_timeout)
    return provider, client


# ---------------------------------------------------------------------------
# DeepSeek web_search call (OpenAI SDK)
# ---------------------------------------------------------------------------
def _call_deepseek(
    client: OpenAI,
    model: str,
    system_prompt: str,
    user_prompt: str,
    enable_search: bool = False,
) -> str:
    """Call DeepSeek native API. Optionally enable web_search."""
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    kwargs: dict[str, Any] = dict(
        model=model,
        messages=messages,
        max_tokens=8000,
    )
    if enable_search:
        kwargs["extra_body"] = {"enable_search": True}

    response = client.chat.completions.create(**kwargs)

    content = response.choices[0].message.content
    return content if content else ""


# ---------------------------------------------------------------------------
# Step 1: Focused company search (DeepSeek)
# ---------------------------------------------------------------------------
def _deepseek_search_company(client: OpenAI, model: str, company_name: str) -> str:
    """Run a focused web-search call to find company information.

    This is a small, fast call dedicated entirely to searching — separate
    from the large analysis call — so the model has full token budget to
    search thoroughly before any analysis begins.
    """
    search_system = (
        "你是一个专业的企业信息搜索助手。你的唯一任务就是使用联网搜索功能，"
        "查找目标公司的真实信息。本次调用可以联网搜索一次，请尽量全面地列出"
        "搜索到的所有事实。不要推测，不要编造。如果某项信息确实搜不到，标注'未查到'。"
    )

    search_prompt = (
        f'请搜索公司"{company_name}"的以下信息，尽可能找到真实数据：\n\n'
        f"1. 公司全称、成立时间、注册资本、实缴资本\n"
        f"2. 员工规模（参保人数）、生产基地规模\n"
        f"3. 主营业务与核心产品\n"
        f"4. 主要客户与合作伙伴\n"
        f"5. 行业资质、荣誉、认证\n"
        f"6. 近期新闻与招聘动态\n"
        f"7. 在BOSS直聘/天眼查/企查查上的公司主页信息\n\n"
        f"请直接列出搜索到的所有事实。不要总结，不要评价，只列事实。"
    )

    print(f"  [AI] 🔍 Searching company: {company_name}...")
    raw = _call_deepseek(client, model, search_system, search_prompt, enable_search=True)

    if raw:
        # Estimate result quality
        lines = [l for l in raw.split("\n") if l.strip()]
        print(f"  [AI] 🔍 Search complete: {len(raw)} chars, {len(lines)} lines")
    else:
        print(f"  [AI] ⚠️  Search returned empty for: {company_name}")

    return raw


# ---------------------------------------------------------------------------
# Anthropic call (existing path, with DuckDuckGo pre-research fallback)
# ---------------------------------------------------------------------------
def _research_company(company_name: str) -> str:
    """Search the web for company information via DuckDuckGo.

    Only used as a fallback for the Anthropic provider (no native web_search).
    """
    if not company_name:
        return ""

    try:
        from ddgs import DDGS
    except ImportError:
        print("  [AI] ⚠️ ddgs not installed; skipping company research.")
        return ""

    queries = [
        f"{company_name} 公司 企业信息 招聘",
        f"{company_name} 注册资本 员工 规模",
    ]

    snippets: list[str] = []
    seen_urls: set[str] = set()

    try:
        with DDGS() as ddgs:
            for query in queries:
                try:
                    results = list(ddgs.text(query, max_results=5))
                    for r in results:
                        url = r.get("href", "")
                        if url in seen_urls:
                            continue
                        seen_urls.add(url)
                        title = r.get("title", "")
                        body = r.get("body", "")
                        if body:
                            snippets.append(f"- **{title}**: {body}")
                except Exception:
                    continue
    except Exception as e:
        print(f"  [AI] ⚠️ Company research failed: {e}")
        return ""

    if snippets:
        result = "从网络搜索到的信息：\n\n" + "\n".join(snippets[:10])
        return result
    return ""


def _call_anthropic(
    client: Anthropic,
    model: str,
    system_prompt: str,
    user_prompt: str,
) -> str:
    """Call Anthropic Messages API and return text content."""
    response = client.messages.create(
        model=model,
        max_tokens=8000,
        system=system_prompt,
        messages=[{"role": "user", "content": user_prompt}],
    )

    text_parts = [
        block.text for block in response.content
        if isinstance(block, TextBlock)
    ]
    return "\n".join(text_parts) if text_parts else ""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _build_all_jobs_summary(db: Database) -> str:
    """Build a compact summary table of all jobs for cross-job comparison."""
    rows = db.list_jobs(limit=200, sort_by="fetched_at")
    if len(rows) <= 1:
        return "（仅有 1 个岗位，与行业同类岗位一般水平对比即可）"

    lines = [
        f"共 {len(rows)} 个岗位，请在做此岗位分析时与以下所有岗位对比：",
        "",
        "| # | 岗位名称 | 公司 | 薪资 | 地点 | 经验 |",
        "|---|----------|------|------|------|------|",
    ]
    for i, row in enumerate(rows, 1):
        title = (row.get("title") or "")[:14]
        company = (row.get("company_name") or "")[:10]
        salary = (row.get("salary") or "-")[:10]
        location = (row.get("location") or "")[:6]
        exp = (row.get("experience") or "")[:6]
        lines.append(f"| {i} | {title} | {company} | {salary} | {location} | {exp} |")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def _is_retryable(exc: Exception) -> bool:
    """Whether retrying the AI call could plausibly succeed.

    Non-retryable failures:
    - SQLite lock contention (not an AI problem — retrying just burns quota)
    - Validation/parse errors (deterministic — same input, same failure)
    - 4xx API errors (bad request, auth, quota) except 408/429
    """
    msg = str(exc).lower()
    if "database is locked" in msg:
        return False
    if exc.__class__.__name__ == "ValidationError":
        return False
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    if isinstance(status, int) and 400 <= status < 500 and status not in (408, 429):
        return False
    return True


def analyze_job(job_id: int, other_jobs_context: str | None = None) -> JobAnalysis | None:
    """Run AI detailed analysis for a single job.

    DeepSeek: two-step approach — (1) focused web-search call, then
              (2) analysis call fed with search results. This gives the
              model full token budget to search thoroughly.
    Anthropic: DuckDuckGo pre-research (no native web_search).

    Args:
        other_jobs_context: Pre-built cross-job comparison summary. Building
            it is O(n) per job, so batch callers should build it once and pass
            it in. When None, it is built here (single-job callers).
    """
    config = get_config()
    provider, client = _create_client(config)
    model = config.analyzer.model
    max_retries = config.analyzer.max_retries

    # Fetch job data
    with Database() as db:
        job = db.get_job(job_id)
        if job is None:
            print(f"  [AI] Job {job_id} not found.")
            return None

        # Check cache — only trust analyses with real content. A raw_response
        # alone is NOT a validity signal: failed JSON parses used to persist
        # raw text with match_score=0 (poisoned cache, see history).
        if config.analyzer.cache_results:
            cached = db.get_analysis(job_id)
            if cached and (cached.match_score > 0 or cached.pros or cached.company_analysis):
                print(f"  [AI] Using cached analysis for job {job_id}")
                return cached

        if other_jobs_context is None:
            other_jobs_context = _build_all_jobs_summary(db)

        company = db.get_company(job.company_name)
        industry = company.industry if company else ""
        scale = company.scale if company else ""
        financing = company.financing if company else ""

        # ---- Step 1: Company research (time-based cache, 7 days) ----
        # Reuse stored research when fresh; only re-search when it's stale,
        # missing, or caching is disabled. Previously every analysis triggered
        # a full re-search (~2x API cost on batch runs).
        company_research = ""
        if config.analyzer.cache_results and company and company.ai_summary and company.researched_at:
            try:
                age = datetime.now(timezone.utc) - company.researched_at
            except TypeError:
                age = timedelta(days=999)  # unparseable timestamp → refresh
            if age < timedelta(days=7):
                company_research = company.ai_summary
                print(f"  [AI] Using cached research for {job.company_name}")

        if not company_research:
            print(f"  [AI] 🔍 Researching company: {job.company_name}...")
            if provider == "deepseek":
                company_research = _deepseek_search_company(client, model, job.company_name)
            else:
                company_research = _research_company(job.company_name)
            if company_research:
                try:
                    from src.storage.models import Company
                    db.upsert_company(Company(
                        name=job.company_name,
                        industry=industry,
                        scale=scale,
                        financing=financing,
                        ai_summary=company_research,
                        researched_at=datetime.now(timezone.utc),
                    ))
                except Exception:
                    pass

        # Build user profile context
        profile = config.user_profile
        skills_str = ", ".join(profile.skills) if profile.skills else ""
        roles_str = ", ".join(profile.target_roles) if profile.target_roles else ""
        cities_str = ", ".join(profile.preferred_cities) if profile.preferred_cities else ""

    user_prompt = build_user_prompt(
        title=job.title,
        company_name=job.company_name,
        salary=job.salary,
        location=job.location,
        experience=job.experience,
        education=job.education,
        platform_url=job.platform_url,
        description=job.description,
        industry=industry,
        scale=scale,
        financing=financing,
        company_summary="",
        company_research=company_research,
        skills=skills_str,
        target_roles=roles_str,
        expected_salary=profile.expected_salary,
        preferred_cities=cities_str,
        resume_summary=profile.resume_summary,
        other_jobs_context=other_jobs_context,
        use_web_search=False,  # search already done, feed results instead
    )

    # Call AI with retries
    for attempt in range(1, max_retries + 1):
        try:
            label = "📝 analyze" if provider == "deepseek" else "API"
            print(f"  [AI] Analyzing job {job_id} ({job.title[:30]}...) — attempt {attempt} [{label}]")

            if provider == "deepseek":
                raw_text = _call_deepseek(client, model, SYSTEM_PROMPT, user_prompt, enable_search=False)
            else:
                raw_text = _call_anthropic(client, model, SYSTEM_PROMPT, user_prompt)

            if not raw_text:
                raise RuntimeError("Empty response from AI")

            analysis = _parse_analysis(job_id, raw_text)
            if analysis is None:
                # Parse failures are deterministic — retrying the same API call
                # would just burn quota. Skip the job; it stays "unanalyzed"
                # and will be retried on the next run.
                print(f"  [AI] ❌ Job {job_id} response could not be parsed — skipping (will retry next run)")
                return None

            # Persist only valid analyses (never poison the cache with failures)
            with Database() as db:
                db.upsert_analysis(analysis)

            print(f"  [AI] ✅ Job {job_id} analyzed — match score: {analysis.match_score}")
            return analysis

        except Exception as exc:
            if not _is_retryable(exc):
                print(f"  [AI] ❌ Non-retryable error for job {job_id}: {exc}")
                return None
            print(f"  [AI] ⚠️  Attempt {attempt}/{max_retries} failed for job {job_id}: {exc}")
            if attempt < max_retries:
                wait = (2 ** attempt) + random.uniform(0, 1)
                print(f"  [AI] Retrying in {wait:.1f}s...")
                time.sleep(wait)
            else:
                print(f"  [AI] ❌ All retries exhausted for job {job_id}")

    return None


def analyze_all_jobs(force: bool = False) -> list[JobAnalysis]:
    """Analyze jobs.

    Args:
        force: If True, analyze ALL jobs (not just unanalyzed ones).
    """
    config = get_config()
    with Database() as db:
        if force:
            job_ids = db.get_all_job_ids()
        else:
            job_ids = db.get_unanalyzed_job_ids()

    if not job_ids:
        print("  [AI] All jobs have already been analyzed.")
        return []

    label = "re-analyzing all" if force else "unanalyzed"
    print(f"  [AI] Found {len(job_ids)} jobs ({label}).")
    results: list[JobAnalysis] = []

    # Build the cross-job comparison context once — it is identical for every
    # job, and building it runs a 3-table JOIN per call (O(n²) when per-job).
    with Database() as db:
        all_jobs_context = _build_all_jobs_summary(db)

    sem = asyncio.Semaphore(config.analyzer.max_concurrent)

    async def _analyze_one(jid: int) -> JobAnalysis | None:
        async with sem:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(
                None, analyze_job, jid, all_jobs_context
            )

    async def _run_all() -> list[JobAnalysis]:
        tasks = [_analyze_one(jid) for jid in job_ids]
        gathered = await asyncio.gather(*tasks, return_exceptions=True)
        return [
            r for r in gathered
            if r is not None and not isinstance(r, Exception)
        ]

    try:
        results = asyncio.run(_run_all())
    except Exception as exc:
        print(f"  [AI] Batch analysis error: {exc}")

    return results


# ---------------------------------------------------------------------------
# Response parsing
# ---------------------------------------------------------------------------
def _parse_analysis(job_id: int, raw_text: str) -> JobAnalysis:
    """Extract structured analysis from the AI's raw response text."""

    # Try to find a JSON block
    json_str = raw_text
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw_text)
    if fence_match:
        json_str = fence_match.group(1).strip()
    else:
        brace_start = json_str.find("{")
        brace_end = json_str.rfind("}")
        if brace_start != -1 and brace_end != -1:
            json_str = json_str[brace_start:brace_end + 1]

    try:
        data: dict[str, Any] = json.loads(json_str)
    except json.JSONDecodeError:
        print(f"  [AI] ⚠️  Could not parse JSON from response — treating as failed analysis")
        return None

    # Extract keywords
    keywords = data.get("keywords", [])
    if isinstance(keywords, list):
        keywords_str = json.dumps(keywords, ensure_ascii=False)
    else:
        keywords_str = json.dumps([], ensure_ascii=False)

    # Helper: safe string extraction
    def _s(key: str) -> str:
        return str(data.get(key, "")).strip()

    # match_score is the only numeric field — LLM output is unreliable here
    # ("85分", "65.5", null, or out-of-range). Parse defensively, clamp to 0-100.
    try:
        raw_score = data.get("match_score", 0)
        match_score = int(float(raw_score)) if raw_score not in (None, "") else 0
        match_score = max(0, min(100, match_score))
    except (TypeError, ValueError):
        print(f"  [AI] ⚠️  Invalid match_score {raw_score!r} — defaulting to 0")
        match_score = 0

    return JobAnalysis(
        job_id=job_id,
        match_score=match_score,
        pros=_s("pros"),
        cons=_s("cons"),
        keywords=keywords_str,
        fit_reason=_s("fit_reason"),
        # ---- 6-dimension fields ----
        company_analysis=_s("company_analysis"),
        job_analysis=_s("job_analysis"),
        match_detail=_s("match_detail"),
        comparison=_s("comparison"),
        action_advice=_s("action_advice"),
        summary=_s("summary"),
        # ----
        raw_response=raw_text,
    )
