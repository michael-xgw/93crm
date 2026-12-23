---
name: 93crm
version: 2.0.4
homepage: https://github.com/michael-xgw/93crm/
description: 93号院 CRM 专用技能。当用户提到客户、联系人、嘉宾、线索、商机、CRM 查询/创建/更新，或要把含联系方式/介绍的文字、CSV、文档入库到 EspoCRM 时使用。通过 MCP + 原生 REST 管理客户(Account)/联系人(Contact)/线索(Lead)/商机(Opportunity)，凭证集中存根目录 .env（不 push），无需连接器。
agent_created: true
---

# 93crm — EspoCRM 客户 / 联系人 / 线索 / 商机

## 做什么

**CRM库**：把含联系方式/介绍的文字、CSV、文档解析 → 查重 → 写入 EspoCRM；以及查询/创建/更新客户、联系人、线索、商机。

- 命中词：`入库` + 联系方式/介绍文字或 CSV/文档；客户、联系人、嘉宾、线索、商机、CRM 查询/创建/更新。
- 目标：EspoCRM `http://c.myzwen.com`，MCP + 原生 REST，凭证读根目录 `.env`（`.gitignore` 排除，不 push），**无需连接器**。
- 独立维护，与 `93skills` 无派生/同步关系。
- **删除安全（最高优先级）**：删除/归档不可逆操作前必须提醒确认、列出目标与范围，获明确同意才执行；批量删除二次确认；禁止拆成多次单条绕过。

## 启动检查（每天首次调用必做）

```bash
python scripts/sync_from_github.py
```

从 `homepage` 拉取远端 `SKILL.md` 版本，仅当远端更高时更新非凭证文件；**永不覆盖 `.env` 与 `config/.sync_state.json`**。每天只做一次，状态记 `config/.sync_state.json`；网络失败如实报告，不阻断本次操作。`SYNC_FORCE=1` 可强制复查。

---

## 一、主流程：画像入库（日常核心）

`入库` = **联系人 + 客户（Account）+ 商机**三者写入；缺失项跳过，不编造。

```
① 筛人  pending_contacts.py list  → 默认 10 人
② 画像  wechat-intelligence-hub person/chat-history（结合群聊）
③ 入库  batch_import_profiles.py prepare → 填 monthly_summary → import
④ 回读  核验 createdById / accountId / 沟通记录 / 阶段
⑤ 标记  pending_contacts.py done --names "..."（避免重复入库）
```

### ① 筛人

```bash
python scripts/pending_contacts.py list              # 默认前 10 人，--limit 指定
python scripts/pending_contacts.py build              # 重建列表（排除规则见下）
python scripts/pending_contacts.py done --names "会话名1,昵称2"
```

**排除规则**（build 时统一）：公众号/服务号、无聊天记录、实质消息 ≤2 条、CRM 已有（按 `cWechat`）、工具号（含「助手」）、群聊报名型（「首映-」）。

- 实质消息 = 去掉「我是XX」「你已添加了」「欢迎关注」「邀请入群」等系统话术及 XML 卡片后的条数。
- 前提：CRM 的 `cWechat` 是纯 alias（不含 `（wxid xxx）` 后缀），None 的已补 alias。
- 名单持久化在工作区 `pending_contacts.json`，不写进本文档；按最后联系倒序，默认一次 10 人。已排除者标 `status=excluded`，已入库标 `done`。

### ② 画像

依赖 `wechat-intelligence-hub`（见「三、依赖与安装」）。用 `person <联系人> --refresh` + `chat-history`，有群聊发言的一并结合。

### ③ 入库（两阶段脚本）

`scripts/batch_import_profiles.py`，≥5 人必用；内置 ID JSON 解析、cWechat 幂等、emoji 冲突兜底、分步落盘断点续跑。**禁止「一次跑完、失败手工补」**。脚本 `mcp_call` 的 `wrap` 参数：`Create_*` 用默认 `wrap=True`（包 `{"record":...}`），`Update_*`/`Link_*` 必须 `wrap=False`（顶层直传 `{"id":...,"record":{...}}`），否则报 Schema validation failure。

**阶段1 prepare**（只读微信 + CRM 查重）：

