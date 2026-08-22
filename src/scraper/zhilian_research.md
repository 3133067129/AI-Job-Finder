# 智联招聘网站调研

调研日期: 2026-06-29

## 网站架构

- **前端框架**: 传统服务端渲染 (SSR) 多页应用，非 SPA
- **CDN**: fecdn5.zhaopin.cn, common-bucket.zhaopin.cn
- **反爬**: 阿里云盾 (acw_tc Cookie)

## 搜索接口

### SSR 页面 (Web 模式)

URL 格式: `https://www.zhaopin.com/sou/jl{城市名}/kw{编码后的关键词}/p{页码}`

- 城市名直接使用中文: `jl北京`, `jl合肥`
- 关键词有编码方案 (如 "python" → `01O00U80EG06G03F01N0`)，可以在搜索框输入后从 URL 提取
- 每页约 20 条岗位
- 传统分页控件: 上一页 [1] [2] [3] ... 下一页
- HTML 中无稳定 CSS 类名，需按标签层级解析

### JSON API (API 模式) ⭐ 推荐

**端点**: `https://fe-api.zhaopin.com/c/i/sou`

**参数**:
- `jl`: 城市名 (中文，如 "北京")
- `kw`: 关键词 (中文/英文)
- `p`: 页码

**返回**: JSON

```json
{
  "code": 200,
  "data": {
    "numTotal": 0,
    "numFound": 999999,
    "results": [],
    "isEndPage": 1
  }
}
```

**注意**: 未登录时 `results` 为空数组，需携带登录 Cookie。

**相似职位 API** (备选):
```
https://fe-api.zhaopin.com/c/i/similar-positions?number={职位编号}
```

### 登录要求

- 登录方式: 弹窗扫码 (与 BOSS直聘 类似)
- 页面中有 `登录/注册` 链接，触发 JavaScript 弹窗
- 关键 Cookie: `acw_tc` (阿里云盾), `at`, `rt`, `x-zp-client-id`
- 登录后 Cookie 有有效期限制

## 岗位数据字段

| SSR 页面字段 | API JSON 字段 | 说明 |
|------------|--------------|------|
| 岗位名称 | 待登录后验证 | - |
| 公司名称 | 待登录后验证 | 存在独立公司详情页 `companydetail/CZ...` |
| 薪资 | - | 单位不统一 ("万"/"元"/"面议") |
| 地点 | - | 格式 "南京·江宁·东山" |
| 经验要求 | - | "3-5年", "1-3年", "经验不限" |
| 学历要求 | - | "本科", "大专", "学历不限" |
| 技能标签 | - | 散落的关键词 |
| 公司规模 | - | "20-99人", "10000人以上" |

## 结论

**采用 API 模式**: 与 BOSS直聘 API 模式完全相同的方案：

1. Playwright 打开智联招聘 → 用户扫码登录
2. 提取 Cookie (acw_tc, at, rt, x-zp-client-id 等)
3. httpx 携带 Cookie 直调 `fe-api.zhaopin.com/c/i/sou`
4. 解析 JSON 结果 → 转为 Job 模型入库

城市名不需要编码映射，直接使用中文城市名传参。
