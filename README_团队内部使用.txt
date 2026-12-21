93crm v1.0.0 — 团队内部使用声明
（CRM 能力抽提自 93skills，仅保留客户/联系人/线索/商机相关脚本、文档与凭证）

【适用范围】
仅限 93号院团队内部使用，禁止对外分享、上传公开仓库或发送给外部人员。
config/credentials.env 含 EspoCRM 团队共享凭证（含管理员账号），
外泄即等于泄露访问权，请妥善保管。

【怎么喊】
CRM库：入库 + 联系方式/介绍（文字 / CSV / 文档）-> EspoCRM 客户/联系人/线索/商机
也支持：客户、联系人、嘉宾、线索、商机的查询/创建/更新。

【无需连接器】
CRM 用内置凭证，无需 ima / 腾讯文档连接器。
环境：Python 3.9+，仅标准库。

【常见报错】
- 403 No access to 'Mcp' scope.：请联系管理员给 API 用户勾选 Mcp scope 并关联 workbuddy 端点。
- 工具数 0：运行 python scripts/crm_features.py preset --level core 批量配置后重试。

【删除安全规则】
任何删除/归档不可逆操作前先提醒确认并列清单；批量删除二次确认；不拆成多次单条绕过。

使用中有问题请联系技能维护人 Michael。
