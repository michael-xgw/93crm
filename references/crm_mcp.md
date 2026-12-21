# EspoCRM MCP 接入说明

## 端点与凭证

- 端点：`http://c.myzwen.com/api/v1/Mcp/workbuddy`
- API 用户：`api`，类型 API，验证方式 API 秘钥（32 位 hex）
- 配置键（`config/credentials.env`）：`CRM_ORIGIN` / `CRM_MCP_PATH` / `CRM_API_KEY`
- 环境变量同名可覆盖。

## 鉴权结论（实测）

| 方式 | 普通 REST `/api/v1/App/user` | MCP 端点 | 结论 |
|---|---|---|---|
| `X-Api-Key: <key>` | **200** | 403 `No access to 'Mcp' scope.` | **唯一正确的鉴权头** |
| Basic `api:<key>` | 401 | 401 | 不支持 |
| Bearer `<key>` | — | 401 `Invalid access token` | 不支持 |
| OAuth `/oauth/token` | grant 均 unsupported | — | 不走 OAuth |

要点：以下报错均为**服务端授权问题**，凭证本身有效（`X-Api-Key` 对普通 REST 返回 200），
不要改鉴权方式兜底。按响应头 `X-Status-Reason` 定位，需管理员在 EspoCRM 后台处理：

| `X-Status-Reason` | 含义 | 管理员操作 |
|---|---|---|
| `No access to 'Mcp' scope.` | API 用户无 `Mcp` scope | 给用户勾选 `Mcp` 权限或加入对应角色 |
| `User is not associated with MCP endpoint 'workbuddy'.` | scope 已通，但该用户未关联到名为 `workbuddy` 的 MCP 端点 | 在 MCP 端点配置里把用户 `api` 加入关联用户列表 |

排障顺序：先确认普通 REST `/api/v1/App/user` 是否 200（验凭证）→ 再看 MCP 的
`X-Status-Reason` 属上述哪种 → 对应授权。两项都满足后才可 `list` 工具。

### 管理员关联用户到端点（UI 步骤）

官方扩展 `espocrm/ext-mcp`（免费、AGPLv3）。凭证有效后，若报
`User is not associated with MCP endpoint 'workbuddy'.`，管理员按：

1. **Administration → MCP Endpoints**，打开名为 `workbuddy` 的端点（端点名 = URL 末段 `workbuddy`）。
2. 进入详情页的 **Users** 面板 → 添加用户 → 选择 API 用户 `api`。
   - 用户选择弹窗的 **primary filter** 默认是内部用户，**切到 API users** 才能看到 `api`。
3. **Administration → Roles**：确认 `api` 所属角色启用了 `Mcp` scope，并授予端点所需实体的
   读/写 scope（如 Account / Contact / Lead / Opportunity）。
4. 该端点还需配置 **Features**（Find / Read / Create / Update / Delete / Link / Record Stream /
   Create Post），每个 feature 对应一个 MCP tool；只配置要把哪些工具暴露给客户端。
   工具是否可见还受用户 ACL 限制（无 Create 权限则看不到 `Create_*` 工具）。

参考：https://github.com/espocrm/ext-mcp/blob/master/README.md

### 协议版本

官方扩展**只支持 MCP 协议 `2026-07-28`**（其他版本 initialize 会失败）。
`crm_mcp.py` 已按此版本发送 `initialize`。鉴权用 `X-Api-Key` 头（API 用户），
OAuth 2.0 需 EspoCRM v10.1+。

## 协议

MCP Streamable HTTP，JSON-RPC 2.0，请求头带 `X-Api-Key` 与
`Accept: application/json, text/event-stream`。流程：

1. `POST initialize` → 取响应头 `Mcp-Session-Id`（会话 id）。
2. `POST notifications/initialized`（无 id）。
3. `POST tools/list` → 工具名与 `inputSchema`。
4. `POST tools/call` → `{"name":..., "arguments":{...}}`。
5. 响应可能为纯 JSON 或 SSE（`data: {...}`），客户端已兼容两种。

