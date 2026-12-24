# VPN-UI Telegram 销售机器人

这是一个用于销售和管理 VPN 账号的 Telegram 机器人，通过 HTTP API 连接到一个 VPN-UI 面板实例，并使用 SQLite 保存本地应用数据。

## 功能

- 波斯语客户菜单，以及 Telegram 图形化管理员菜单。
- 固定套餐和按流量计价的服务（流量 × 每 GB 每月价格 × 月数）。
- 客户可自选用户名，机器人和面板都会检查用户名是否重复。
- 银行卡转账付款：客户提交付款凭证，由管理员手动批准或拒绝。
- 创建 VLESS 和 L2TP 账号；L2TP/IPsec PSK 从所选 inbound 设置中读取。
- 当连接的面板版本提供相应接口时，获取并发送 OpenVPN TCP/UDP 配置文件。
- 每位客户一次的 VLESS 试用：1 GB、24 小时，由管理员选择试用 inbound。
- 账号列表、续费、流量查询、启用/禁用/删除账号、客服消息、群发通知和数据库备份。
- 使用 Fernet 加密保存的账号凭据。

机器人管理单个已连接 VPN-UI 实例中的兼容 inbound，并不是多面板管理系统。本版本尚未实现 WireGuard 和 OpenConnect 账号创建。

## 环境要求

- Ubuntu 22.04 或 24.04
- Python 3.10+
- Telegram Bot Token 和管理员的数字 Telegram ID
- 具有 inbound/客户端管理权限且可访问的 VPN-UI 面板账号
- 客户能够访问的公网 VPN IP 地址或域名

## 安装

```bash
git clone https://github.com/amiinnoriizade-lang/aminui-sales-bot.git
cd aminui-sales-bot
sudo bash install.sh
```

安装程序会询问 Telegram Token、管理员 ID 和 VPN-UI 面板连接信息。输入密钥时不会回显，并会以受限权限保存到 `.env` 文件。加密密钥只生成一次；请安全备份，保存账号凭据后不要更换该密钥。

默认安装目录为 `/opt/aminui-sales-bot`，安装程序会创建 `aminui-sales-bot.service` 并自动启动服务。如果启动失败，安装将停止并显示服务日志。可通过 `APP_DIR` 修改应用目录。

启动并查看服务：

```bash
sudo systemctl start aminui-sales-bot
sudo systemctl status aminui-sales-bot --no-pager
sudo journalctl -u aminui-sales-bot -f
```

## Telegram 首次配置

1. 使用管理员账号向机器人发送 `/start`。
2. 打开 **مدیریت ربات**（机器人管理）。
3. 检查面板连接并查看可用 inbound。
4. 为免费试用账号选择一个启用状态的 VLESS inbound。
5. 创建固定套餐或按流量计价的套餐，并为每个套餐选择 inbound。
6. 设置银行卡号、持卡人姓名和付款说明。
7. 运行 `/paneltest`，检查面板 API 的读取权限。

创建账号会在已连接的面板中写入真实客户端。正式向客户提供服务前，请使用测试账号验证实际 VPN-UI 版本和所选 inbound。

## 安全

- 不要将 `.env`、环境文件备份、SQLite 数据库或面板凭据提交到 GitHub。
- 请在安全位置同时备份 `.env` 和 SQLite 数据库。
- 妥善保存 `APP_ENCRYPTION_KEY`；没有它就无法解密已加密的凭据。
- 必须验证 TLS 证书。
- 每个 Telegram Bot Token 只运行一个 polling 实例，以避免轮询冲突。


## 项目支持钱包

**TRON（TRX / TRC20 网络）**
`TUqbpFe8XmL2qcEdQ77SybMU8YW5vf2qGn`

**Bitcoin（BTC）**
`17F1gSMENRr5tAmTnPEoduvtSGGY3KMVzB`

**Polygon**
`0x88B8841E9f47B57f7fd1bBb6375FcA6CB786EE28`

**USDT（TRC20）**
`TFUvPCaon7eBk1Xaoce3geZPjnks3kEaqW`

**BNB**
`0x88B8841E9f47B57f7fd1bBb6375FcA6CB786EE28`

**Ethereum（ETH）**
`0x88B8841E9f47B57f7fd1bBb6375FcA6CB786EE28`

请务必选择正确的币种和网络。使用错误网络转账可能导致资产永久丢失。

## 完整安装

在服务器上执行：

