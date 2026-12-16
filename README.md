# AI Quota Watch

用本机已登录的 Codex 和 Antigravity CLI 读取用量，提前提醒周额度刷新、重置卡到期和临时刷新公告。时间按北京时间显示。程序只读额度，不发送推理请求，不购买或兑换重置卡。

| 事件 | 触发条件 |
| --- | --- |
| 常规周刷新 | 每个有刷新时间的额度组进入最后 24 小时，余额为 0 或 100% 也提醒 |
| 重置卡 | 每张可用卡进入最后 72 小时。接口缺少卡片详情时提醒检查 |
| 临时刷新 | [codex-reset.com](https://codex-reset.com/) 的公开帖子符合预告规则，或 [AGY Resets](https://agyresets.com/) 返回明确的 scheduled_reset |
| 免费预告源失效 | 同一来源连续 3 次检查失败时通知，切换后 24 小时仍未恢复时再次通知 |
| 账户查询异常 | 同一来源连续 6 小时不可用后提醒，每天最多一次 |

程序每 5 分钟执行一次，正常情况下账户数据缓存 15 分钟。首次进入提醒窗口即发送，失败会重试。没有给出时间的额度组只显示余额。账户暂不可用时，周提醒会注明上次记录时间，避免把缓存说成实时情况。离线期间可能延迟或错过提醒。临时预告依赖第三方数据及英文措辞，存在漏报和误报。

## 运行

需要 Linux、Python 3.9+、时区数据，以及支持账户额度查询的 Codex CLI 和 [Antigravity CLI](https://antigravity.google/docs/cli/commands/usage/)。分别用自己的订阅账号登录。服务使用 Codex app-server 的 account/rateLimits/read 和 agy usage --json。请先运行离线测试和只读检查。

```sh
python3 -m unittest
python3 watch.py
```

可用 CODEX_BIN、AGY_BIN 指定绝对路径，用 CODEX_HOME 选择已登录的资料目录。默认从 PATH 查找程序。可选的 WATCH_GOOGLE_SNAPSHOT 指向本机受保护的 JSON 文件，只有在 Google CLI 不可用时读取。文件包含 Unix 秒时间 as_of 和 rows 数组，每行依次为组名、周期（weekly 或 5h）、剩余百分比和下次重置的 Unix 秒或 null。超过一小时的快照不会作为新读数使用。

## 可选的 Apify 备用查询

默认无需 Apify。只在确实需要自动付费补查时，把有相应权限的 API Token 存为 <code>~/.config/ai-quota-watch/apify.token</code>，文件权限设为 600。请勿提交凭据。普通检查和 <code>--inspect</code> 不启动 Actor。运行 <code>--run</code> 或 <code>--announce</code> 时适用以下规则。

- Codex 和 Antigravity 分别累计连续失败次数。请求失败、数据过期或格式失效均计入。前两次只记录，第 3 次才通知并启用备用查询。两个来源同时达到阈值时合并通知，先后达到时分别通知。成功读取一次即清零，包括没有新预告的情况。限流等待期间跳过的请求不计数。个人账户查询失败不会触发付费。
- 免费源每 5 分钟继续检查。把达到阈值的来源对应的 X 账号合并成一条查询，最多返回 40 条，每小时最多一次。故障窗口从首次达到阈值开始，所有达到阈值的来源恢复即停。持续 24 小时未恢复也停止，并再次通知。不会自动延长。
- 每个故障窗口最多 24 次，调用前先保存计数，超时也占用一次。使用 [X Tweet Scraper](https://apify.com/scrape.badger/twitter-tweets-scraper)，向 [Apify API](https://docs.apify.com/api/v2/actor-run-sync-get-dataset-items-post) 提交每次 0.006 美元的费用上限（24 次合计 0.144 美元）。额度不足、价格变动或套餐受限可能导致补查失败。无凭据和查询失败均有通知。
- 仅搜索公开帖子，账号用量和通知配置不发送到 Apify。帖子匹配采用规则，结合 Lark 等自定义适配器按原帖链接去重。

## 私有通知适配器

将 WATCH_NOTIFY 设置为可信的可执行文件绝对路径。程序将事件摘要作为唯一参数传入，将 UTF-8 纯文本消息通过标准输入传入。适配器选定私聊收件人，确认平台接受消息后以 0 退出。可将参数用作发送幂等键。请在仓库外管理适配器、凭据和收件人配置。调试时可使用单独的 WATCH_STATE_DIR，避免影响正式提醒。

运行 python3 watch.py --run 发送到期提醒，--announce 额外发送一次启用摘要，--inspect 离线查看上次检查。状态默认写入 ~/.local/state/ai-quota-watch，包含额度数据、刷新时间及去重摘要。每个用户应使用独立的状态目录。不要发布本地状态或 CLI 账号文件。

## systemd 用户服务

将代码放到 ~/.local/lib/ai-quota-watch/app。用权限 600 的 ~/.config/ai-quota-watch/runtime.env 配置 WATCH_NOTIFY、CODEX_BIN、AGY_BIN 和必要的 CODEX_HOME。使用绝对路径。服务进程必须可以访问对应账号的 OAuth 登录状态。

```sh
mkdir -p ~/.config/systemd/user
cp systemd/ai-quota-watch.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now ai-quota-watch.timer
systemctl --user start ai-quota-watch.service
python3 watch.py --inspect
```

可通过 systemctl --user disable --now ai-quota-watch.timer 停止定时检查。宿主机需要保持在线，注销后运行还需要用户服务支持 linger。
