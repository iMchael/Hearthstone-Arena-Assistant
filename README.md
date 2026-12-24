# ArenaDraftCompanion

<!-- announcements:start -->

## 更新公告

- **2026-12-24 · v3.27.0**　主面板新增「更新公告」，可回看最近 5 版的变化。新公告会在空闲时提醒一次。
- **2026-12-24 · v3.26.0**　左侧斩杀线区分稳定伤害和随机上限，5 费起优先出牌。选牌时更容易识别异画卡牌。
- **2026-12-24 · v3.25.0**　恢复职业评级，补充估算均胜场和 12 胜率。每次启动及每隔 6 小时刷新，断网时保留上次数据和日期。
- **2026-12-22 · v3.24.0**　新增 Windows 32 位、Apple 芯片和 Intel Mac 安装包，按电脑类型提供下载与更新。
- **2026-12-22 · v3.23.1**　修复部分 Windows 电脑检查更新时无法连接 GitHub 的问题。

[下载最新版本](#下载-3270) · [完整更新记录](CHANGELOG.md)

<!-- announcements:end -->

面向 Windows 和 macOS 的炉石竞技场助手。支持普通及地下竞技场的选牌评分、套牌与余牌显示、起手建议、对局策略、历史复盘及 Excel 导入导出。标准排位、狂野排位和乱斗支持按模式显示对局信息。工具在桌面显示建议，出牌与游戏操作由玩家完成。

## 下载 3.27.0

选择与你的电脑匹配的一项，直接下载表中的文件，无需下载整个仓库。

| 系统 | 电脑类型 | 下载 |
| --- | --- | --- |
| Windows 10 / 11 | 64 位，Intel 或 AMD | **[Windows 64 位 · EXE](https://media.githubusercontent.com/media/iMchael/Hearthstone-Arena-Assistant/main/release/ArenaDraftCompanion-3.27.0.exe)** |
| Windows 10 | 32 位操作系统 | **[Windows 32 位 · EXE](https://media.githubusercontent.com/media/iMchael/Hearthstone-Arena-Assistant/main/release/ArenaDraftCompanion-3.27.0-x86.exe)** |
| macOS 15 或更新版本 | Apple 芯片（M 系列） | **[Mac · Apple 芯片 · ZIP](https://media.githubusercontent.com/media/iMchael/Hearthstone-Arena-Assistant/main/release/ArenaDraftCompanion-3.27.0-macos-arm64.zip)** |
| macOS 15 或更新版本 | Intel 处理器 | **[Mac · Intel · ZIP](https://media.githubusercontent.com/media/iMchael/Hearthstone-Arena-Assistant/main/release/ArenaDraftCompanion-3.27.0-macos-x86_64.zip)** |

**Windows**　进入「设置 → 系统 → 关于」，按[系统类型](https://support.microsoft.com/zh-cn/windows/experience/compatibility/32-bit-and-64-bit-windows-frequently-asked-questions)选择。保存到可写文件夹，保留文件原名，双击 EXE 运行。

**Mac**　打开「苹果菜单 → 关于本机」，查看[芯片或处理器](https://support.apple.com/zh-cn/116943)。解压 ZIP，将 ArenaDraftCompanion.app 移至「应用程序」。Mac 版采用本地临时签名（ad hoc），尚未通过 Apple 公证，系统可能阻止打开。

**可选资源**　程序已含基础卡图。如需完整卡面，可另下[离线卡图库](https://media.githubusercontent.com/media/iMchael/Hearthstone-Arena-Assistant/main/release/data/card-art.sqlite3)。安装位置、Mac 权限和各平台功能见[分平台说明](docs/PLATFORMS.md)。

上表列出适配目标。查看[实际验证范围](logs/3.27.0-verification.md) · [文件校验值](release/SHA256SUMS.txt) · [自动更新](docs/UPDATES.md)

<a href="https://github.com/user-attachments/assets/28031ed7-2e6e-47c0-ab23-04c6718e189f"><img src="docs/screenshots/arena-history.webp" width="880" height="653" alt="竞技场历史战绩与归档套牌（点击查看原图）" /></a>

## 选牌评级与卡池

打开助手后，先用本地数据展示评级，再在后台更新职业和卡牌统计。运行期间每隔 6 小时自动刷新，也可以手动刷新。若某项统计暂时无法获取，助手会保留上次可用的评级。请留意样本日期和赛制，尤其是在版本更替后。

职业评级依据对应赛制的职业胜率。普通竞技场缺少同赛制统计时，标有「地下」的数据仅供参考。平均胜场和 12 胜率带有估算标记时，表示按胜率和胜负规则推算，不能当作实际战绩。 [数据来源与说明](docs/DATA_SOURCES.md)

## Windows 版使用说明

Mac 版的启动方式和支持功能请查看[分平台说明](docs/PLATFORMS.md)。

从 3.23.0 起，助手会在启动时和运行期间定期检查 GitHub 主分支（main）上的已签名发行清单。你也可以在主面板或托盘菜单中点击「检查更新」。有新版本时，选择「自动更新」即可下载并校验文件，完成后助手会自动重启，保留设置和对局记录。如果正在打牌，可以稍后再更新。

使用 3.22.1 或更早版本，或使用 3.23.0 且检查更新失败时，请先手动安装一次 3.27.0。 [自动更新说明](docs/UPDATES.md)

左侧「对局策略」会把地标纳入出牌比较。费用相同时，助手会比较本回合能解掉哪些随从、能召唤哪些随从以及场攻的变化，并结合地标的剩余使用次数、冷却时间和后续收益给出建议。已纳入比较的例子包括诺莫瑞根的三种形态、起源熔炉和雷兽窟。部分地标和复杂联动尚未覆盖，助手会保守估计收益，请以游戏内实际效果为准。

地下竞技场战败补选后，右侧牌表用黄色亮框标出建议移除的牌。每移除一张，助手都会按当前套牌和单卡强度重新选出最多五张候选。同名牌按份数计算。即使选完立刻移除，候选也会随牌表刷新。

在左侧「对局策略」顶部打开「AI 辅助」，即可查看本回合的操作顺序。最亮的蓝光标出第一步，蓝色箭头指向当前目标。较暗的数字标出后续要打出的手牌、攻击者、英雄技能或地标。开关默认关闭，设置仅在本次运行期间有效。助手根据游戏日志和窗口大小估算位置，标记可能有偏差。请核对目标后自行操作，助手不会代为出牌、攻击或结束回合。

左侧「对局策略」常驻显示「斩杀线」和「敌方血甲」。斩杀线是根据已识别的动作、可用费用和目标，估算本回合能对敌方英雄造成的最大伤害。助手会比较随从攻击、武器攻击和手牌直伤的先后顺序，判断能否打掉对手剩余的生命值和护甲。

例如，先攻击敌方英雄，再用「淤泥桶」时，助手会按攻击后的生命值重新判断目标。如果敌方英雄的生命值在所有敌人中最低且没有并列，这 4 点伤害就能打到英雄。若与其他敌人并列最低，命中英雄只是一种可能。

部分地标和随从的随机伤害也会参与估算。「随机上限」指随机效果命中英雄时可能达到的总伤害，不能当作保底伤害。出现「搜索未完成」时，助手可能遗漏其他组合。遇到奥秘请先确认实际结算结果。

法力水晶上限达到 5 点后，助手会优先安排可打出的手牌，通常把英雄技能留到出牌后用余费发动。即使本回合只剩 2 费，这条规则仍然适用。能完成斩杀、解除致命威胁、补掉 5/1 等高威胁随从，或需要先用技能触发手牌效果时，仍可能建议先用技能。

一.下载完整本地包后解压并双击 `Start.cmd`，也可以直接打开 `release/` 下对应的 EXE。关闭主面板会将程序收回托盘。右键托盘图标可打开主面板、切换浮层或退出。游戏浮层适用于炉石窗口或无边框模式。简中画面识别使用 Windows 本地 OCR。

二.选完职业、传说团队或普通候选牌后，助手会自动读取下一组，并在需要时显示等待和自动重试。本版加快了牌名匹配。遇到异画等特殊卡面时，助手还会核对位置偏低的牌名，并尝试合并被拆开识别的汉字。识别右栏时会用费用数字辅助核对牌名。读到可信的完整套牌列表和计数后，会校正先前的临时识别结果并保留已确认的重复卡。

<a href="https://github.com/user-attachments/assets/569eecb4-1365-4072-9ea8-fee785b62915"><img src="docs/screenshots/mulligan.webp" width="1120" height="544" alt="起手换牌建议与当前余牌（点击查看原图）" /></a>

三.地下竞技场重选时，助手会核对「1/5」至「5/5」的轮次与当前候选。捕获画面暂时不可用时会尝试备用来源，恢复后继续识别。牌名在 15 秒后仍缺失时，评分浮层按原牌位显示已确认的牌，并在牌名核对成功后补齐。

<a href="https://github.com/user-attachments/assets/7f32afe2-325a-4811-abe1-3feb67eb19e9"><img src="docs/screenshots/redraft-pick.webp" width="1056" height="650" alt="地下竞技场重选时的三张候选牌与评分（点击查看原图）" /></a>

<a href="https://github.com/user-attachments/assets/44b07868-6884-4404-aa62-9ffe23063404"><img src="docs/screenshots/redraft-remove.webp" width="1056" height="653" alt="地下竞技场重选后移除五张牌（点击查看原图）" /></a>

四.右栏「曲线与标签」可在同一张图查看「高胜套牌费用曲线参考」和「当前套牌」。选牌后半段会更重视补齐可用于早期站场、解场的卡，并对超过参考数量的 7 费以上卡牌扣分。对局浮层的「下回合计划」列出预计费用、出牌顺序和可用条件，对手行动结算后会重新计算。 [更新记录](CHANGELOG.md) · [3.27.0 验证记录](logs/3.27.0-verification.md)

五.排位中，右侧可查看当前套牌和已核对余牌。对手套牌类型依据公开可见的卡牌匹配标准或狂野参考样本，证据不足时会提示待确认。乱斗中，右侧显示己方手牌和本局见过的牌。收藏中打开一副套牌后，助手可以根据游戏日志核对完整牌表。

六.传统对战选中一副套牌后可在右侧查看完整牌表。可从收藏复制套牌代码，通过托盘菜单手动预览。拼装时，左侧策略会比较四个替换选项。

七.排位开局后可在左侧查看对局策略，右侧牌表会以本局匹配时记录的套牌为准。

<a href="https://github.com/user-attachments/assets/baaf4f1b-7133-4ba3-8623-3204bc685c85"><img src="docs/screenshots/battle-advice.webp" width="1120" height="501" alt="对局策略、卡牌选择与余牌面板（点击查看原图）" /></a>

八.右侧套牌使用离线卡图库显示列表简略图和悬停卡面。移动程序时请保留 `release/data/card-art.sqlite3` 与 EXE 的目录关系。

<a href="https://github.com/user-attachments/assets/601e7bac-1bf1-4f63-bac8-9c55e7f81a5d"><img src="docs/screenshots/card-preview.webp" width="640" height="988" alt="悬停预览卡牌与剩余牌库（点击查看原图）" /></a>

对局时，右下角显示对手牌库的疫病数与海拉状态。右侧「对局」页的「机制计数」可展开，≥ 表示日志确认的下限。

## 目录

| 路径 | 内容 |
| --- | --- |
| `app/` | 3.27.0 源码、OCR 脚本和测试 |
| `app/data/` | 本地运行资源、统计导入模板 |
| `assets/` | 本地打包图标 |
| `scripts/` | 源码运行、测试、打包和策略回放脚本 |
| `docs/` | 数据来源、开发、发布及日志说明 |
| `logs/` | 版本验证记录 |
| `release/` | 3.27.0 Windows 程序、Mac 安装包、签名更新清单和校验值 |

## 从源码运行

下例适用于 Windows 64 位，使用装有 Tkinter 的 Python 3.12。其他平台的依赖见[开发说明](docs/DEVELOPMENT.md)。在项目根目录运行以下命令。若来自 Git 工作树，先按数据来源文档准备本地资源。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\scripts\run.ps1
```

用 `-StartInTray` 从托盘启动，用 `-Manual` 打开独立的手动选牌界面。完整测试、打包和日志路径见开发说明。[开发说明](docs/DEVELOPMENT.md)

## GitHub 发布

Git 工作树可提交源码、脚本、合成测试和脱敏验证记录。仓库通过 Git LFS 管理四份发行文件和两份大型卡图资源。源码开发请先执行 `git lfs pull`。发布前由项目作者选定源码许可证，并按数据来源说明核对卡图、卡牌资料和统计快照的再分发条件。完整图像库位于 release/data/，可执行文件内另有基础卡图。 [GitHub 许可证说明](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository) · [数据来源](docs/DATA_SOURCES.md) · [发布说明](docs/PUBLISHING.md)
