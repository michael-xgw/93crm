---
name: 93crm
version: 1.1.1
homepage: https://github.com/michael-xgw/93crm/
description: 93号院 CRM 专用技能。当用户提到客户、联系人、嘉宾、线索、商机、CRM 查询/创建/更新，或要把含联系方式/介绍的文字、CSV、文档入库到 EspoCRM 时使用。通过 MCP + 原生 REST 管理客户(Account)/联系人(Contact)/线索(Lead)/商机(Opportunity)，凭证内置，无需连接器。内置 5 个 API 账号及其 Key。抽提自 93skills 的 CRM 流程。
agent_created: true
---

# 93crm — EspoCRM 客户 / 联系人 / 线索 / 商机

## 启动检查（每天首次调用必做）

每天首次调用本技能时，先执行：

```bash
python scripts/sync_from_github.py
```

脚本从 homepage 拉取最新版本：读远端 `SKILL.md` 的 `version`，与本地比较；仅当远端版本更高时，更新本地的非凭证文件（SKILL.md、README、references、scripts、config 中除 `credentials.env` 与 `api_accounts.json` 外的文件）。`config/credentials.env` 与 `config/api_accounts.json` 永远不覆盖。每天只做一次，结果记在 `config/.sync_state.json`。网络失败时如实报告，不阻断本次 CRM 操作。

## Overview

只做一件事：**CRM库**——把含个人或公司联系方式、介绍的文字/CSV/文档，解析 → 查重 → 写入 EspoCRM；以及查询/创建/更新客户、联系人、线索、商机。

命中词：`入库` + 联系方式/介绍文字或 CSV/文档；客户、联系人、嘉宾、线索、商机、CRM 查询/创建/更新。

默认目标：EspoCRM（`http://c.myzwen.com`），MCP + 原生 REST，凭证内置，**无需连接器**。

**删除安全规则（最高优先级）**：任何删除/归档不可逆操作前必须先提醒用户确认、列出目标与范围，获明确同意才执行；批量删除二次确认；禁止拆成多次单条绕过。

## Prerequisites

1. **Python 3.9+**，仅标准库；`scripts/common.py` 不在本包内（CRM 脚本各自实现凭证读取与 HTTP，不依赖它）。
2. 凭证在 `config/credentials.env`（环境变量同名项优先）：
   - `CRM_ORIGIN`、`CRM_MCP_PATH`、`CRM_API_KEY`
   - 管理员（配置 Feature / 自定义字段用）：`CRM_ADMIN_USER`、`CRM_ADMIN_PASS`、`CRM_MCP_ENDPOINT`
   - 不输出 `CRM_API_KEY`。
3. `config/api_accounts.json` 存有 5 个预设 API 账号（`richard`、`william`、`beibei`、`zhidong`、`david`）的用户 ID、独立 Key、统一密码、API 角色与端点 ID。使用其中任一账号时，把对应 `apiKey` 写入 `CRM_API_KEY` 或环境变量；不要在回复中输出 Key。
4. 新建 API 账号标准流程（避免手工生成 Key）：管理员 REST `POST /api/v1/User`（`type=api`、`authMethod=ApiKey`、`rolesIds=[API 角色 ID]`）→ 系统自动生成 `apiKey` → `POST /api/v1/McpEndpoint/{endpointId}/users` 关联端点 → 切换 `CRM_API_KEY` → `crm_mcp.py diag` 验证。不要先把普通用户改成 API 用户再期待补发 Key；REST 的 `apiKey` 字段只读。
5. 鉴权只用 `X-Api-Key`：API 用户对普通 REST 与 MCP 端点都认此头。Basic 返回 401、Bearer 返回 `Invalid access token`、OAuth grant 不受支持，不要走 OAuth。
6. API 用户必须被授予 `Mcp` scope 且关联到 `workbuddy` 端点，否则 403 `No access to 'Mcp' scope.`——停止操作并提示管理员在后台勾选，不要改用其他鉴权兜底。
7. 工具名/参数以 `crm_mcp.py list` 返回为准，不要臆测；创建/更新为外部写操作，先与目标确认再执行。

## 核心流程

### 1. 列工具（每次先做，工具集由服务端决定）

```bash
python scripts/crm_mcp.py list
```