```bash
git clone https://github.com/amiinnoriizade-lang/aminui-sales-bot.git
cd aminui-sales-bot
sudo bash install.sh
```

安装程序会询问 Telegram Bot Token、管理员数字 ID、VPN-UI 面板地址（包含端口和基础路径）、面板用户名和密码，以及可选的公网 VPN IP 或域名。输入密钥时不会显示内容，并以受限权限保存到 `.env`。加密密钥只生成一次；请安全备份，保存账号凭据后不要更换。

默认安装目录：`/opt/aminui-sales-bot`。systemd 服务：`aminui-sales-bot.service`。可通过 `APP_DIR` 指定其他目录。

启动并查看服务：

```bash
sudo systemctl start aminui-sales-bot
sudo systemctl status aminui-sales-bot --no-pager
sudo journalctl -u aminui-sales-bot -f
```

## Telegram 首次配置

1. 使用管理员账号发送 `/start`。
2. 打开 **مدیریت ربات**（机器人管理）。
3. 检查面板连接并查看 inbound 列表。
4. 为免费试用选择一个启用状态的 VLESS inbound。
5. 创建固定套餐或流量套餐，并为每个套餐指定 inbound。
6. 设置银行卡号、持卡人姓名和付款说明。
7. 运行 `/paneltest` 检查面板 API 读取权限。

创建账号会在连接的面板中写入真实客户端。正式销售前，请用测试账号验证实际面板版本和所选 inbound。

## 更新

以 root 身份进入已安装的应用目录后执行：

```bash
cd /opt/aminui-sales-bot
sudo bash update.sh
```

更新程序会备份源代码、`.env` 和默认 SQLite 数据库，然后安装依赖、编译代码并运行单元测试。只有更新前服务处于运行状态时，才会在更新成功后重启服务。如果安装在其他目录，请先进入实际安装目录。

## 测试

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## 安全

请在安全位置同时备份 `.env` 和 SQLite 数据库，并妥善保存 `APP_ENCRYPTION_KEY`。必须验证 TLS 证书。不要将密钥或数据库上传到 GitHub。每个 Telegram Bot Token 只运行一个 polling 实例。

## 功能与支付方式状态

| 模块 | 当前版本状态 |
|---|---|
| Telegram 机器人、客户与订单管理 | 已实现；需要配置 Bot Token 和管理员 ID |
| VPN 账号创建与续期 | 支持 VLESS、L2TP、OpenVPN；需在连接的 VPN-UI 版本上验证 API 兼容性 |
| Telegram Stars | 机器人内数字服务支付，校验订单归属、金额和交易 ID |
| ZarinPal / Zibal | 网页支付；需要商户账户、有效密钥、HTTPS 和真实交易测试 |
| Coino Live | 托管式加密货币支付；需要 API Key、Webhook Secret 并配置 webhook |
| 直接加密货币钱包 | 生成金额发票并提交 TXID，由管理员人工核验；没有自动区块链监控 |
| 银行卡转账 | 仅网页支付；提交银行参考号/凭证，由管理员人工审核 |
| 自定义 REST 网关 | 需要兼容已记录的 API 契约；其他服务可能需要专用适配器 |
| 代理与财务 | 按当前实现提供代理管理、价格、限额、钱包、佣金和结算；真实财务使用前请先用测试数据验证 |
| 客户门户、优惠与推荐 | 详见下方网页面板功能 |
| API v1 | 只读；不能修改订单或 VPN 账号 |
| 多面板/多 VPN 服务器 | 不支持；应用只连接一个 VPN-UI 实例 |
| WireGuard / OpenConnect 账号创建 | 当前销售引擎尚未实现 |
| 双因素认证 2FA | 当前版本不提供 |
| 直接钱包自动付款确认 | 不提供；必须由管理员核验 TXID 并批准 |

**重要说明：**在设置中启用支付方式，并不代表已完成商户验证、密钥配置、callback/webhook 设置和真实交易测试。银行卡转账及直接钱包均需人工审核。Telegram 内的数字服务购买应使用 Telegram Stars。

- 客户门户需要在 `WEB_PUBLIC_URL` 中配置公开 HTTPS 地址。
- Inbound 监控和 API v1 均为只读，不会自动修改或重启服务。
- 推荐奖励会记录在钱包和流水中；不要误认为结账时已支持自动抵扣。
- 应用备份不能替代完整 VPS 快照；升级前请另行备份。


