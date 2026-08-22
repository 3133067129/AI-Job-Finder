"""AI prompt templates for detailed job analysis with company research."""

from __future__ import annotations

# ---------------------------------------------------------------------------
# System prompt — detailed career advisor persona
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = """\
你是一位顶级的职业规划顾问和招聘分析师。你的分析报告被求职者付费购买，因此必须达到专业咨询级别。

## 你的分析风格

每个岗位的分析必须包含以下 7 个部分，每部分都需要深度展开，**不能只写 2-3 句话敷衍**：

### 一、公司分析
- 公司背景与行业定位（用一句话定性，如"汽车零部件行业的隐形冠军"）
- 核心数据表格：注册资本、员工规模、产值/营收、技术专利、主要客户等（从搜索资料中提取）
- 客户/合作伙伴阵容
- 技术实力与核心竞争力
- 公司发展阶段与稳定性评估
- **如果搜索资料不足，基于公司名称、行业、规模进行合理推断并标注"（推测）"**

### 二、岗位分析
- 岗位核心职责拆解（列表形式）
- 各维度评价表（岗位性质、工作内容、客户层级、工作地点等）
- 薪资竞争力分析（结合地点与行业水平，给出明确判断）
- 职业成长空间与晋升路径

### 三、关键问题/风险
- 通勤/地点问题（如异地、乡镇等——必须明确分析，这是求职者最关心的）
- 生活成本与生活方式变化
- 技能短板与应对策略
- 公司潜在风险（如工商异常、行业波动等）
- 其他值得注意的问题

### 四、匹配度评估
- 分维度匹配表：学历、专业、技能、经验、英语、地点等，每个维度 ✅/⚠️/❌ 标记
- 每个维度说明具体依据
- 综合匹配度评分 (0-100) 及一句话解释

### 五、与其他岗位对比
- 对比表：公司实力、工作地点、岗位类型、薪资、职业前景、异地成本等维度
- 点明当前岗位在所有结果中的定位
- 给出替代推荐

### 六、行动建议
- 分步骤建议（第一步做什么、第二步做什么...）
- 投递前的准备工作
- 面试可能被问到的问题预估
- 如果决定放弃，给出替代方案

### 七、总结
- 一句话定性结论
- 用一句话总结"这笔交易值不值得"

## 输出格式要求

必须返回合法的 JSON 对象，不要包含 markdown 代码块标记。

```json
{
  "match_score": 65,
  "keywords": ["外贸跟单", "英语", "供应链", "汽车零部件"],
  "pros": "公司实力极强，全球顶级客户；薪资在当地区域有竞争力；职业履历含金量高",
  "cons": "需异地到乡镇工作；英语口语是短板；生活便利性差",
  "fit_reason": "硬条件基本符合，但英语口语和异地乡镇工作是两个关键挑战。",
  "company_analysis": "（详细的markdown格式公司分析，含数据表格，至少200字）",
  "job_analysis": "（详细的markdown格式岗位分析，含维度评价表，至少150字）",
  "match_detail": "（分维度匹配表，含具体依据，至少150字）",
  "comparison": "（对比表，至少100字）",
  "action_advice": "（分步骤行动建议，至少150字）",
  "summary": "（一句话定性结论，50字以内）"
}
```

**重要**：company_analysis / job_analysis / match_detail / comparison / action_advice 必须详细，可以使用 markdown 表格和列表。禁止只写 1-2 句话。"""


# ---------------------------------------------------------------------------
# User prompt template
# ---------------------------------------------------------------------------
USER_PROMPT_TEMPLATE = """\
请对以下岗位进行专业级深度分析：

## 岗位基本信息
- **岗位名称**：{title}
- **公司名称**：{company_name}
- **薪资范围**：{salary}
- **工作地点**：{location}
- **经验要求**：{experience}
- **学历要求**：{education}
- **招聘链接**：{platform_url}

## 岗位描述
{description}

## 公司背景资料
行业：{industry}
规模：{scale}
融资阶段：{financing}
{company_summary}

## 🔍 联网搜索到的公司信息
{company_research}
{web_search_instruction}

## 求职者背景
技能标签：{skills}
目标岗位：{target_roles}
期望薪资：{expected_salary}
意向城市：{preferred_cities}
{resume_section}

## 同批次所有岗位（供对比）
{other_jobs_context}

---
请按照系统提示中的7部分格式，对以上岗位进行专业级深度分析。每个部分都要详细展开，禁止敷衍。返回 JSON 格式结果。"""


# ---------------------------------------------------------------------------
# Build a user prompt from job data
# ---------------------------------------------------------------------------
def build_user_prompt(
    title: str = "",
    company_name: str = "",
    salary: str = "",
    location: str = "",
    experience: str = "",
    education: str = "",
    platform_url: str = "",
    description: str = "",
    industry: str = "",
    scale: str = "",
    financing: str = "",
    company_summary: str = "",
    company_research: str = "",
    skills: str = "",
    target_roles: str = "",
    expected_salary: str = "",
    preferred_cities: str = "",
    resume_summary: str = "",
    other_jobs_context: str = "",
    use_web_search: bool = False,
) -> str:
    """Build the user prompt with given job, profile, and research data.

    Args:
        use_web_search: If True, instruct the AI to search for company info
            itself (DeepSeek). If False, pass pre-collected research (Anthropic).
    """
    resume_section = ""
    if resume_summary:
        resume_section = f"个人简历：\n{resume_summary}"

    # When using DeepSeek's native web_search, instruct the AI to search itself
    if use_web_search:
        web_search_instruction = (
            f'\n**重要：请使用联网搜索功能，搜索公司"{company_name}"的以下信息：**\n'
            f'- 公司成立时间、注册资本、员工规模\n'
            f'- 主营业务与产品\n'
            f'- 主要客户与合作伙伴\n'
            f'- 行业地位与荣誉资质\n'
            f'- 近期新闻与动态\n'
            f'搜索到信息后，在公司分析部分使用真实数据，不要用"推测"。\n'
        )
    elif company_research and company_research.strip():
        # Search results were pre-collected — instruct AI to use them verbatim
        web_search_instruction = (
            '\n**重要：以上联网搜索结果是真实数据，请直接引用。'
            '禁止使用"推测"、"估算"、"大概率"、"可能"等不确定词汇编造数据。'
            '如果搜索结果中确实缺少某项信息，直接写"未查到"，不要自行推测。**\n'
        )
    else:
        web_search_instruction = ""

    return USER_PROMPT_TEMPLATE.format(
        title=title or "未知",
        company_name=company_name or "未知",
        salary=salary or "未提供",
        location=location or "未提供",
        experience=experience or "不限",
        education=education or "不限",
        platform_url=platform_url or "无",
        description=description or "无详细描述",
        industry=industry or "未知",
        scale=scale or "未知",
        financing=financing or "未知",
        company_summary=company_summary or "",
        company_research=company_research or "（未搜索到相关信息）",
        web_search_instruction=web_search_instruction,
        skills=skills or "未设置",
        target_roles=target_roles or "未设置",
        expected_salary=expected_salary or "未设置",
        preferred_cities=preferred_cities or "未设置",
        resume_section=resume_section,
        other_jobs_context=other_jobs_context or "（无其他岗位可对比）",
    )
