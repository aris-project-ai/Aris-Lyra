# 微信 ClawBot 消息平台（weixin_clawbot）

> 状态：契约
> 代码入口：`src/aris/platforms/adapters/weixin_clawbot/`
> 事实查看：`aris services list`、`aris platforms status`

微信 ClawBot 是 Aris 通过腾讯官方 `openclaw-weixin` / iLink 接口接入的个人微信通道。适配器归属 `platforms` 模块，
账号类型为 `weixin_clawbot`；不复用 AstrBot 代码，不自带 Node.js / OpenClaw 运行时，直接用 Python HTTP 客户端实现协议。

官方协议以腾讯 `Tencent/openclaw-weixin` 的 `docs/protocol_zh_CN.md` 为准；该文档明确说明其描述的是客户端行为，
不等于完整服务端契约。协议字段凡本契约未写明的，以官方文档和实测为准，不臆造字段、端点或参数。

## 1. 定位与接入边界

- 只做**个人微信单聊（私聊）**；官方协议与公开资料未声明群聊能力，不实现群聊、不承诺群聊。
- 只做**本人绑定**：使用微信扫码登录并确认；若微信要求数字验证码，则输入验证码后继续。
  不实现绑定他人 Bot 的实名授权流程（`bot_spam_ticket` / 实名 CGI）。
- 不需要公网回调地址或 Webhook；后台在 `platforms` 的 owner 线程 asyncio 循环里运行长轮询与发送。
- 账号配置、凭据、状态分别落在现有平台配置 / 密钥 / 状态体系中：配置只声明账号类型与基础信息，
  `bot_token` 只存密钥文件，其余登录与同步态存账号状态；任何日志与错误信息不得出现 token。
- 一个账号一个适配器实例；沿用 platforms 的账号级隔离、白名单、门控、别名簿、去重与出站队列。
- 与 AstrBot 的共同点是同一套官方接口与同名能力（扫码登录、长轮询、`context_token` 回复、状态机）；
  差异在于本批只交付下文明确列出的核心消息能力，其余列入「未完成」。

## 2. 官方接口约束

- 默认 Bot API：`https://ilinkai.weixin.qq.com`；默认媒体 CDN：`https://novac2c.cdn.weixin.qq.com/c2c`。
- **扫码登录**：`POST /ilink/bot/get_bot_qrcode?bot_type=3` 获取二维码（展示 `qrcode_img_content`），
  用 `GET /ilink/bot/get_qrcode_status?qrcode=...` 长轮询状态，处理 `wait` / `scaned` / `confirmed` /
  `expired` / `need_verifycode` / `scaned_but_redirect` / `binded_redirect` 等状态；
  `confirmed` 后保存 `bot_token`、`ilink_bot_id`、`baseurl`、`ilink_user_id`。
- **请求头与元数据**：按协议携带 `Authorization: Bearer <bot_token>`、`AuthorizationType: ilink_bot_token`、
  `X-WECHAT-UIN`、`iLink-App-Id: bot`、`iLink-App-ClientVersion`；Bot POST 请求带 `base_info`
  （`channel_version`、`bot_agent`）。版本字符串格式按官方规则，不伪造。
- **收消息**：`POST /ilink/bot/getupdates` 长轮询，请求带上次返回的 `get_updates_buf` 游标；
  响应包含消息列表与下一游标；任一错误字段为 `-14` 时暂停该账号会话约 1 小时，其余错误按退避重试。
- **发消息**：`POST /ilink/bot/sendmessage`，每次回复必须带该会话最近入站消息的 `context_token`；
  没有有效 token 时直接返回明确错误，不猜、不省略重试。出站消息带唯一 `client_id` 以支持幂等语义。
- **辅助接口**：`getConfig` / `sendTyping`（输入状态）、`getUploadUrl`（媒体上传）、
  `notifyStart` / `notifyStop` 等按官方协议实现；本批只使用实际交付能力所需的部分（见第 6 节）。
- 上游协议变化只影响适配器目录 `adapters/weixin_clawbot/`；`platforms` 管理层、`chat` 与总线契约不得耦合协议类型。

## 3. 账号、凭据与状态

- `platforms.toml` 的账号条目：`type = "weixin_clawbot"`；支持多账号实例，沿用现有 `id` / `name` /
  `enabled` / `cid` / 白名单 / 门控默认等平台字段。
- 密钥：`bot_token` 存放在 secrets 的现有平台分组下；登录成功后由登录流程写入，不放在 `platforms.toml`。
- 账号状态：保存 `ilink_bot_id`、`baseurl`、`get_updates_buf` 游标、按对话保存的 `context_token`、
  最近同步时间等；账号目录沿用 `<data>/state/platforms/<account>/`。
- 游标只在服务端返回非空 `get_updates_buf` 时推进；重启后从已保存游标续传，首次为空。
- 凭据失效 / 需要重新扫码时进入既有状态机的 `reauth_required`，不静默重试；网络与 5xx 类失败走
  `reconnecting` 退避；不可恢复错误标记 `failed`，其他账号不受影响。

## 4. 登录流程与入口

- **CLI 必须提供完整登录流程**：`aris platforms login <账号 id>`（或等价明确的平台登录子命令）：
  请求二维码 → 终端展示二维码/链接 → 长轮询登录状态 → 需要时提示输入手机上的数字验证码 → 成功后持久化凭据与状态。