```bash
python scripts/batch_import_profiles.py prepare --config profiles.json --material material.json
```

- 取聊天 → 每人「最近10条按日 + 按月原始消息」素材；自动 `resolve-chat` 补昵称/微信；按 `cWechat` 查已有。
- **必做**：编辑 `material.json` 每人的 `monthly_summary`，按月写语义概述（AI 人工阅读填写，不能省）。

**阶段2 import**（100% MCP 写）：

```bash
python scripts/batch_import_profiles.py import --material material.json --result batch_import_result.json
```

- 建联系人 → Update 补全字段+沟通记录 → 建/复用客户 → `Link_Account` 关联 → 建商机。
- `profiles.json` 配置（数组，每人一项）：

```json
[{"wx_chat":"10.25", "nick":"🔺", "wechat":"-awexiho", "org":null,
  "category":"客户", "expert_category":"研学合作对接", "topic_tags":"研学 / 活动合作",
  "source_channel":"他荐", "potential_grade":"A（高）", "last_contact_short":"261210",
  "monthly_summary":{"2026-12":"语义概述"},
  "opp":{"name":"研学活动合作（🔺）", "stage":"待brief", "desc":"..."}}]
```

- `wx_chat` 必填；`nick`/`wechat` 留空自动解析，但同一人多个会话名时 alias 可能不同，批量前核对 `cWechat`，必要时显式写 `wechat`；`org`/`opp` 无则跳过。

### 入库字段规则

1. **查重**：`cWechat` 唯一键（名称有 emoji/重名问题）。组织按 name，商机按 name。
2. **名称用昵称**：`lastName` 取通讯录 `nick_name`（如备注「京粹轩」昵称「桃子🍑」），不用备注名。
3. **客户**：有组织名才建 Account；写 `accountId`，用 `Link_Account` 建多对多关联，回填 `cContactsLabel`。
4. **纯 MCP 建 + Link（100% 纯 MCP 可闭环）**：`Create_Contact`/`Create_Opportunity` 已覆盖所需字段（含 `stage`/`closeDate`）；商机建完后用 MCP `Link_Opportunity`（`action=link, id=<商机ID>, link=contacts, foreignId=<联系人ID>`）关联联系人；联系人分类用 `cCategory`（enum：主理人/老师/客户）。
   - **为什么不用 `contactId`**：商机列表/详情布局显示的是 hasMany `contacts`，不是主联系人 `contactName`；`Link_Opportunity` 写入 `contacts` 即完全满足界面可见与关联查询，无需 REST 补关联。
   - **ext-mcp 限制（实测）**：`contactId`/`accountId` 属 belongsTo，即使加进 `Opportunity . Create/Update` 的 `writeFields` 也不会破坏 `tools/list`，但服务端生成 inputSchema 时会过滤掉 link 字段，调用仍报 `Additional object properties are not allowed`；belongsTo 建 `Link` Feature 报 400 `validationFailure`。勿在这两条路上浪费时间。
5. **阶段映射**：CRM 仅 `需求沟通 / 报价/方案 / 成交 / 流失`；情报库阶段映射：待创作/待brief/新线索→需求沟通、待报价→报价/方案、已发布待结算→成交。直接写原值会 400。
6. **沟通记录格式（强制）**：见下。
7. **写后回读**：核验 createdById、accountId、沟通记录、阶段。

**沟通记录标准格式**（`cCommunicationLog`）：

```
【聊天记录｜新→旧｜前10条按日，其余按月概述】

## 最近 10 条（按日）
- 12-10 17:11 我方：...
- 12-10 17:10 对方：...      ← 新→旧，含时间戳+发言人

## 按月概述
**2026-12**：这段时期在谈什么、推进了什么、结论/待办（语义概述，非条数+代表消息）
```

- ≤10 条的仅列按日，无「按月概述」段。
- 清理 XML/图片/通话/打招呼占位；语音转写保留 `[语音]`。
- **禁止**：按月只写「N 条 + 代表消息」——必须是语义概述。

---

## 二、日常 CRM 操作

### 连接与工具

```bash
python scripts/crm_mcp.py diag      # 连通性 + scope
python scripts/crm_mcp.py list      # 工具清单（工具集由服务端决定，以返回为准）
python scripts/crm_mcp.py call <工具> '{"key":"value"}'
```