## 销售管理网页面板

安装机器人后运行 `sudo bash install-web.sh`。套餐和流量服务页面会在每次加载时直接通过 VPN-UI API 获取 Inbound 列表，并显示面板实际返回的全部项目，包括 ID、真实协议、端口和启用状态；不会添加虚构条目。若 API 不可用，页面会显示错误，而不是使用假列表。

显示 Inbound 不代表支持为其创建账号。当前销售引擎仅支持创建和续期 VLESS、L2TP、OpenVPN 账号。其他真实 Inbound 仅供查看，必须等对应 provisioning 流程实现并测试后才能销售。网页面板支持新增、编辑和停用流量服务，选择受支持协议的启用 Inbound，并设置每 GB 每月价格、期限、流量范围以及 OpenVPN TCP/UDP。停用会保留服务记录以维护订单历史。



## 网页管理面板的扩展功能

### 客户专属门户
- 客户可从 Telegram 机器人获取专属随机令牌链接；SQLite 只保存令牌的 SHA-256 摘要，链接有效期为 7 天。
- 重新生成链接会撤销旧链接。客户也可以在机器人中撤销所有有效门户链接。
- 门户仅显示该客户自己的账号、最近订单，以及 VPN-UI API 可用时的流量使用情况；不会显示密码或连接密钥。
- 运行 `install-web.sh` 时设置公开 HTTPS 地址 `WEB_PUBLIC_URL`。未设置时客户门户链接保持禁用。

### 优惠活动和推荐奖励
- 管理员可以创建百分比或固定金额优惠码，设置开始/结束时间和使用次数限制，并启用或停用活动。
- 每位客户每个优惠码只能预留一次；付款及账号配置成功后才正式核销，订单被拒绝时释放预留。
- 每位客户都有专属推荐链接。只有被邀请客户首次成功购买后才发放一次奖励。奖励金额可在优惠活动页面设置，并记录在客户钱包流水中。
- 当前版本的钱包用于记录推荐奖励余额和流水；结账时自动抵扣尚未启用。

### 报表和 Inbound 监控
- 销售报表支持日期和状态筛选、收入汇总及每日成功销售统计。
- Excel 导出包含汇总和最多 10,000 条订单记录；网页表格最多显示 300 条。
- Inbound 监控为只读。如果 VPN-UI API 不可用，状态会显示为“未知”，不会把所有 Inbound 错误标记为离线，也不会自动重启或修改服务。

### 工单和多管理员
- 客服中心支持工单状态、优先级、分类、负责人分配，并可通过 Telegram 向客户发送回复。
- 主管理员可以创建独立员工账号，并为订单、客户、账号、商品目录、支付、报表、优惠、客服、代理、监控、审计和备份分配细粒度权限。
- 员工密码以哈希形式保存；每次请求都会重新检查账号状态和权限。同一 IP/用户名组合在 15 分钟内连续登录失败 8 次后会受到限制。
- 管理操作以及 API 密钥的创建/撤销会写入活动日志。

### API v1
- API 仅支持读取，使用带有作用域的 Bearer 密钥：`summary.read`、`orders.read`、`inbounds.read`。
- 接口：`GET /api/v1/summary`、`GET /api/v1/orders`、`GET /api/v1/inbounds`。
- 原始密钥只显示一次；数据库仅保存 SHA-256 摘要。管理员可以随时撤销密钥。
- 详见 [API 文档](docs/API.md)。

本版本按项目决定不包含双因素认证（2FA）。API v1 不能修改订单、批准付款、创建/删除账号或更改 Inbound。应用仍然只连接一个 VPN-UI 实例。


## 当前版本新增功能

本次为增量补充，保留原有说明和功能。旧文档中关于单个面板的描述对应此前版本；当前版本新增了多面板管理能力。

- **多个 VPN-UI 面板：**注册 HTTPS 面板、测试连接、将唯一 Inbound ID 映射到套餐，并在创建和续订账号时保留所属面板。参见[多面板管理指南](docs/MULTI_VPNUI.md)。
- **客户自助门户：**从账号所属面板查看订阅、状态、流量使用量和剩余流量；面板 API 支持时可安全下载连接配置。参见[客户门户与智能通知指南](docs/CUSTOMER_PORTAL_AND_ALERTS.md)。
- **智能流量通知：**达到设定流量阈值时通知客户，并避免在同一配额周期内重复发送。