SDK 客户端：`scripts/crm_mcp.py`，命令：

```bash
python scripts/crm_mcp.py diag                        # 连通性 + scope 诊断
python scripts/crm_mcp.py list                        # 工具清单 + 参数 schema
python scripts/crm_mcp.py call <tool> '{"key":"val"}' # 调用工具
python scripts/crm_mcp.py raw <method> '{}'           # 原始 JSON-RPC
```

## 使用流程

1. **先 `list`**：工具集与参数由服务端暴露，不要臆测工具名。
2. 读 `inputSchema` 构造参数；查询类可直接执行，创建/更新类为外部写操作，先与目标确认。
3. `call` 输出工具返回的 text 内容。
4. 失败时看响应头 `X-Status-Reason` 定位（scope / controller / 权限）。

## 安全

- 不打印 `CRM_API_KEY`；分享技能包时模板内该值为空，实际凭证仅在 `credentials.env`。
- 创建/更新 CRM 记录属外部写操作：目标与内容确认后再执行，不发送半成品。

## 协议与端点要点（实测）

- 端点：`http://c.myzwen.com/api/v1/Mcp/workbuddy`（`CRM_ORIGIN` + `CRM_MCP_PATH`）。
- **必须带请求头 `MCP-Protocol-Version: 2026-07-28`**：缺头返回 400 `-32020 No MCP-Protocol-Version header`。该扩展唯一支持此版本。
- **不支持 `initialize` / `ping`**：调用返回 200 但 `-32601 Method not supported`。无握手，直接 `tools/list`；`crm_mcp.py` 的 `initialize()` 为空操作。
- 会话头 `Mcp-Session-Id` 服务端不返回，无需处理。

## 批量配置 Feature（管理员 REST，替代 UI 逐个添加）

API 用户无 `McpFeature` 实体读写权限；用管理员 Basic Auth 走普通 REST。脚本：`scripts/crm_features.py`。

```bash
python scripts/crm_features.py entities                          # 可配置实体（受 ACL 限制）
python scripts/crm_features.py list                              # 当前端点已配置 Feature
python scripts/crm_features.py preset --level core               # 推荐：4 实体 × 4 操作 = 16 工具
python scripts/crm_features.py add --entities Task,Meeting --types Find,Read
python scripts/crm_features.py remove --entities Lead --types Update
```

- 幂等：同名 `(type, entityType)` 已存在则跳过。
- `preset --level full` 覆盖 11 个业务实体；`readonly` 只读。
- 命名规则：`Find_Account`、`Create_Contact` 等（`<Type>_<Entity>`）。
- 结果结构：工具返回在 `structuredContent`（`content` 常为空），客户端已处理。

### 关键坑

1. **`writeFields` 字段白名单**：Create/Update 的 `data.writeFields` 只能用通用基础字段
   （name/firstName/lastName/title/description/emailAddress/phoneNumber/website/amount/dateStart/dueDate/status/subject）。
   若塞入 personName/address/foreign 等复合字段，`tools/list` 会整批报 `-32603 Unsupported feature value.`——
   一个非法 Feature 会让全部工具失效。脚本已内置白名单。
2. `Read` 的 `data` 至少要有 `selectFields: []`，空 `{}` 会 400 `validationFailure`。
3. `Find` 的 `data` 需 `textFilter/primaryFilters/boolFilters/selectFields/filterFields` 全字段。
4. `McpFeature` 列表接口不支持 `where[]=endpointId:xxx` 过滤（500 Slim Error），改为全量拉取后本地过滤。
5. 用户未在 MCP 端点 Users 面板关联时：403 `User is not associated with MCP endpoint 'workbuddy'.`。
   需在后台 `Administration → MCP Endpoints → workbuddy → Users` 添加 API 用户，
   用户选择弹窗 primary filter 默认「内部用户」，须切到「API Users」才能看到 `api`。

## 自定义字段批量创建（管理员 REST，实测）

