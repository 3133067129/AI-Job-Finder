# AIJobFinder 使用教程（新手向）

---

## 一、这个项目是干什么的？

简单来说，它帮你做四件事：

1. **自动找岗位** — 从 BOSS直聘、智联招聘 上搜索你感兴趣的岗位，存到本地
2. **导入你的简历** — 上传 PDF 简历，AI 基于你的真实经历分析匹配度
3. **AI 7维度深度分析** — 公司分析、岗位分析、关键问题/风险、匹配度打分、岗位对比、行动建议、总结
4. **记录投递进度** — 像记账一样，记录你投了哪些、哪些有面试、哪些拿到 Offer

> 就像你雇了一个小助手：帮你刷招聘网站、帮你读简历分析岗位合不合适、帮你记投递记录。

---

## 二、你需要准备什么？

### 硬件
- 一台 Windows 10 或 Windows 11 的电脑

### 软件（我来帮你装）
| 东西 | 说明 |
|------|------|
| Python 3.14 | 运行环境（就像一个翻译，帮电脑理解代码） |
| 一个 API Key | AI 的"钥匙"（在 DeepSeek 官网免费注册就能拿到） |

### 知识
- **不需要会编程！** 只要会打字、会复制粘贴就行。

---

## 三、一步一步安装

> 下面每个步骤，你只需要**复制命令 → 粘贴到黑窗口 → 按回车**。别担心看不懂，每步都有解释。

### 第一步：打开"终端"

按键盘上的 `Win + R`，输入 `cmd`，点确定。

会弹出一个黑色窗口，这就是"终端"。你接下来的命令都在这里输入。

```
（一个黑乎乎的窗口，有个光标在闪）
C:\Users\你的用户名>
```

这就是你操作电脑的"命令行界面"。不用怕，你只需要粘贴命令然后按回车。

---

### 第二步：进入项目文件夹

```bash
cd C:\Users\Administrator\Desktop\projects\AIJobFinder
```

> 这行命令的意思是"切换到 AIJobFinder 文件夹"。就像在文件管理器里双击进入一个文件夹。

输入后按回车，光标前面的路径会变成项目文件夹。

---

### 第三步：创建虚拟环境（只需做一次）

```bash
C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe -m venv .venv
```

> 这行命令的意思是"给这个项目单独建一个小房间，装它自己的工具"。为什么要这样做？因为不同项目可能需要不同版本的工具，放一起会打架。虚拟环境就是给每个项目一个独立的房间。

运行完没有提示就是成功了（黑窗口又回到光标闪烁状态）。

---

### 第四步：激活虚拟环境

```bash
.venv\Scripts\activate
```

> 这行命令的意思是"进入刚才建的那个小房间"。成功后你会看到光标前面多了个 `(.venv)`，像这样：
> ```
> (.venv) C:\Users\Administrator\Desktop\projects\AIJobFinder>
> ```
> **以后每次打开终端用这个项目，都要先执行这一步！**

---

### 第五步：安装依赖包（只需做一次）

```bash
pip install -e .
```

> 这行命令的意思是"下载安装所有需要的工具包"。就像你买了一个新手机，需要装各种 App 一样。这里会自动从网上下载 `click`、`rich`、`playwright`、`pypdf` 等工具包。

等待几分钟，看到 `Successfully installed ...` 就表示装好了。

---

### 第六步：安装浏览器驱动（只需做一次）

```bash
playwright install chromium
```

> BOSS直聘的网页比较复杂，需要一个"模拟浏览器"来访问。这行命令就是下载一个精简版 Chrome 浏览器，供程序后台使用。

等待下载完成（大约 2-3 分钟）。

---

### 第七步：设置 AI 的"钥匙"

在项目文件夹里，找到 `.env.example` 文件，把它**复制一份**，改名为 `.env`。

用记事本打开 `.env`，把里面的内容改成：

```
DEEPSEEK_API_KEY=sk-你的真实key
```

