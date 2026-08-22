# AIJobFinder — AI 求职助手

从 BOSS直聘 / 智联招聘 自动搜岗位 → AI 7维度深度分析匹配度 → 追踪投递状态，全在命令行完成。

> **🆕 新手？不会编程？** → 打开 [`GUIDE.md`](GUIDE.md) 看手把手教程，会复制粘贴就会用。

---

## 环境要求

- **Windows 10 / Windows 11**
- **Python 3.14+**
- **DeepSeek API Key**（[免费注册](https://platform.deepseek.com)）或 Anthropic API Key

---

## 快速开始（5 分钟）

```bash
# 1. 进入项目目录
cd AIJobFinder

# 2. 创建虚拟环境（只需一次）
python -m venv .venv
.venv\Scripts\activate

# 3. 安装依赖（只需一次）
pip install -e .
playwright install chromium

# 4. 设置 API Key（只需一次）
copy .env.example .env
# 用记事本打开 .env，填入你的 DeepSeek API Key

# 5. （可选）导入 PDF 简历，AI 分析更精准
python -m src.main import-resume "C:\Users\me\my_resume.pdf"

# 6. 开始使用！
python -m src.main search "Python后端" --city 上海
python -m src.main search "数据分析" --city 北京 --platform zhaopin   # 智联招聘
python -m src.main analyze-all
python -m src.main list --sort match_score
python -m src.main stats
```

---

## 搜岗位：多平台 + 双模式

### 支持平台

| 平台 | `--platform` | 说明 |
|------|-------------|------|
| **BOSS直聘**（默认） | `boss` | zhipin.com，Web + API 双模式 |
| **智联招聘** | `zhaopin` | zhaopin.com，扫码登录 + fe-api 直连 |

### 搜索模式

| 模式 | 命令 | 速度 | 反爬能力 | 适用场景 |
|------|------|------|----------|----------|
| **Web**（默认） | `--api web` | ~10s/页 | 完整浏览器反爬对抗 | 需要扫码登录、IP 信誉好 |
| **API**（推荐） | `--api api` | ~1s/页 | 绕过客户端反爬 | **Cookie 缓存复用**，扫码一次用很久 |

```bash
# BOSS直聘 — Web 模式（默认，Playwright 浏览器全流程）
python -m src.main search "外贸跟单" --city 合肥

# BOSS直聘 — API 模式（直连 HTTP，更快，Cookie 有效期内免登录）
python -m src.main search "外贸跟单" --city 合肥 --api api --pages 3

# 智联招聘 — API 模式（扫码登录 → fe-api 直连）
python -m src.main search "外贸跟单" --city 合肥 --platform zhaopin

# 智联招聘 — 全量爬取
python -m src.main search "数据分析" --city 北京 --platform zhaopin --all
```

> **API 模式原理：** 优先复用缓存的 Cookie（`profiles/` 下的 JSON 文件，启动时用真实 API 调用自动校验）→ 有效则完全不打开浏览器 → 用 `httpx` 直调各平台 JSON API → 完全绕过 Service Worker、行为评分、浏览器指纹等客户端反爬机制。Cookie 失效时才重新扫码登录（60s 超时）。
>
> **智联招聘特别说明：** 智联使用阿里云盾（acw_tc）防护，未登录时 API 返回空结果。扫码登录获取 Cookie 后自动缓存；同一城市代码（北京=530 等）在有效期内直接复用，不再要求每次扫码。

---

## 命令一览

| 命令 | 说明 | 示例 |
|------|------|------|
| `search` | 搜索岗位（BOSS直聘/智联），最多采集 5 个新岗位 | `search "前端" --city 北京 --platform zhaopin` |
| `import` | 从 CSV 导入岗位 | `import jobs.csv` |
| `import-resume` | 导入简历 (PDF/TXT/MD) | `import-resume resume.pdf` |
| `list` | 查看所有岗位（表格） | `list --sort match_score` |
| `analyze` | AI 7维度深度分析单个岗位 | `analyze 1 --force` |
| `analyze-all` | AI 批量分析（导出按城市+岗位分文件） | `analyze-all --force --export` |
| `apply` | 标记已投递 | `apply 1` |
| `status` | 更新投递状态 | `status 1 interview` |
| `edit` | 交互式编辑 | `edit 1` |
| `delete` | 删除测试岗位 | `delete --all` |
| `stats` | 投递统计面板 | `stats` |
| `logs` | 状态变更日志 | `logs --days 7` |
| `export` | 导出 CSV/JSON | `export --format csv` |

---

## AI 7维度深度分析

导入简历后，`analyze` / `analyze-all` 会对每个岗位进行 7 维度深度分析。
AI 会先**联网搜索公司真实信息**（通过 DeepSeek 原生联网功能），再基于搜到的真实数据做分析，拒绝推测编造。搜索结果缓存 7 天（同一公司不重复搜索，省 API 费用）；`--force` 跳过分析结果缓存。

| 维度 | 内容 |
|------|------|
| 🏢 公司分析 | 行业地位、注册资本、客户阵容、发展阶段、稳定性评估 |
| 📋 岗位分析 | 职责拆解、各维度评价、薪资竞争力、晋升路径 |
| ⚠️ 关键问题/风险 | 通勤地点、生活成本、技能短板、公司潜在风险 |
| 🎯 匹配度评估 | 学历/专业/技能/经验/英语/地点 分维度 ✅⚠️❌ 标记 + 综合评分 |
| 📊 岗位对比 | 在所有搜索结果中的排名、替代推荐 |
| 💡 行动建议 | 分步骤建议、投递准备、面试问题预估、备选方案 |
| ✅ 总结 | 一句话定性结论 |

**导出分析报告：**
```bash
# 分析所有岗位并导出（按"城市+岗位"分文件，含可点击的岗位链接）
python -m src.main analyze-all --force --export
# 文件保存在 data/{城市}_{岗位}.md，如 data/合肥_外贸跟单.md
```

**强制重新分析（跳过缓存）：**
```bash
python -m src.main analyze 1 --force
python -m src.main analyze-all --force
```

---

## 配置

编辑 `config.yaml`（可选，有默认值）：

```yaml
scraper:
  headless: false          # 首次建议 false（扫码登录），之后改 true
  max_pages: 3             # 每次搜索最大页数
  delay_min: 1.5           # 翻页间隔下限（秒，已生效）
  delay_max: 4.0           # 翻页间隔上限（秒，已生效）
  profile_dir: profiles    # Playwright 浏览器 profile 目录（相对项目根）
  browser_channel: msedge  # 浏览器: "msedge" | "chrome" | "" (playwright自带)
  api_mode: "web"          # "web" = 浏览器模式 | "api" = 直连HTTP（更快，推荐）
  # ── 代理（可选）──
  # proxy: "http://user:pass@host:port"  # 单代理
  # proxy_list:                          # 多代理轮换
  #   - "http://user1:pass1@host1:port"
  #   - "http://user2:pass2@host2:port"

analyzer:
  provider: deepseek       # "deepseek" 或 "anthropic"
  model: deepseek-v4-pro   # 模型名称
  max_concurrent: 3        # 并发分析数
  max_retries: 3           # 瞬时错误重试次数（确定性错误不重试）
  cache_results: true      # 分析结果缓存 + 公司搜索 7 天时效缓存

user_profile:
  skills: [Python, FastAPI]
  target_roles: [后端开发]
  expected_salary: 20k-35k
  preferred_cities: [上海, 北京]
  resume_summary: ""       # import-resume 命令自动填写
```

编辑 `.env`：

```
DEEPSEEK_API_KEY=sk-你的key
```

---

## 项目结构

```
AIJobFinder/
├── src/
│   ├── main.py              # CLI 入口
│   ├── config.py            # 配置管理
│   ├── scraper/             # 多平台爬虫
│   │   ├── boss_zhipin.py   #   BOSS直聘 Web 模式（Playwright + 反爬对抗）
│   │   ├── api_scraper.py   #   BOSS直聘 API 模式（httpx 直连，绕过客户端反爬）
│   │   ├── zhilian.py       #   智联招聘（扫码登录 + fe-api JSON API）
│   │   ├── behavior.py      #   行为模拟（贝塞尔鼠标、对数正态延迟）
│   │   └── proxy.py         #   代理管理（轮换 + 健康追踪）
│   ├── analyzer/            # AI 7维度分析 (DeepSeek / Claude)
│   ├── parser/              # PDF简历解析
│   ├── storage/             # SQLite 数据库
│   ├── tracker/             # 投递状态追踪
│   └── cli/                 # 终端界面 (Rich)
├── data/                    # SQLite数据库  & 分析报告({城市}_{岗位}.md)
├── tests/                   # 测试
└── GUIDE.md                 # 新手详细教程
```

---

## 运行测试

```bash
pip install -e ".[dev]"
pytest tests/ -v
```