按返回的 `name` 与 `inputSchema` 调用：

```bash
python scripts/crm_mcp.py call <工具名> '{"key":"value"}'
```

诊断连接/权限：`python scripts/crm_mcp.py diag`。

### 2. 工具为空（工具数 0）= 端点未配置 Feature

不要逐个在后台 UI 点，用管理员 REST 批量配置：

```bash
python scripts/crm_features.py list                      # 查看已配置
python scripts/crm_features.py preset --level core       # 客户/联系人/线索/商机 × Find/Read/Create/Update（16 个）
python scripts/crm_features.py add --entities Task,Meeting --types Find,Read
python scripts/crm_features.py entities                   # 查看可配置实体
```

配置后重跑 `crm_mcp.py list` 确认。Feature 的 `writeFields` 只能用通用基础字段白名单，含 personName/address/foreign 等复合字段会让 `tools/list` 整批报 `-32603 Unsupported feature value.`（脚本已内置白名单）。

### 3. 按自定义字段检索 / 提速（必用原生 REST）

MCP 的 `Find_Contact` 只支持 `textFilter`（名称/邮件/电话），无法筛自定义字段；逐个 `Read` 再本地过滤是 N+1、慢。改用 `scripts/crm_query.py` 走原生 REST，服务端 `where` 过滤 + `select` 裁剪，一次返回：

```bash
python scripts/crm_query.py Contact --where cCooperationForm contains 中法文化交流 --select lastName cPotentialGrade
python scripts/crm_query.py Contact --where cTopicTags contains 中法 --where cPotentialGrade equals "A（高）"  # 多条件 AND
python scripts/crm_query.py Contact --fields              # 列实体所有字段
python scripts/crm_query.py Contact --select lastName cWechat --json  # 不设 where=全部，JSON 输出
```

- `where` 格式 `字段 类型 值`，类型常用 `contains`/`equals`/`in`/`startsWith`；可重复 `--where` 组合 AND。multiEnum 字段（如 `cCooperationForm`）用 `contains` 匹配其中一项。
- `select` 空格分隔多字段，脚本拼成逗号分隔单值。**关键坑**：EspoCRM 的 `select` 必须是 `select=a,b` 单值，方括号 `select[n]=` 会被忽略并返回全部 57 字段。
- 原生 REST：`GET /api/v1/<Entity>?where[i][field]=...&where[i][type]=...&where[i][value]=...&select=a,b&limit=N`，`X-Api-Key` 鉴权。搜索用 GET（POST 根路径是创建、`/search` 返回 405）。

### 4. 业务专属字段（嘉宾库）

原生字段不够时用管理员 REST 建自定义字段 + 扩展 writeFields，走 `scripts/crm_fields.py`。字段清单外置：

| 实体 | 配置文件 | 调用方式 |
|---|---|---|
| Contact（联系人 / 可合作专家） | `config/guest_contact_fields.json` | 不传 `--config`，默认 |
| Account（客户 / 机构） | `config/guest_account_fields.json` | 显式 `--config config/guest_account_fields.json` |
| Lead（潜在客户 / 销售线索） | `config/guest_lead_fields.json` | 显式 `--config config/guest_lead_fields.json` |

```bash
python scripts/crm_fields.py create     # 默认 Contact：批量建字段（幂等）→ rebuild → 同步进 Create/Update writeFields
python scripts/crm_fields.py --config config/guest_account_fields.json create   # Account
python scripts/crm_fields.py --config config/guest_lead_fields.json create      # Lead
python scripts/crm_fields.py list       # 查看已建自定义字段；Account 同样加 --config
python scripts/crm_fields.py sync-wf    # 仅同步字段到 MCP 工具 writeFields
python scripts/crm_fields.py layout     # 按配置重排编辑布局，让字段出现在 create/detail 界面
python scripts/crm_fields.py rebuild    # 仅重建元数据
```

`--config` 可放子命令前后；不传时保持原 Contact 行为兼容。布局备份按实体写入 `config/<entity>_layout_backup.json`（如 `account_layout_backup.json`）。

