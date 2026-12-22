# 炉石竞技场助手 · 分平台安装指南

请在 [GitHub 首页顶部的下载表](https://github.com/iMchael/Hearthstone-Arena-Assistant#readme) 选择一个与电脑匹配的文件。下表以 3.24.0 为例，后续版本的数字会变化。

| 电脑 | 下载文件 |
| --- | --- |
| Windows 10 / 11，64 位 x64 | `ArenaDraftCompanion-3.24.0.exe` |
| Windows 10，32 位 x86 | `ArenaDraftCompanion-3.24.0-x86.exe` |
| Mac，Apple 芯片（M 系列） | `ArenaDraftCompanion-3.24.0-macos-arm64.zip` |
| Mac，Intel 处理器 | `ArenaDraftCompanion-3.24.0-macos-x86_64.zip` |

- **Windows** 在「设置 → 系统 → 关于」查看「系统类型」。以操作系统位数为准。Windows 11 仅有 64 位版本，详见[微软说明](https://support.microsoft.com/en-gb/windows/experience/compatibility/32-bit-and-64-bit-windows-frequently-asked-questions)。
- **Mac** 建议使用 macOS 15 或更高版本。在苹果菜单  →「关于本机」查看「芯片」或「处理器」，详见 [Apple 机型识别说明](https://support.apple.com/zh-cn/116943)。

上述系统范围针对助手。请另行确认电脑能运行当前的炉石客户端。各平台已完成的测试和待验证项目见 [3.24.0 验证记录](../logs/3.24.0-verification.md)。

## Windows 安装

将对应的 EXE 保存到有写入权限的独立文件夹，保留原文件名，双击运行。若使用完整压缩包，先「全部提取」。可选的完整卡图库放在 EXE 同级的 `data` 文件夹里，即 `data\card-art.sqlite3`。缺少完整卡图时仍可使用选牌工作台。

需要手动识别三张牌时，用 `Win + Shift + S` 横向截取三个牌名，在工作台点击「识别剪贴板截图」，核对结果再比较。若识别失败，请检查 Windows 是否安装了对应语言的文字识别组件。

## Mac 安装

解压 ZIP，把 `ArenaDraftCompanion.app` 移到「应用程序」，从访达打开。Mac 包内置卡牌缩略图，无需下载 Windows 完整卡图库。

**此 Mac 版未使用 Apple Developer ID 签名，也未经过 Apple 公证。** macOS 的 Gatekeeper 或单位的设备管理策略可能阻止启动。遇到拦截请停止安装，遵守设备安全策略，联系管理员或等待已签名并公证的发行版。参见 [Apple 的应用安全说明](https://support.apple.com/zh-cn/102445)。

### 开启对局日志

1. 退出炉石，在助手中选择「工具 → 设置炉石日志…」，确认后重新启动炉石。日志可能包含玩家名称，请勿公开分享原始日志。
2. 若已有 `~/Library/Preferences/Blizzard/Hearthstone/log.config`，助手会保留原文件。请确认 `Power`、`Arena`、`Decks` 和 `LoadingScreen` 四个分区均有 `LogLevel=1` 和 `FilePrinting=true`，改动后重新启动炉石。
3. 若仍显示「等待炉石日志」，选择「工具 → 选择炉石日志文件夹…」，指定炉石目录或它下面的 `Logs` 文件夹，例如 `/Applications/Hearthstone/Logs`。请检查其中最新的 `Hearthstone_*` 子目录是否随游戏操作产生新日志。`log.config` 所在的偏好设置目录只存放配置。

### 开启选牌画面识别（可选）

Mac 每次启动时默认关闭屏幕识别。只读对局日志或手动输入牌名无需授予屏幕录制权限。

1. 在「工具 → 启用屏幕识别…」中发起授权。按系统提示前往「系统设置 → 隐私与安全性 → 屏幕与系统录音」查看权限，参见 [Apple 权限说明](https://support.apple.com/zh-cn/guide/mac-help/mchld6aa7d23/mac)。
2. 若系统要求重新启动助手，重开后再次选择「启用屏幕识别…」。勾选「自动浮层」，让炉石窗口处于前台并完整显示候选牌。画面识别使用本机的文字识别功能。
3. 候选牌未刷新时，选择「工具 → 重新识别候选牌」，切回炉石。也可用「关闭屏幕识别」停用，改为手动输入或使用「识别剪贴板截图」。

## 使用与排障

- **选牌和复盘** 两个平台均可在「选牌工作台」比较推荐、管理套牌，并查看竞技场记录。补选时右侧用黄色亮框标出建议移除的牌，随当前套牌调整。
- **对局提示** 右侧记牌器显示余牌，左侧提供起手和回合建议，包括直伤斩杀与地标使用。可在策略窗打开默认关闭的「AI 辅助」，用蓝色标记查看建议动作和目标。出牌、攻击和结束回合均由玩家操作。
- **Mac 浮窗不见了** 先检查「自动浮层」，将炉石切换到窗口模式并置于前台。可在「工具」中选择「显示右侧记牌器」「显示左侧策略窗」或「重置浮窗位置和大小」。余牌不动先检查日志，选牌评分缺失再检查屏幕识别权限。
- **获取更新** 点击主面板「检查更新」。Windows 点击「自动更新」后可在空闲时安装并重启。Mac 点击「下载 Mac 更新」只会验证发布清单签名、下载并核对 ZIP。访达显示下载文件后，请退出助手，解压并手动替换「应用程序」中的旧版。发布清单验签与 Apple 签名和公证相互独立。详见[更新说明](UPDATES.md)。
- **保留记录** 设置和历史默认保存在 Windows 的 `%LOCALAPPDATA%\ArenaDraftCompanion` 或 Mac 的 `~/Library/Application Support/ArenaDraftCompanion`。手动替换程序时请保留这些目录。
