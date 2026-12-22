# ArenaDraftCompanion

面向 Windows 的炉石竞技场助手。支持普通及地下竞技场的选牌评分、套牌与余牌显示、起手建议、对局策略、历史复盘及 Excel 导入导出。标准排位、狂野排位和乱斗支持按模式显示对局信息。工具在桌面显示建议，出牌与游戏操作由玩家完成。

<a href="https://github.com/user-attachments/assets/28031ed7-2e6e-47c0-ab23-04c6718e189f"><img src="docs/screenshots/arena-history.webp" width="880" height="653" alt="竞技场历史战绩与归档套牌（点击查看原图）" /></a>

## 运行 3.23.1

修复部分 Windows 发行版无法连接 GitHub 检查更新的问题，保留签名和完整性校验。如果使用 3.23.0 时手动点击「检查更新」仍失败，请先手动安装一次 3.23.1，之后即可在助手中更新。

从 3.23.0 起，助手会在启动时和运行期间定期检查 GitHub 主分支（main）上的已签名发行清单。你也可以在主面板或托盘菜单中点击「检查更新」。有新版本时，选择「自动更新」即可下载并校验文件，完成后助手会自动重启，保留设置和对局记录。如果正在打牌，可以稍后再更新。

使用 3.22.1 或更早版本的玩家，请先手动安装一次 3.23.1 或更新版本，之后即可在助手中更新。 [自动更新说明](docs/UPDATES.md)

左侧「对局策略」会把地标纳入出牌比较。费用相同时，助手会比较本回合能解掉哪些随从、能召唤哪些随从以及场攻的变化，并结合地标的剩余使用次数、冷却时间和后续收益给出建议。已纳入比较的例子包括诺莫瑞根的三种形态、起源熔炉和雷兽窟。部分地标和复杂联动尚未覆盖，助手会保守估计收益，请以游戏内实际效果为准。

地下竞技场战败补选后，右侧牌表用黄色亮框标出建议移除的牌。每移除一张，助手都会按当前套牌和单卡强度重新选出最多五张候选。同名牌按份数计算。即使选完立刻移除，候选也会随牌表刷新。

在左侧「对局策略」顶部打开「AI 辅助」，即可查看本回合的操作顺序。最亮的蓝光标出第一步，蓝色箭头指向当前目标。较暗的数字标出后续要打出的手牌、攻击者、英雄技能或地标。开关默认关闭，设置仅在本次运行期间有效。助手根据游戏日志和窗口大小估算位置，标记可能有偏差。请核对目标后自行操作，助手不会代为出牌、攻击或结束回合。

左侧战斗策略会合计本回合费用内可直接打向敌方英雄的已知法术伤害。足以斩杀时优先显示出牌顺序、目标、费用与对手血甲。有奥秘时请先确认结算结果。

一.完整本地包解压后双击 `Start.cmd`，也可以直接打开 `release/ArenaDraftCompanion-3.23.1.exe`。关闭主面板会将程序收回托盘。右键托盘图标可打开主面板、切换浮层或退出。游戏浮层适用于炉石窗口或无边框模式。简中画面识别使用 Windows 本地 OCR。

二.选完职业、传说团队或普通候选牌后，助手会自动读取下一组，并在需要时显示等待和自动重试。识别右栏时会用费用数字辅助核对牌名。读到可信的完整套牌列表和计数后，会校正先前的临时识别结果并保留已确认的重复卡。

<a href="https://github.com/user-attachments/assets/569eecb4-1365-4072-9ea8-fee785b62915"><img src="docs/screenshots/mulligan.webp" width="1120" height="544" alt="起手换牌建议与当前余牌（点击查看原图）" /></a>

三.地下竞技场重选时，助手会核对「1/5」至「5/5」的轮次与当前候选。捕获画面暂时不可用时会尝试备用来源，恢复后继续识别。牌名在 15 秒后仍缺失时，评分浮层按原牌位显示已确认的牌，并在牌名核对成功后补齐。

<a href="https://github.com/user-attachments/assets/7f32afe2-325a-4811-abe1-3feb67eb19e9"><img src="docs/screenshots/redraft-pick.webp" width="1056" height="650" alt="地下竞技场重选时的三张候选牌与评分（点击查看原图）" /></a>

<a href="https://github.com/user-attachments/assets/44b07868-6884-4404-aa62-9ffe23063404"><img src="docs/screenshots/redraft-remove.webp" width="1056" height="653" alt="地下竞技场重选后移除五张牌（点击查看原图）" /></a>

四.右栏「曲线与标签」可在同一张图查看「高胜套牌费用曲线参考」和「当前套牌」。选牌后半段会更重视补齐可用于早期站场、解场的卡，并对超过参考数量的 7 费以上卡牌扣分。对局浮层的「下回合计划」列出预计费用、出牌顺序和可用条件，对手行动结算后会重新计算。 [更新记录](CHANGELOG.md) · [3.23.1 验证记录](logs/3.23.1-verification.md)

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
| `app/` | 3.23.1 源码、OCR 脚本和测试 |
| `app/data/` | 本地运行资源、统计导入模板 |
| `assets/` | 本地打包图标 |
| `scripts/` | 源码运行、测试、打包和策略回放脚本 |
| `docs/` | 数据来源、开发、发布及日志说明 |
| `logs/` | 版本验证记录 |
| `release/` | 3.23.1 EXE 和文件校验值 |

## 从源码运行

使用装有 Tkinter 的 64 位 Python 3.12。下面的命令在项目根目录运行。若来自 Git 工作树，先按数据来源文档准备本地资源。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\scripts\run.ps1
```

用 `-StartInTray` 从托盘启动，用 `-Manual` 打开独立的手动选牌界面。完整测试、打包和日志路径见开发说明。[开发说明](docs/DEVELOPMENT.md)

## GitHub 发布

Git 工作树可提交源码、脚本、合成测试和脱敏验证记录。`.gitignore` 已排除完整本地包中的 EXE 和待核对授权的资源。发布前由项目作者选定源码许可证，并按数据来源说明核对卡图、卡牌资料和统计快照的再分发条件。完整图像库位于 release/data/，可执行文件内另有基础卡图。 [GitHub 许可证说明](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository) · [数据来源](docs/DATA_SOURCES.md) · [发布说明](docs/PUBLISHING.md)