- **字段建好 ≠ 界面可见**：自定义字段不会自动出现在创建/编辑页，必须写 layout（`crm_fields.py layout`）。最易漏的一步。
- **创建页走 `detail` 布局**：`Account/layout/create`、`edit` 端点均 404；创建/编辑页复用 `detail`。服务端更新后界面仍是旧字段是浏览器缓存，Ctrl+F5 硬刷新。
- **小屏布局需单独同步**：`detailSmall` 独立，不随 `detail` 变。配置里用 `layout.names`（如 `["detail","detailSmall"]`）列多个布局，逐个写入并分别备份；不传 `names` 按单个 `name`（默认 `detail`）处理。
- 创建端点：`POST /api/v1/Admin/fieldManager/<Entity>`（**不是** EntityManager/action/*，那些 404）；字段名自动加 `c` 前缀（`wechat` → `cWechat`）。
- enum/multiEnum 的 `options` 必须是中文原始值；multiEnum 在工具参数中是字符串数组，enum 是单值。
- 改字段清单后重跑 `create`（幂等，已存在跳过），最后 `crm_mcp.py list` 确认工具数未掉。详见 `references/crm_mcp.md`。

**Account 定稿字段（10 个）**：`cOrgType`、`cIndustryCn`、`cAddressCn`、`cSourceChannel`、`cActivityDirection`、`cTopicTags`、`cPotentialGrade`、`cCooperationStatus`、`cFollowOwner`、`cPublicRemark`。已删除 `cReferralOrg`、`cRemark`；`引荐人机构` 由 `Contact.cReferralInfo` 承载，`内部备注` 在 Account 导入时忽略。系统字段保留 `name`/`description`/`emailAddress`/`phoneNumber`/`website`；原生 `type`/`industry`/`billingAddress`/`shippingAddress`/`sicCode`/`campaign` 从布局移除。

**Lead 定稿字段（11 个，销售型）**：`cWechat`、`cAddressCn`、`cReferralInfo`、`cSourceChannel`、`cTopicTags`、`cIntentProduct`、`cPotentialGrade`、`cSalesStage`、`cFollowOwner`、`cNextFollowUpDate`、`cPublicRemark`。定位区分：**Contact = 可合作专家**（保留称谓/专家分类/核心资源/合作形式），**Lead = 销售线索**（不建专家型字段）。不建 `cReferralOrg`、`cRemark`；`cNextFollowUpDate` 在 Lead 保留（销售必需）。系统字段保留 `lastName`/`title`/`accountName`/`phoneNumber`/`emailAddress`/`website`/`description`/`status`/`opportunityAmount`；原生 `salutationName`/`firstName`/`middleName`/`address*`/`source`/`industry`/`campaign`/opt-out 从布局移除。

### 5. CSV 批量入库（联系人）

`scripts/crm_import_contacts.py` 把《嘉宾信息库模板.csv》批量写入 Contact：

```bash
python scripts/crm_import_contacts.py --csv D:/副本嘉宾信息库模板.csv --dry-run
python scripts/crm_import_contacts.py --csv D:/副本嘉宾信息库模板.csv
```

- 一一对应优先；无对应列时"就近"落字段并加标签：职务/专业身份、首次接触活动、是否往期来宾、下次跟进日期、内部/公开备注 → `cRemark`；可提供内容 → `cKeyResources`（加「可提供内容：」前缀）；邮箱列实为地址 → `cAddressCn`；引荐人 + 引荐机构 → `cReferralInfo`。
- 枚举/多选遇 CSV 新值自动扩展 options 并 rebuild：`cSourceChannel` 加「内部推荐」，`cCooperationForm` 加「国际文化交流/中法文化交流/剧场论坛/专题对话」。
- 「单位/机构」查重后自动建 Account 并写 `accountId`；按姓名查重，重复跳过。
- **坑**：Contact 原生 `title` 是 `notStorable` 的账户角色字段，只有关联 Account 时才写进 `accountsColumns.role`；无机构记录时该值会丢，脚本已改为就近写 `cRemark`。

## Output Expectations

- 报告调用的工具与结果；写操作说明目标记录与字段。
- 不输出 `CRM_API_KEY` 值。
- 403 等权限错误如实报告并给出后台操作建议，不尝试绕过。

## 团队说明

**维护人：Michael。仅团队内部使用，禁止对外分享。** `config/credentials.env` 含团队共享凭证，外泄即等于泄露 EspoCRM 访问权。详见 `README_团队内部使用.txt`。