原生字段不够承载业务数据（如嘉宾信息库）时，用管理员 REST 建自定义字段。脚本 `scripts/crm_fields.py`，字段清单按实体外置：`config/guest_contact_fields.json`（Contact，默认）、`config/guest_account_fields.json`（Account）、`config/guest_lead_fields.json`（Lead）；后两者需 `--config` 指定。

### 正确端点（EspoCRM 10.1.5）

- **创建**：`POST /api/v1/Admin/fieldManager/<Entity>`，body 为字段定义：
  `{"name":"wechat","type":"varchar","label":"微信","maxLength":255}`
  enum/multiEnum 另带 `options: ["课程","讲座",...]`。
- **落库**：`POST /api/v1/Admin/rebuild`（必做，否则字段不进 metadata / 不能写）。
- **查看**：`GET /api/v1/Metadata` → `entityDefs.<Entity>.fields`。
- ❌ `EntityManager/action/createField`、`EntityManager/action/fieldList` 等全部 404，**不要用**。

### 关键规则

1. 自定义字段名自动加 `c` 前缀：传入 `wechat`，实际字段 `cWechat`（`c` + 首字母大写）。工具参数名也用带前缀的 `cWechat`。
2. enum 的 `options` 用中文原始值（如 `["他荐","自荐","搜索"]`）；不要写内部编码。
3. multiEnum（如合作形式）工具参数是**字符串数组** `["课程","讲座"]`；enum 是**单字符串**。
4. 建完字段必须同步进 MCP Feature 的 writeFields 才能在工具里用：`crm_fields.py create` 已自动把
   `systemFields + c前缀字段` PATCH 进 `Create/Update_<Entity>`。也可单独 `sync-wf`。
5. 中文业务词不要塞枚举原生字段（如 `salutationName` 只有 Mr./Ms.），改建 varchar 自定义字段。
6. 幂等：重跑 `create` 已存在字段跳过，不会重复建；改动配置后重跑即可。

### 本次落地：嘉宾库联系人（13 自定义字段）

| 字段 | 类型 | 说明 |
|---|---|---|
| cSalutationCn | varchar | 称谓/头衔（王总、教授） |
| cExpertCategory | varchar | 专业领域 |
| cWechat | varchar | 微信 |
| cAddressCn | varchar | 地址（替代原生 address*，后者已从 writeFields 移除） |
| cKeyResources / cRemark | text | 核心资源/作品、备注 |
| cTopicTags | varchar | 标签 |
| cCooperationForm | multiEnum | 课程/讲座/沙龙/主题放映/内容共创/场馆活动 |
| cSourceChannel | enum | 他荐/自荐/搜索 |
| cReferralInfo | varchar | 引荐信息 |
| cPotentialGrade | enum | A（高）/B（中）/C（低） |
| cCooperationStatus | enum | 待联系/初步沟通/合作洽谈中/合作中/暂不合作 |
| cFollowOwner | varchar | 跟进负责人 |

端到端实测：13 字段经 `Create_Contact` 写入后管理员 REST 回读全部正确，测试记录已删除。

### 本次落地：嘉宾库客户（Account，10 自定义字段）

沿用 `scripts/crm_fields.py`，用 `--config config/guest_account_fields.json` 指定实体配置；不加 `--config` 仍是 Contact。

| 字段 | 类型 | 说明 |
|---|---|---|
| cOrgType | enum | 机构类型：合作机构/媒体/高校/企业/政府部门/文化机构/其他 |
| cIndustryCn | varchar | 行业/领域（中文字段，替代原生英文 `industry`） |
| cAddressCn | varchar | 地址（替代原生复合地址） |
| cSourceChannel | enum | 来源：他荐/自荐/搜索 |
| cActivityDirection | multiEnum | 适配活动方向：课程/讲座/沙龙/主题放映/内容共创/场馆活动 |
| cTopicTags | varchar | 标签 |
| cPotentialGrade | enum | A（高）/B（中）/C（低） |
| cCooperationStatus | enum | 待联系/初步沟通/合作洽谈中/合作中/暂不合作 |
| cFollowOwner | varchar | 跟进负责人 |
| cPublicRemark | text | 公开备注 |

