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

## 销售管理网页面板

安装机器人后运行 `sudo bash install-web.sh`。套餐和流量服务页面会在每次加载时直接通过 VPN-UI API 获取 Inbound 列表，并显示面板实际返回的全部项目，包括 ID、真实协议、端口和启用状态；不会添加虚构条目。若 API 不可用，页面会显示错误，而不是使用假列表。

显示 Inbound 不代表支持为其创建账号。当前销售引擎仅支持创建和续期 VLESS、L2TP、OpenVPN 账号。其他真实 Inbound 仅供查看，必须等对应 provisioning 流程实现并测试后才能销售。网页面板支持新增、编辑和停用流量服务，选择受支持协议的启用 Inbound，并设置每 GB 每月价格、期限、流量范围以及 OpenVPN TCP/UDP。停用会保留服务记录以维护订单历史。


## Web 面板新增功能

以下功能已在当前功能分支实现。合并到 `main` 之前，从 `main` 进行的新安装不会包含这些功能。

### 客户门户
- 客户可在 Telegram 机器人菜单中申请专属门户链接。
- 链接使用随机令牌，有效期为 7 天；数据库只保存令牌哈希。生成新链接会撤销旧链接。
- 客户只能查看自己的订单和账号。如果 VPN-UI API 支持，也会显示实时流量。
- 客户可以在 Telegram 中撤销门户链接。
- 在机器人 `.env` 文件中设置公开 HTTPS 地址，然后重启机器人：
  `WEB_PUBLIC_URL=https://sales.example.com`
  `sudo systemctl restart aminui-sales-bot`

### 优惠活动与推荐奖励
- 管理员可以创建百分比或固定金额优惠码，设置开始/结束日期和使用次数上限，并启用或停用活动。
- 订单被拒绝时会释放已预留的优惠码；付款成功前不会将折扣视为已完成销售。
- 每位客户都有自己的推荐码/链接；禁止自我推荐。
- 推荐奖励金额由管理员设置。只有被推荐客户首次成功购买后才会给推荐人钱包入账，且每位被推荐客户只奖励一次。

### Inbound 监控与销售报表
- 监控页面从 VPN-UI 读取真实 Inbound，并区分启用、禁用和未知状态。
- API 不可用时显示“未知”，不会误报为 Inbound 故障。监控为只读，不会自动重启或修改服务。
- 销售报表支持按日期和订单状态筛选，并可导出格式化 Excel 文件。

### 多管理员与权限
- 主管理员可以创建独立员工账号，初始密码至少 12 个字符，并分配细粒度权限。
- 权限范围包括仪表盘、订单、客户、账号、商品目录、财务、报表、优惠活动、客服、代理商、监控、审计和备份/恢复。
- 每次请求都会重新验证员工状态和权限；停用员工账号后将失去访问权限。
- 本版本明确不包含双因素认证（2FA）。

### 客服工单
- 可按状态筛选工单，并设置状态、优先级、分类和负责人。
- 管理员回复通过 Telegram 发送给客户。

### API v1
主管理员可在 API 页面创建和撤销 API 密钥。原始密钥只显示一次，数据库仅保存 SHA-256 哈希。密钥为只读，并按范围授权。

| 接口 | 所需权限 | 用途 |
|---|---|---|
| `GET /api/v1/summary` | `summary.read` | 客户、活跃账号、订单和收入汇总 |
| `GET /api/v1/orders?limit=50` | `orders.read` | 订单列表，最多 100 条 |
| `GET /api/v1/inbounds` | `inbounds.read` | VPN-UI API 可访问的 Inbound 列表 |

示例：
```bash
curl -H "Authorization: Bearer amin_YOUR_API_KEY" \
  https://sales.example.com/api/v1/summary
```

不要将 API 密钥放入 URL 或源代码仓库。HTTP 401 表示密钥无效或缺少所需权限；Inbound 接口返回 503 可能表示 VPN-UI API 不可用。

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

