# 开发与打包

## 分平台构建

此处的 PowerShell 示例用于 Windows 64 位版。Windows 32 位请使用 32 位 Python 配合 `requirements-win32.txt`。在 Mac 上使用与目标处理器一致的 Python，安装 `requirements-macos.txt` 后，运行 `python scripts/build_macos.py`。两种 Mac 版本需要分别构建。平台要求与验证范围见[分平台说明](PLATFORMS.md)。

## 测试

使用 Windows 和装有 Tkinter 的 64 位 Python 3.12。完整套件使用 `app/data/` 中的卡库、离线快照和相关资源。源码检查模式可在未导入资源时运行。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.\scripts\test.ps1 -SourceOnly
.\scripts\test.ps1
```

有交互桌面时可以设置 `ARENA_OCR_FIXTURE` 指向 `app/tests/ocr-fixture.png` 的绝对路径。实时界面与 OCR 用例取决于 Tk 窗口、Windows 简体中文识别和电脑会话类型。

传说团队截图回归可通过 `ARENA_LEGENDARY_GROUP_FIXTURE` 指向对应的本地截图。此项会核对三张牌、职业和卡牌轴线在原始截图、1080p 和 720p 中的结果。验证记录列有实际覆盖范围。[3.20.1 验证记录](../logs/3.20.1-verification.md)

已有对应的本地截图时，可用 `ARENA_VISION_OFFER_FIXTURE` 复查普通选牌的三张候选牌和浮层位置，用 `ARENA_FIVE_PICK_FIXTURE` 复查死亡骑士套牌的 5/30 计数及五张已选牌。自动等待、重试、切换和补录也有合成用例。[3.20.2 验证记录](../logs/3.20.2-verification.md)

完整窗口的 5/30 回归可把 `ARENA_VISION_LIVE_FULL_FIXTURE` 指向对应的本地原始窗口图。覆盖项包括候选牌、职业、底部计数和右栏的五张确切牌名。裁剪画面和完整窗口分别复查，以覆盖坐标偏差。[3.20.3 验证记录](../logs/3.20.3-verification.md)

地下竞技场重选 1/5 截图可用 `ARENA_LIVE_REDRAFT_FIXTURE` 指向对应的本地原图。用例会对比原图和缩放版本中的三张候选、轮次和职业识别，并验证传入过期职业时仍采用画面证据。 [3.22.1 验证记录](../logs/3.22.1-verification.md)

## 构建 Windows EXE

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\scripts\build.ps1
```

`build.ps1` 根据本地工作树定位文件，将新构建写到 `dist/ArenaDraftCompanion-3.24.0.exe`。本地发行件及 SHA-256 校验值保存在 `release/`。使用其他环境时可用 `-Python` 传入 Python 可执行文件路径。生成的二进制哈希会受到 Python、底层库和打包环境影响。

有关更新清单、签名与发布验证，请参阅[自动更新说明](UPDATES.md)。

## 离线策略冒烟测试

```powershell
$python = '.\.venv\Scripts\python.exe'
$scratch = Join-Path ([IO.Path]::GetTempPath()) ("arena-replay-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $scratch | Out-Null
$env:ARENA_ASSISTANT_HOME = $scratch
& $python .\scripts\check_strategy.py prepare "$scratch\cases.json"
& $python .\app\arena_live.py --check-strategy "$scratch\cases.json" --write-result "$scratch\results.json"
& $python .\scripts\check_strategy.py verify "$scratch\results.json"
```

也可以让已打包的 EXE 运行相同的 `--check-strategy` 参数以核对随包数据和策略入口。合成场景及以往验证结果见随附记录。[发布验证记录](../logs/README.md)

## 本地日志和状态

- 助手默认在 `%LOCALAPPDATA%\ArenaDraftCompanion` 保存对局历史、起手统计、设置和 `runtime.log`。可为独立测试设置 `ARENA_ASSISTANT_HOME`，用完后退出该终端或清除这个环境变量。
- `runtime.log` 中的 `draft_scan` 记录区分重试、丢弃、识别确认和浮层绘制，可按批次编号核对等待发生在哪一步。 [3.20.4 验证记录](../logs/3.20.4-verification.md#识别诊断)
- 炉石客户端的 `Power.log`、`Arena.log` 等由游戏写入。助手读取本机日志以恢复套牌、解析已公开的动作和统计本人的换牌。
- 提交问题时可附脱敏的最小复现，隐去玩家名、账号、本机路径和整份历史或对局日志。