工具数 18：Account/Contact/Lead/Opportunity 各 Find/Read/Create/Update + `Link_Account` + `Link_Opportunity`。鉴权只用 `X-Api-Key`；Basic 401、Bearer `Invalid access token`、OAuth 不支持。API 用户须有 `Mcp` scope 且关联 workbuddy 端点，否则 403——停止并提示管理员，不绕过。

### 查询（自定义字段用 REST）

MCP `Find_*` 仅支持 `textFilter`（名称/邮件/电话），无法筛自定义字段。用 `crm_query.py`：

```bash
python scripts/crm_query.py Contact --where cWechat equals <wx> --select id lastName
python scripts/crm_query.py Contact --where cTopicTags contains 中法 --where cPotentialGrade equals "A（高）"
python scripts/crm_query.py Contact --fields
python scripts/crm_query.py Contact --select lastName cWechat --json
```

- `where` 格式 `字段 类型 值`，类型 `contains`/`equals`/`in`/`startsWith`；重复 `--where` 为 AND。
- `select` 空格分隔，脚本拼成 `select=a,b` 单值（方括号 `select[n]=` 会被忽略返回全部字段）。
- 原生 REST：`GET /api/v1/<Entity>?where[i][field]=...&select=a,b&limit=N`。搜索用 GET（POST 根路径是创建、`/search` 返回 405）。

### 关联

```bash
python scripts/crm_mcp.py call Link_Account '{"action":"link","id":"<客户ID>","link":"contacts","foreignId":"<联系人ID>"}'
python scripts/crm_mcp.py call Link_Opportunity '{"action":"link","id":"<商机ID>","link":"contacts","foreignId":"<联系人ID>"}'
```

`action` 取 `link`/`unlink`。`Read_Account` 带 `selectFields` 报 500（工具侧缺陷），回读关联用 REST `GET /api/v1/Account/{id}/contacts` 或 `GET /api/v1/Opportunity/{id}/contacts`。

---

## 三、依赖与安装（首次使用）

本技能依赖 `wechat-intelligence-hub`（画像入库需从微信情报库读会话/联系人/商机/沟通记录）。

```bash
git clone --depth 50 https://github.com/Rion-Wu-tech/wechat-intelligence-hub.git
cd wechat-intelligence-hub
powershell -ExecutionPolicy Bypass -File scripts/install.ps1 -WithSqlcipher -WithHtml -Agent workbuddy
```

- PowerShell 5.1 引号剥离坑：若 Python 检查报 SyntaxError，把 `"64bit"` 改 `chr(54)+chr(52)`、f-string 改拼接。
- 报 `Already exists` 静默退出（exit 3）：删残留 `~/.codex/bin/rion-wechat-{cli,reader,access}.cmd` 后重装。
- 自检：`reader.ps1 self-test --require-sqlcipher`、`rion-wechat-cli.cmd status`（`live_read_ok=true`）。

**安装后必须提示用户首次索引**（不索引则库空、入库无数据）：

```bash
hub.sh db-index --scope sessions --session-type private,group --session-limit 200 --per-chat-limit 500 --since 2025-11-01 --out output/db-index-initial
```

索引后建议 `profile-init` 个性化。

---

## 四、配置与排障

### 凭证与账号（根目录 `.env`，DO NOT PUSH）

- 全部凭证集中根目录 `.env`，模板为 `.env.example`；优先级：环境变量 > `.env`；统一由 `scripts/cred.py` 读取，脚本不打印密钥。
- `.env` 已列入 `.gitignore` 与同步脚本 `PROTECTED`，**绝不 push / 不外传**。
- 键名：
  - MCP 用户：`CRM_ORIGIN`、`CRM_MCP_PATH`、`CRM_API_KEY`
  - 管理员：`CRM_ADMIN_USER`、`CRM_ADMIN_PASS`、`CRM_MCP_ENDPOINT`、`CRM_API_ROLE_ID`
  - 5 个预置账号：`CRM_SHARED_PASSWORD` + `CRM_USER_{RICHARD,WILLIAM,BEIBEI,ZHIDONG,DAVID}_{ID,API_KEY}`