系统字段保留 `name`（单位/机构）、`description`（简介/资料链接）、`emailAddress`、`phoneNumber`、`website`（资料链接 URL）。
已删除 `cReferralOrg`（引荐机构）、`cRemark`（内部备注）：`引荐人机构` 继续由 `Contact.cReferralInfo` 承载，`内部备注` 在 Account 导入时忽略。
原生 `type`/`industry`/`billingAddress`/`shippingAddress`/`sicCode`/`campaign` 从 detail 布局移除。

实测：10 字段创建 HTTP 200、`rebuild` 200；`Create_Account`/`Update_Account` writeFields 各 15 字段；detail 布局字段齐全、应移除字段无残留；工具总数仍 16。布局备份 `config/account_layout_backup.json`。

### 本次落地：嘉宾库潜在客户（Lead，11 自定义字段，销售型）

沿用 `scripts/crm_fields.py --config config/guest_lead_fields.json`。定位区分：**Contact = 可合作专家**（保留称谓/专家分类/核心资源/合作形式），**Lead = 销售线索**（不建专家型字段）。

| 字段 | 类型 | 说明 |
|---|---|---|
| cWechat | varchar | 微信（联系方式，保留） |
| cAddressCn | varchar | 地址（替代原生 address*） |
| cReferralInfo | varchar | 引荐信息（引荐人 + 引荐机构合并） |
| cSourceChannel | enum | 来源：他荐/自荐/搜索 |
| cTopicTags | varchar | 客户标签（原主题标签改销售语义） |
| cIntentProduct | multiEnum | 意向产品/服务：课程/活动票务/文创产品/场地合作/赞助/其他 |
| cPotentialGrade | enum | 客户潜力评级：A（高）/B（中）/C（低） |
| cSalesStage | enum | 销售阶段：待联系/初步沟通/需求确认/报价中/已成交/暂不跟进 |
| cFollowOwner | varchar | 跟进负责人 |
| cNextFollowUpDate | date | 下次跟进日期（Lead 保留，Contact/Account 已删） |
| cPublicRemark | text | 公开备注 |

系统字段保留 `lastName`/`title`/`accountName`/`phoneNumber`/`emailAddress`/`website`/`description`/`status`/`opportunityAmount`；CRM 自动附带 `opportunityAmountCurrency`。
不建 `cReferralOrg`、`cRemark`。原生 `salutationName`/`firstName`/`middleName`/`address*`/`source`/`industry`/`campaign`/opt-out/`acceptanceStatus*` 从布局移除。

实测：11 字段 HTTP 200、`rebuild` 200；`Create_Lead`/`Update_Lead` writeFields 各 21 字段；`detail` 与 `detailSmall` 均字段齐全、应移除字段无残留；工具总数仍 16。布局备份 `config/lead_layout_backup.json`、`config/lead_detailSmall_layout_backup.json`。

### CSV 批量导入与枚举扩展

脚本：`scripts/crm_import_contacts.py`，把《嘉宾信息库模板.csv》批量写入 Contact。`--dry-run` 预演映射；正式运行按姓名查重。

```bash
python scripts/crm_import_contacts.py --csv D:/副本嘉宾信息库模板.csv --dry-run
python scripts/crm_import_contacts.py --csv D:/副本嘉宾信息库模板.csv
```

枚举字段选项扩展（实测）：先 `GET /api/v1/Admin/fieldManager/<Entity>/<field>` 取定义，再
`PUT /api/v1/Admin/fieldManager/<Entity>/<field>` 带 `{"type":..., "options":[...], "label":...}`（multiEnum 保留 `storeArrayValues: true`），最后 `POST /api/v1/Admin/rebuild`。本次扩展：`cSourceChannel` 加「内部推荐」；`cCooperationForm` 加「国际文化交流/中法文化交流/剧场论坛/专题对话」。

字段就近规则：职务/专业身份、首次接触活动、是否往期来宾、下次跟进日期、内部/公开备注 → `cRemark`；可提供内容 → `cKeyResources`（加前缀）；邮箱列（实为地址）→ `cAddressCn`；引荐人 + 引荐机构 → `cReferralInfo`；单位/机构 → 建 Account 并写 `accountId`。