> 这个 Key 在哪里获取？去 [platform.deepseek.com](https://platform.deepseek.com) 注册账号，在"API Keys"页面创建一个 Key，复制过来。
>
> 不用担心费用，DeepSeek 很便宜，分析 100 个岗位大概花几毛钱。

**保存并关闭记事本。**

---

## 四、日常使用教程

安装只需做一次。下面是你**每次找工作时**会用到的命令。

---

### 4.1 导入你的简历（强烈推荐！）

在搜岗位之前，先把简历导进去。这样 AI 分析时会基于你的真实经历（项目经验、学历、工作履历），而不是只看几个技能标签。

```bash
python -m src.main import-resume "C:\Users\Administrator\Desktop\我的简历.pdf"
```

支持的格式：
- **PDF** — 最常见的简历格式
- **TXT** — 纯文本简历
- **MD** — Markdown 格式简历

**会发生什么？**
1. 程序读取你的 PDF，提取出文字
2. 保存到配置文件 `config.yaml` 中
3. 之后每次 `analyze` / `analyze-all` 都会自动带上简历内容

> **小提示：** 如果只想看看提取了什么内容（不保存），加 `--print`：
> ```bash
> python -m src.main import-resume resume.pdf --print
> ```
>
> 简历只用导入一次，换了简历再重新导入即可覆盖。

---

### 4.2 搜索岗位

本项目支持**两个招聘平台**和**两种搜索模式**：

#### 选择平台

| 平台 | 参数 | 说明 |
|------|------|------|
| **BOSS直聘**（默认） | 不加参数 | zhipin.com，老牌招聘网站 |
| **智联招聘** | `--platform zhaopin` | zhaopin.com，另一个主流招聘网站 |

#### 搜索模式

| 模式 | 命令 | 速度 | 特点 |
|------|------|------|------|
| **Web**（浏览器） | `--api web` | ~10s/页 | 完整浏览器，每次都要打开 |
| **API**（直连，推荐） | `--api api` | ~1s/页 | **首次扫码后不再弹浏览器！** |

---

#### BOSS直聘 — API 模式（推荐日常使用）：

```bash
python -m src.main search "外贸跟单" --city 合肥 --api api --pages 3
```

**会发生什么？**
1. **Cookie 还有效时**：不弹浏览器，直接用 httpx 直连 API 快速翻页（自动校验缓存）
2. **Cookie 失效时**：弹出一个浏览器窗口 → 自动导航到 BOSS直聘搜索页
3. 滚动或点击职位卡片触发登录弹窗 → 用手机 BOSS直聘 App **扫码登录（60秒内）**
4. 登录成功后程序自动提取 Cookie 并**缓存到本地** → 关闭浏览器 → 继续用 httpx 直连 API
5. 自动翻页、抓取岗位信息，**速度比 Web 模式快 5-10 倍**；下次运行只要 Cookie 有效就不再弹浏览器

#### 智联招聘 — API 模式（同样推荐）：

```bash
python -m src.main search "外贸跟单" --city 合肥 --platform zhaopin

# 智联也可以全量爬取所有页
python -m src.main search "数据分析" --city 北京 --platform zhaopin --all
```

**会发生什么？**
1. **Cookie 还有效时**：不弹浏览器，直接用 httpx 直连智联 API
2. **Cookie 失效时**：弹出一个浏览器窗口 → 自动导航到智联招聘搜索页 → 用手机**智联招聘 App 扫码登录**（60秒内）
3. 登录成功后程序自动提取 Cookie 并**缓存到本地** → 关闭浏览器 → 用 httpx 直连智联 API 快速翻页
4. 自动翻页、抓取岗位信息
5. 两个平台的岗位**存在一起**，`list` 命令能看到合并结果

#### BOSS直聘 — Web 模式（传统方式）：

```bash
python -m src.main search "外贸跟单" --city 合肥
```

用法和之前一样，每次搜索都会打开浏览器。首次需要扫码登录。

> **小提示**：
> - 可以改关键词，比如 `search "前端开发"`、`search "数据分析"`
> - 可以改城市，比如 `--city 北京`、`--city 深圳`
> - 可以改搜索页数上限，比如 `--pages 5`（最多翻 5 页，找到 5 个新岗位就停）
> - 用 `--platform zhaopin` 切换到智联招聘，搜到的岗位和 BOSS直聘的混在一起不冲突
> - **推荐设置**：在 `config.yaml` 中把 `api_mode: "web"` 改为 `api_mode: "api"`，之后每次自动用 API 模式

---

### 4.3 查看搜到的岗位

```bash
python -m src.main list
```

会显示一个漂亮的表格：

```
┌────┬──────────────────┬──────────┬──────────┬────────┬────────┬──────────┐
│ #  │ 岗位名称         │ 公司     │ 薪资     │ 地点   │ 匹配度 │ 状态     │
├────┼──────────────────┼──────────┼──────────┼────────┼────────┼──────────┤
│ 1  │ Python后端工程师  │ 某科技   │ 20k-35k  │ 上海   │   -    │ 未投递   │
│ 2  │ 数据分析师       │ 某数据   │ 30k-50k  │ 杭州   │   -    │ 未投递   │
└────┴──────────────────┴──────────┴──────────┴────────┴────────┴──────────┘
```

**常用变体：**

```bash
# 只看"已投递"的岗位
python -m src.main list --status applied

# 按 AI 评分从高到低排
python -m src.main list --sort match_score

# 只看前 10 个
python -m src.main list --limit 10
```

---

### 4.4 AI 7维度深度分析

AI 会先**联网搜索公司真实信息**（通过 DeepSeek 原生联网功能查天眼查/企查查/BOSS直聘），再基于搜到的真实数据做分析，拒绝推测编造。

```bash
# 分析第 1 号岗位
python -m src.main analyze 1

# 强制重新分析（不用缓存）
python -m src.main analyze 1 --force

# 批量分析所有还没分析过的岗位
python -m src.main analyze-all

# 强制重新分析全部岗位 + 导出 markdown 报告
python -m src.main analyze-all --force --export
```

`--export` 会在 `data/` 下按"城市+岗位"分文件生成分析报告（如 `data/合肥_外贸跟单.md`）。每个岗位带有可点击的招聘网站链接。

AI 会对每个岗位进行 7 个维度的深度分析：

```
┌─────────────────────────────────────────────────────────────┐
│ 岗位 #1                                                     │
├─────────────────────────────────────────────────────────────┤
│ 岗位: Python后端工程师                                       │
│ 公司: 某科技                                                 │
│ 薪资: 20k-35k                                                │
│ ─────────────────────────────────────────────────────────── │
│ 🤖 AI 深度分析（7维度）                                       │
│                                                             │
│ 综合匹配度: 85/100                                           │
│                                                             │
│ ━━━ 🏢 公司分析 ━━━                                         │
│ 2015年成立，注册资本5000万，客户包括腾讯字节...              │
│                                                             │
│ ━━━ 📋 岗位分析 ━━━                                         │
│ 核心技术栈Python/FastAPI/Docker，负责微服务架构...           │
│                                                             │
│ ━━━ ⚠️ 关键问题/风险 ━━━                                    │
│ 通勤距离12km单程40分钟；英语口语是短板...                    │
│                                                             │
│ ━━━ 🎯 匹配度评估 ━━━                                       │
│ 学历✅ 技能✅ 经验⚠️ 英语❌ 地点⚠️ → 综合 72/100           │
│                                                             │
│ ━━━ 📊 岗位对比 ━━━                                         │
│ 在15个搜索结果中排名第3，薪资竞争力强于80%的岗位...          │
│                                                             │
│ ━━━ 💡 行动建议 ━━━                                         │
│ 分步骤准备：① 背英语面试题 ② 整理微服务项目经验...          │
│                                                             │
│ ━━━ ✅ 总结 ━━━                                             │
│ 技术栈高度匹配，通勤可接受，推荐优先投递。                   │
└─────────────────────────────────────────────────────────────┘
```

> **提示**：AI 分析结果默认缓存（不重复分析，省 API 费用）。修改简历或想重新分析时加 `--force`。

---

### 4.5 记录投递状态

```bash
# 标记第 1 号岗位为"已投递"
python -m src.main apply 1

# 更新状态：第 1 号岗位进入了面试
python -m src.main status 1 interview

# 更新状态：拿到 Offer 了！
python -m src.main status 1 offer

# 更新状态：被拒了...
python -m src.main status 1 rejected
```

**所有可用的状态：**

| 状态 | 含义 | 什么时候用 |
|------|------|-----------|
| `not_applied` | 还没投 | 默认状态 |
| `applied` | 已投递 | 投了简历之后 |
| `interview` | 面试中 | 收到面试邀请 |
| `offer` | 拿到 Offer | 收到录用通知 |
| `accepted` | 已入职 | 确定去上班了 |
| `rejected` | 已拒 | 被拒或主动放弃 |

---

### 4.6 手动编辑（补充信息）

```bash
python -m src.main edit 1
```

会进入交互模式，可以一条一条修改：

```
岗位名称 [Python后端工程师]:        ← 直接回车 = 不修改
薪资 [20k-35k]: 25k-40k             ← 输入新值覆盖
地点 [上海]:                        ← 直接回车 = 不修改
状态 [applied]: interview           ← 改成面试状态
备注 []: HR说下周安排面试            ← 加个备注
```

> 光标在哪就改哪，不想改的直接按回车跳过。

---

### 4.7 删除测试岗位

测试搜了一大堆岗位？批量清理：

```bash
# 删除单个岗位（需确认）
python -m src.main delete 5

# 跳过确认直接删
python -m src.main delete 5 --force

# 删除全部岗位（需二次确认）
python -m src.main delete --all

# 删除全部，跳过确认
python -m src.main delete --all --force
```

> 删除岗位时，关联的 AI 分析、投递记录、状态日志也会自动清理。

---

### 4.8 查看统计数据

```bash
python -m src.main stats
```

```
┌─────────────────────────────────────┐
│ 📊 投递统计                          │
├──────────────────┬──────────────────┤
│ 总岗位数          │ 42               │
│ 已投递            │ 15 (35.7%)       │
│ 面试中            │ 3 (7.1%)         │
│ Offer             │ 1 (2.4%)         │
│ 已入职            │ 0                │
│ 已拒              │ 5                │
│ 待AI分析          │ 8                │
└──────────────────┴──────────────────┘
```

> 一眼看清求职进度，很有成就感。

---

### 4.9 查看变更日志

```bash
# 最近 7 天的记录
python -m src.main logs

# 最近 30 天的记录
python -m src.main logs --days 30

# 只看某个岗位
python -m src.main logs --job-id 3
```

```
┌─────────────────────┬────────┬──────────────────┬──────────┬───────────────┐
│ 时间                │ 类型   │ 岗位             │ 公司     │ 变更          │
├─────────────────────┼────────┼──────────────────┼──────────┼───────────────┤
│ 2026-06-17 14:32    │ 投递   │ Python后端工程师 │ 某科技   │ 未投递→已投递 │
│ 2026-06-17 15:01    │ 状态   │ 前端开发工程师   │ 某网络   │ 已投递→面试   │
│ 2026-06-18 09:15    │ 新增   │ 数据分析师       │ 某数据   │ 入库          │
└─────────────────────┴────────┴──────────────────┴──────────┴───────────────┘
```

> 你的"求职日记"，自动记录每次状态变化。

---

### 4.10 导出数据

```bash
# 导出为 Excel 可打开的 CSV 文件
python -m src.main export --format csv

# 导出为 JSON 文件（含完整 AI 分析）
python -m src.main export --format json
```

导出文件在 `data` 文件夹里。CSV 文件可以用 Excel 或 WPS 打开。

---

### 4.11 用 CSV 导入岗位

如果你有从其他地方整理的岗位信息，可以放到 CSV 文件里导入：

1. 用 Excel 创建一个表格，列名写：`title,company_name,salary,location,platform_url`
2. 保存为 CSV 格式
3. 运行：

```bash
python -m src.main import 你的文件.csv
```

---

## 五、每天使用的工作流

建议的日常流程：

```
第 0 步：（仅首次）导入简历
  → python -m src.main import-resume "C:\Users\me\resume.pdf"

第 1 步：搜索新岗位（API 模式，首次扫码后不弹浏览器）
  → BOSS直聘: python -m src.main search "Python后端" --city 上海 --api api
  → 智联招聘: python -m src.main search "Python后端" --city 上海 --platform zhaopin

第 2 步：看看搜到了什么
  → python -m src.main list

第 3 步：让 AI 7维度深度分析（联网搜索公司信息）
  → python -m src.main analyze-all --export

第 4 步：打开 data/ 文件夹，查看各城市的分析报告（如 合肥_外贸跟单.md）

第 5 步：按评分排序，挑好的投
  → python -m src.main list --sort match_score

第 6 步：投了一个，标记一下
  → python -m src.main apply 3

第 7 步：晚上看看统计
  → python -m src.main stats

第 8 步：看看最近的记录
  → python -m src.main logs
```

---

## 六、常见问题

### Q: 打开黑窗口输命令没反应？

确认光标前面有 `(.venv)`。如果没有，先执行：

```bash
cd C:\Users\Administrator\Desktop\projects\AIJobFinder
.venv\Scripts\activate
```

### Q: 搜索时浏览器弹出来不动了？

第一次使用需要登录招聘网站。浏览器窗口弹出后，用手机对应 App 扫码：
- **BOSS直聘**：用 BOSS直聘 App 扫码
- **智联招聘**：用智联招聘 App 扫码

登录成功后程序会自动继续。如果等了很久（超过 60 秒），关掉浏览器重试。

### Q: 搜索不到岗位？

- 检查关键词是否正确（可以先在招聘网站网页版搜一下试试）
- 减少页数试试：`--pages 1`
- 换个关键词试试
- 用 CSV 手动导入兜底（方法见 4.11）
- 如果你的 IP 被 BOSS直聘 临时封锁（返回 code-37），等待 12-24 小时后再试
- 智联招聘如果 API 返回空结果，可能是登录 Cookie 过期，程序会自动重新扫码登录，跟着提示扫码即可
- 如果有代理，在 `config.yaml` 中配置 `proxy` 可绕过 IP 封锁

### Q: API 模式提示登录失败？

API 模式只在 Cookie 失效时才会要求扫码登录。如果登录超时：
- 确保在 **60 秒内** 用手机对应 App 完成扫码
- 如果浏览器窗口反复跳转，关闭重试即可
- 登录成功后 Cookie 会缓存到 `profiles/` 目录，下次运行免登录

### Q: 智联招聘和 BOSS直聘的岗位混在一起吗？

是的。所有平台的岗位都存在同一个数据库里。`list`、`stats`、`analyze` 等命令自动涵盖所有平台。通过 `source` 字段可以在数据库里区分来源（`boss_zhipin_api` = BOSS直聘，`zhilian_api` = 智联招聘）。

### Q: AI 分析报错？

检查 `.env` 文件里的 API Key 是否正确：
```bash
type .env
```
确保显示 `DEEPSEEK_API_KEY=sk-...`（后面是一串字符）。

如果报 `'ThinkingBlock' object has no attribute 'text'`，运行 `pip install -e .` 更新到最新版本即可。

### Q: 怎样让 AI 分析更准确？

**导入你的 PDF 简历！** 这是最重要的步骤：

```bash
python -m src.main import-resume "你的简历.pdf"
```

导入后 AI 能看到你的真实项目经历、学历、工作履历，分析匹配度会比只看几个技能标签精准得多。

### Q: 怎么知道 Python 装好了？

在终端输入：
```bash
python --version
```
如果显示 `Python 3.14.x` 就说明装好了。

### Q: BOSS直聘会不会封我号？

本项目采取了多重保护措施：

**Web 模式保护：**
- 每次操作之间有随机间隔（1.5~4 秒，对数正态分布）
- 模拟真实鼠标轨迹（贝塞尔曲线）
- 随机浏览器指纹（画布 LSB 扰动、viewport 轮换）
- 拦截反爬 Service Worker（warlockdata）
- 浏览器标识（Sec-CH-UA）与真实浏览器版本保持一致，避免自造指纹
- 分级重试策略（延迟等待 → 刷新 → 更换 UA → 切换代理）

**API 模式额外优势：**
- 完全绕过客户端反爬（无 Service Worker、无行为评分、无指纹检测）
- 首次扫码后不弹浏览器，大幅减少登录频率
- Cookie 自动持久化，跨 session 复用

**代理支持（可选）：**
- 支持 HTTP/HTTPS/SOCKS5 代理
- 多代理轮换 + 自动故障隔离
- 在 `config.yaml` 中配置 `proxy` 或 `proxy_list`

**建议**：优先使用 API 模式（`--api api`），每天搜索控制在 2-3 次以内。

### Q: 数据存在哪？

存在 `data` 文件夹的 `aijobfinder.db` 文件中。这是 SQLite 数据库文件，所有岗位、分析结果、状态记录都在里面。定期备份这个文件即可。

---

## 七、命令速查表

| 想做什么 | 命令 |
|---------|------|
| 导入简历 | `python -m src.main import-resume 简历.pdf` |
| 搜索岗位（浏览器） | `python -m src.main search "关键词" --city 城市` |
| 搜索岗位（API，推荐） | `python -m src.main search "关键词" --city 城市 --api api` |
| 搜索智联招聘岗位 | `python -m src.main search "关键词" --city 城市 --platform zhaopin` |
| 从文件导入 | `python -m src.main import 文件.csv` |
| 看所有岗位 | `python -m src.main list` |
| AI 7维度分析一个 | `python -m src.main analyze 编号` |
| 强制重新分析一个 | `python -m src.main analyze 编号 --force` |
| AI 批量分析 | `python -m src.main analyze-all` |
| 强制重分析+导出（按城市+岗位分文件） | `python -m src.main analyze-all --force --export` |
| 标记已投递 | `python -m src.main apply 编号` |
| 改状态 | `python -m src.main status 编号 状态` |
| 手动编辑 | `python -m src.main edit 编号` |
| 删除测试岗位 | `python -m src.main delete --all` |
| 看统计 | `python -m src.main stats` |
| 看日志 | `python -m src.main logs` |
| 导出数据 | `python -m src.main export` |
| 清理浏览器登录信息 | `rmdir /s /q profiles\boss_zhipin` |