# CLAUDE.md

本文件为 Claude Code（claude.ai/code）在此仓库中工作时提供指导。

## 构建 / 安装 / 测试

```bash
# 首次安装
python -m venv .venv
.venv\Scripts\activate
pip install -e .
playwright install chromium

# 安装开发依赖并运行测试
pip install -e ".[dev]"
pytest tests/ -v

# 运行单个测试
pytest tests/test_database.py::TestJobOperations::test_insert_and_get_job -v
```

项目入口为 `python -m src.main <命令>`。此外，`pyproject.toml` 中注册了控制台脚本别名 `aijobfinder`。

## 架构

```
src/
├── main.py         # Click CLI 入口（13 个命令），Windows 下强制 UTF-8 编码
├── config.py       # Pydantic 配置模型，加载 config.yaml + .env
├── scraper/        # 多平台岗位爬取
│   ├── base.py     #   抽象基类，定义 search() / get_job_detail()
│   ├── boss_zhipin.py  #   BOSS直聘 Web 模式 — Playwright + stealth + 反机器人检测注入
│   ├── api_scraper.py  #   BOSS直聘 API 模式 — httpx 直连，继承 boss_zhipin.py 的解析
│   ├── zhilian.py      #   智联招聘 — Cookie 缓存复用 + 失效时 Playwright 扫码登录 + fe-api.zhaopin.com JSON API
│   ├── behavior.py     #   行为模拟（贝塞尔曲线鼠标轨迹、对数正态分布延迟）
│   ├── proxy.py        #   代理轮换 + 健康追踪
│   └── import_csv.py   #   CSV 兜底导入
├── analyzer/       # AI 岗位分析（7 维度）
│   ├── ai_client.py    #   双供应商：DeepSeek（OpenAI SDK @ api.deepseek.com/v1）+ Anthropic
│   └── prompts.py      #   系统提示词 + 用户提示词构建器
├── parser/         # 简历 PDF/TXT/MD → 纯文本（pypdf）
├── storage/        # SQLite 数据库（sqlite3）
│   ├── models.py       #   Pydantic 数据模型 + DDL 建表语句 + 行数据↔模型转换函数
│   └── database.py     #   数据库连接管理器 + 完整增删改查 + 增量迁移
├── tracker/        # 投递状态机 + 变更日志查询
└── cli/            # Rich 终端渲染（彩色表格、面板、统计）
```

## 关键设计决策

**多平台爬虫架构。** 所有平台爬虫实现 `BaseScraper`（ABC）的 `search()` 和 `get_job_detail()`。CLI 通过 `--platform` 参数分发：
- `boss` + `--api web` → `BossZhipinScraper`（Playwright 浏览器，~10s/页）
- `boss` + `--api api` → `BossZhipinAPIScraper`（httpx 直连 JSON API，~1s/页）
- `zhaopin` → `ZhilianScraper`（Playwright 扫码登录 → 提取 Cookie → httpx 直连 `fe-api.zhaopin.com/c/i/sou`）

BOSS直聘 API 模式爬虫继承 Web 爬虫以复用 JSON 解析逻辑（`_extract_job_list_from_json`、`_parse_api_item`）。智联招聘爬虫独立实现，因为 API 端点、返回字段名、登录流程均不同。

**平台数据混合存储。** 所有平台岗位存同一张 `jobs` 表，通过 `source` 字段区分：`boss_zhipin_web`、`boss_zhipin_api`、`zhilian_api`、`manual`、`csv_import`。`list`、`stats`、`analyze`、`export` 命令无需修改即可支持跨平台。

**智联招聘反爬机制（阿里云盾）。** 智联使用阿里云盾（`acw_tc` Cookie）而非 BOSS直聘的 warlockdata Service Worker。未登录时 `fe-api` 返回 `code=200` 但 `results=[]`。扫码登录后提取 `acw_tc`、`at`、`rt`、`x-zp-client-id` 等 Cookie 才能正常调 API。**Cookie 缓存复用**（`profiles/zhilian_api_cookies.json`）：`_ensure_cookies()` 先加载缓存并用真实 API 调用校验，有效则完全跳过浏览器；失效才重新扫码登录（BOSS直聘 API 模式同理，见 `api_scraper.py`）。智联的 `jl` 参数用数字城市代码（如 北京=530，见 `ZHILIAN_CITY_CODES`），未收录城市回退中文名。