**坑**：Contact 原生 `title` 元数据为 `notStorable: true`，是账户角色字段；只在带 `accountId` 时写入 `accountsColumns.role`。无机构记录时直接写 `title` 会被静默丢弃，脚本已改为就近写 `cRemark`。

### 字段建好 ≠ 界面可见（必配 layout）

EspoCRM 自定义字段创建后**不会自动出现在创建/编辑页**——必须把字段写进实体的 `detail` 布局，
否则 REST 能写入、MCP 工具能用，但 UI 创建界面看不到（易被误判为"字段没建成功"）。

- 端点：`GET/PUT /api/v1/<Entity>/layout/detail`（创建/编辑共用 detail；`create`/`edit` 单独布局返回 404）。
  小屏布局 `detailSmall` 是**独立**布局，不会随 `detail` 自动更新；需一并写入。
- 结构：`[{"rows":[[{"name":"字段"},false], ...], "style":"default","label":""}]`，一行最多 3 格，`false` 表示空位。
- text 字段独占整行更美观；改前先 GET 备份。
- 脚本：`python scripts/crm_fields.py layout`（默认 Contact；Account 加 `--config config/guest_account_fields.json`）。
  配置用 `layout.names` 可列多个布局（如 `["detail","detailSmall"]`），脚本逐个写入并分别备份；
  不传 `names` 时仍按 `layout.name`（默认 `detail`）处理，旧配置兼容。
  `layout-reset` 从 `config/<entity>_layout_backup.json`（detail）或 `config/<entity>_<name>_layout_backup.json`（其它布局）恢复。
- 本次实测：PUT layout/detail 200，13 字段全部显示，原生 address 已从布局移除。
- Account 补充：`detail` 与 `detailSmall` 均已写入 10 个自定义字段，原生地址/类型/行业已清除。
  服务端更新后 UI 仍显示旧字段属浏览器缓存，Ctrl+F5 硬刷新即可；`create` 端点 404 不是漏配。

### 按自定义字段检索 / 提速（原生 REST where 过滤）

MCP 的 `Find_Contact` 只支持 `textFilter`（名称/邮件/电话），无法按自定义字段筛；
逐个 `Read` 再本地过滤是 N+1 请求，慢。改用 `scripts/crm_query.py` 走原生 REST，
**服务端 `where` 过滤 + `select` 字段裁剪**，一次请求返回，响应更快、传输更小。

```bash
python scripts/crm_query.py Contact --where cCooperationForm contains 中法文化交流 --select lastName cPotentialGrade
python scripts/crm_query.py Contact --where cTopicTags contains 中法 --where cPotentialGrade equals "A（高）"
python scripts/crm_query.py Contact --fields
python scripts/crm_query.py Contact --select lastName cWechat --json
```

实测要点（2026-12-09）：

- 端点：`GET /api/v1/<Entity>?where[0][field]=<f>&where[0][type]=<t>&where[0][value]=<v>&select=a,b&limit=N`，`X-Api-Key` 鉴权。
- `where` 用方括号格式 `where[i][field|type|value]`，**不能用 JSON 字符串**（`where={"..."}` 会被忽略，返回全部）。反复 `--where` 即多条件 AND。
- 类型实测可用：`contains`（含 multiEnum 字段，如 `cCooperationForm contains 中法文化交流`）、`equals`。常用还有 `in`/`startsWith`/`like`。
- **搜索用 GET；POST 根路径是创建接口（lastName 必填，报 400）；`/Contact/search` 返回 405；`/Contact/action/search` 返回 404。**
- **`select` 必须是逗号分隔单值** `select=lastName,cTopicTags`；`select[0]=x` / `select[]=x` 均被忽略，会返回全部 57 字段。裁剪后降到 ~10 字段。
- 实测三次检索（普通字段 contains、multiEnum contains、多条件 AND）均 `total` 正确；`--fields` 从 `/api/v1/Metadata` 列实体所有字段。