- **WebUI 消息平台页**提供同一流程：新建/编辑 `weixin_clawbot` 账号时展示二维码、轮询登录状态、
  输入数字验证码、成功后保存；二维码过期或验证码错误可重新获取 / 重新输入；`reauth_required` 时页面提示重新登录。
- 登录动作不要求公网地址、不依赖 Webhook；CLI 与 WebUI 共用同一后端登录会话实现，不复制协议逻辑。
- 账号登录成功不等于已连接；账号启用与连接仍由 platforms 的启动/重启流程管理。登录凭据持久化后，
  后续启动直接恢复长轮询；若服务端提示已绑定，沿用现有凭据或提示使用已有账号，不重复创建。

## 5. 入站与出站（本批交付范围）

### 入站

- 协议消息归一为 `platforms.contract.Inbound`：`account` 为账号 id，`chat.chat_type = "private"`，
  `chat_id` 为对话对端的不透明 id；`sender`、`sender_name`、平台消息 id（`event_id`）、时间与
  `context_token` 按协议字段提取，缺失字段不编造。
- 文本消息：提取文本内容作为 `text` 进入既有入站管线（白名单 → 门控 → 命令拦截 → `chat.submit`）。
- 语音消息：只取微信云端转写文本；有转写文本则按文本处理，无转写则占位 `[语音]`，不下载音频、不做本地 STT。
- 图片 / 视频 / 文件及其它未支持消息：本批不下载解密，转成明确的占位文本（`[图片]` / `[视频]` /
  `[文件]` / `[未支持的消息]`）进入入站；不得静默吞消息。
- 去重沿用平台层数据库事件去重（平台消息 id + 账号维度）；同一消息重复投递不重复进入会话。
- 每次入站更新该对话的 `context_token` 供后续回复使用；更新状态失败只记 warning，不影响消息入站。
- 别名与展示：平台短名用「微信」；别名簿按现有规则生成与解析，绑定角色、白名单、门控与现有平台语义一致。

### 出站

- 本批只支持**文本回复**：`send_message` 工具经既有 `platforms.send` 路径发送，适配器构造 `sendMessage`
  文本请求，使用该对话最近一次入站的 `context_token` 与新的 `client_id`。
- 无有效 `context_token` 或会话未同步过时返回失败结果（模型侧不重试）；不伪造 token、不主动推送。
- 沿用 `send_message` 的每轮条数上限与同目标频率限制；发送超时按结果未知处理并走现有出站队列，
  重连后按原顺序重发；文本以外的 `quote` / 媒体请求在本批不承诺，按失败或忽略并记日志，不产生错误状态。
- 发送结果 `event_id` 使用平台可得的消息标识（不可得则为空），调用方按 `SendResult` 契约处理。

## 6. 未完成 / 后续能力（本批明确不做）

以下能力在本批不实现，但保留为契约中的待办项，后续接入时扩展对应平台契约与实现，不在本批留占位代码：

- 图片的下载解密与入库、图片发送（含媒体上传、加密、CDN 流程）；
- 视频、文件的接收与发送；语音文件接收；语音消息发送（官方协议也没有发送能力）；
- 引用回复 / quote、输入状态（`getConfig` / `sendTyping`）、其它协议辅助接口；
- 群聊（官方当前资料未声明支持）；绑定他人 Bot 与实名授权流程；
- 表情、红包、小程序、富媒体卡片等其它消息类型；
- 主动推送（没有入站 `context_token` 时不发）。

上述未完成项在 S10.5 施工文档与 `todolist.md` 中登记；不能把“未完成”当成“已支持”，也不能把协议里存在字段当作已实现能力。

## 7. 安全、错误与协议边界

- token 只存密钥文件，不写日志、不进错误回显、不进 WebUI 明文展示；状态文件只存游标与 `context_token`。
- 仅本人绑定；不实现绕过官方限制、账号绑定限制或实名要求的能力。
- 认证/登录类不可恢复错误 → `reauth_required`；`getUpdates` 返回 `-14` → 记录会话暂停并按时长延后重试；
  其余网络/服务端临时错误 → 指数退避；协议字段异常只影响单条消息，不让整条同步循环崩溃。
- 官方协议文档是客户端行为说明，不等同服务端承诺；适配器必须为未知字段/新状态保留安全降级（记日志、占位、
  不越界），并在真实扫码登录 + 收发消息的冒烟测试中验证。若上游协议或微信版本不满足（手机微信版本 / ClawBot 插件），
  给出明确失败原因，不静默重试死循环。

## 8. 测试与验收

- 单元测试用本地 fake HTTP / 假服务器覆盖：二维码登录状态机（含 `need_verifycode`、过期、重定向、确认）、
  请求头与 `base_info`、`getupdates` 游标续传、`-14` 暂停、退避与 `reauth_required`、
  `sendmessage` 携带 `context_token` 与 `client_id`、无 token 失败、入站映射/占位/去重/白名单/门控/别名、
  凭据与状态持久化、账号状态展示；
- CLI 登录流程与 WebUI 消息平台页各有测试；`send_message` 经 `platforms` 的端到端测试使用假适配器/假服务器；
- 不把真实微信账号或真实扫码放入 CI；真实扫码 + 收发文本只作为开发机手工冒烟；
- 验收包含 `aris serve --dry-run`、真实启动、`bash scripts/check.sh` 全绿，并核对本批支持范围与第 6 节一致。