**AI 两阶段分析（DeepSeek）。** `analyze_job()` 首先调用 `_deepseek_search_company()` —— 一次专用的纯联网搜索调用（`enable_search: true`）—— 收集公司真实信息。然后第二次、更大规模的分析调用基于搜索结果（搜索已关闭）生成 7 维度结构化 JSON 分析。Anthropic 路径退而使用 DuckDuckGo 预搜索（通过 `ddgs` 库），因为其不具备原生联网搜索能力。

- **公司搜索带时效缓存**：`companies.researched_at` 记录搜索时间，7 天内不重复搜索（`cache_results` 配置控制），避免批量分析时每次全量重搜。
- **分析结果缓存**：默认存 `job_analyses` 表；`--force` 先清除。**解析失败的响应不落库**（`_parse_analysis` 返回 None，岗位保持"未分析"状态下次重试）——失败结果曾被当作成功缓存，导致岗位永久停在 0 分。
- `match_score` 防御解析：LLM 输出非数字/越界时 clamp 到 0-100，不因单字段失败整份重试。
- 重试仅针对瞬时错误（超时/429/5xx）；4xx、校验错误、`database is locked` 不重试。

**SQLite WAL 模式 + 增量迁移。** `Database.__enter__` 设置 `PRAGMA journal_mode=WAL`、`PRAGMA foreign_keys=ON`、`PRAGMA busy_timeout=30000`（并发写等 30s 而非直接报锁）。数据库结构以 DDL 字符串定义在 `models.py` 中。`init_schema()` 先执行 `CREATE TABLE IF NOT EXISTS` DDL，然后遍历 `SCHEMA_MIGRATIONS` —— 一组 `ALTER TABLE` 语句 —— 仅静默忽略 "duplicate column" 错误，其他 `OperationalError` 视为真实故障重新抛出。**seq 列有 UNIQUE 索引**（`idx_jobs_seq_unique`）；初始化时若发现历史重复 seq（旧版非原子 `MAX(seq)+1` 造成）会按 id 自动重编号。外键级联删除（jobs → analyses, applications, status_logs）。时间戳统一存带时区 ISO 字符串（`datetime.now(timezone.utc).isoformat()`），日志按天过滤时用 `replace(changed_at,'T',' ')` 归一化后比较。

**岗位去重。** `insert_job()` 去重键：`platform_url` 非空时按 `(platform_url, title)`；**为空时按 `(title, company_name)`**（旧逻辑把无 URL 的同名不同公司岗位误判为重复而静默丢弃）。重复岗位返回 `None`（插入成功返回新 id）。`platform_url`/`title` 列有索引；`seq` 分配是 `MAX(seq)+1`，并发冲突时通过 UNIQUE 索引捕获 `IntegrityError` 重试。

**顺序编号。** 岗位面向用户使用 `seq` 字段（与自增 `id` 分离）。删除后，`_compact_job_seqs()` 将所有 seq 值重新连续编号。`resolve_job_id()` 先按 `seq` 查找，查不到则回退到 `id`。

**投递状态机。** `ApplicationStatus` 枚举定义允许的状态流转（`not_applied → applied → interview → offer → accepted/rejected`）。`update_status()` 会校验但不拒绝非标准流转 —— 警告后继续执行（有意设计，见"校验但不拒绝"）。每次状态变更记录到 `status_logs` 表，`source` 字段（`manual`/`auto`）由 `update_application(source=...)` 透传落库（旧版硬编码 `manual`，审计轨迹不可信）。CLI `status` 命令参数用 `click.Choice` 校验，无效状态直接拒绝（退出码 2）。

**配置分层。** Pydantic `AppConfig` 默认值 → `config.yaml` 覆盖 → API 密钥在 `.env` 中。`get_api_key()` 对 DeepSeek 若 `DEEPSEEK_API_KEY` 未设置，则回退读取 `ANTHROPIC_API_KEY`。`scraper.delay_min/delay_max` 被 `BehavioralMimicry.inter_page_delay()` 消费（页面间隔延迟的钳制范围）；`scraper.profile_dir` 被 `get_profiles_dir()` 消费（相对路径解析到项目根）。

**CLI 退出码与参数。** 所有命令失败时退出码非 0（`sys.exit(1)`，由 main.py 统一包装 cmd_* 返回值）；`search --api` 显式传参优先于 `config.yaml` 的 `api_mode` 默认值；导出（`export`/`analyze-all --export`）固定写入 `PROJECT_ROOT/data/`，与运行目录无关；`import-resume` 只替换 `config.yaml` 中 `resume_summary` 的值（YAML 字面量块，保留其余注释与格式），并先写 `.yaml.bak` 备份。