- **新建 API 账号**：管理员 REST `POST /api/v1/User`（`type=api`、`authMethod=ApiKey`、`rolesIds=[API角色ID]`）→ 系统自动生成 Key → `POST /api/v1/McpEndpoint/{id}/users` 关联端点 → 切换 `CRM_API_KEY` → `diag` 验证。不要改普通用户再期待补发 Key（REST 的 `apiKey` 只读）。
- 扩展升级（如 MCP 插件 0.5.0）**无需重建端点**：覆盖安装保留数据；升级后跑 `diag` + `list` 验证工具数，异常时排查 Feature 失效字段而非重建。

### 字段与布局

`scripts/crm_fields.py` 管理自定义字段（清单在 `config/guest_{contact,account,lead}_fields.json`）：

```bash
python scripts/crm_fields.py create                                        # Contact：建字段→rebuild→同步 writeFields
python scripts/crm_fields.py --config config/guest_account_fields.json create   # Account
python scripts/crm_fields.py --config config/guest_lead_fields.json create      # Lead
python scripts/crm_fields.py layout                                        # 重排布局（字段建好≠界面可见）
python scripts/crm_fields.py sync-wf / rebuild / list
```

- 创建端点 `POST /api/v1/Admin/fieldManager/<Entity>`（非 EntityManager/action/*）；字段名自动加 `c` 前缀。
- 创建/编辑页走 `detail`（`create`/`edit` 端点 404）；`detailSmall` 独立需单独同步；界面旧字段是浏览器缓存，Ctrl+F5。
- enum/multiEnum 的 `options` 用中文原值；multiEnum 在参数是字符串数组，enum 单值。
- **原生字段无法真删**：`amount`/`closeDate` 等只能从布局移除，数据仍在；需保留语义用新 varchar（如 `cFollowOwner`）。
- `contacts`（hasMany）无法改中文标签 → 用 varchar `cContactsLabel` 存显示名，与原生关联并存。
- date 显示「Nov 02」是前端固有，改全局 `dateFormat` 无效 → 用 `cLastContactShort`（varchar 如 `261102`）。
- **枚举改造顺序**：过渡选项（含旧值）→ 迁移旧值 → 最终选项。顺序错 400。
- enum 写入值必须在 options 内，否则 400。

### Feature 配置

工具数 0 = 端点未配 Feature，用管理员 REST 批量配置（不要逐个 UI 点）：

```bash
python scripts/crm_features.py preset --level core   # 客户/联系人/线索/商机 × Find/Read/Create/Update
python scripts/crm_features.py add --entities Task,Meeting --types Find,Read
python scripts/crm_features.py list / entities
```

- `writeFields` 只用通用基础字段白名单；personName/address 等复合字段会让 `tools/list` 整批报 `-32603`；currency（如 `amount`）与 belongsTo（`contactId`/`accountId`）会被 inputSchema 过滤掉，写了也不生效。
- `-32603 Unsupported feature value` 排查：比对 `/api/v1/McpFeature` 的 writeFields 与 `/api/v1/Metadata` 的 entityDefs.fields，移除 MISSING FIELD。Feature 合法状态 `Active`/`Inactive`。
- 新增 Link Feature：`POST /api/v1/McpFeature`，`type=Link`、**`endpointId` 必填**（缺则 500 空 body）、`data={"entityType":"<Entity>","links":[{"name":"contacts"}]}`；仅 hasMany/hasChildren 可 Link（belongsTo 报 400 `validationFailure`）。已配 `Account . Link`（`Link_Account`）与 `Opportunity . Link`（`Link_Opportunity`，`link=contacts`），工具总数 18。

---

## 输出约定

- 报告调用的工具与结果；写操作说明目标记录与字段。
- **不输出 `.env` 中任何密钥值**。
- 403 等权限错误如实报告并给出后台操作建议，不绕过。
- **删除安全**：见开头最高优先级规则。

## 团队说明

**维护人：Michael。仅团队内部使用，禁止对外分享。** 根目录 `.env` 含团队共享凭证（含管理员账号），外泄即等于泄露 EspoCRM 访问权；详见 `README_团队内部使用.txt`。GitHub 仓库 `https://github.com/michael-xgw/93crm/` 不含任何凭证。
