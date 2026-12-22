# 自动更新

## 玩家怎么更新

Windows 发行版从 3.23.0 起支持自动更新。**3.22.1 及更早版本需要先手动安装一次新版**。请解压到可写的独立文件夹，保留程序原名，双击 `Start.cmd` 启动。源码模式只支持手动检查版本。

**3.23.0 用户**如果点击「检查更新」持续提示无法连接 GitHub，请手动安装一次 3.23.1 或更新版本。3.23.1 已修复 Windows 打包程序缺少 HTTPS 校验文件的问题。

如果从 GitHub 单独下载，请在 [release 目录](https://github.com/iMchael/Hearthstone-Arena-Assistant/tree/main/release) 打开最新的 EXE，点击下载原始文件。退出旧助手，把新 EXE 放在原程序旁边并直接运行。若要沿用 `Start.cmd`，请一并更新该启动脚本。可复用原有的 `data/card-art.sqlite3`。如果 EXE 只有几百字节，说明拿到的是 Git LFS 指针，请重新下载原始文件。

1. 助手启动约 12 秒后检查 GitHub `main` 分支的[签名清单](../release/update.json)，之后约每 6 小时检查一次。也可以在主面板底栏、「工具」菜单或右键托盘菜单中选择「检查更新」。
2. 发现新版时，弹窗会列出版本、更新说明和下载大小。选择「稍后」，本次运行期间就不会再自动提醒同一版本和修订号。随时可以手动检查。
3. 点击「自动更新」后，助手下载新版 EXE。只有离线卡图库缺失或内容不匹配时，才会一并下载卡图库。下载时可以取消。对局、选牌或处理数据期间，助手会推迟自动弹窗和安装。若安装前复核时又进入对局，请结束后重试。
4. 校验通过后助手会重启，保留设置和对局记录。程序会沿用原文件名，让 `Start.cmd` 和快捷方式继续有效。**实际版本以主面板或「检查更新」显示为准**。更新不会同步整份源码和文档。

## 更新未完成时

- 网络异常时可以稍后手动重试。清单签名、文件大小或 SHA-256 校验不通过时，助手会停止安装，原程序保持不变。
- 文件替换失败或新版在确认启动前退出时，安装程序会尝试恢复旧版并重新启动。请检查目录是否可写、磁盘空间是否充足，以及文件是否被占用。
- 如果新版进程仍在运行，60 秒内未收到启动确认，安装程序会保留备份，避免强制结束助手。先核对当前版本。若仍需手动恢复，完全退出助手，保留提示中的 `.arena-update-…` 目录。将其中的 `worker.exe` 复制回程序目录并改回原 EXE 文件名。如有 `prior-art`，将它恢复到 EXE 旁的 `data/card-art.sqlite3`。确认可以正常启动后再清理备份。

## 开发者如何发布

### 签名密钥

发布者的 Ed25519 私钥由 Windows DPAPI 按当前用户保护，保存在发行目录之外。仅首次建立新发布渠道时运行 `python scripts/sign_update.py --init-key`，将输出的公钥写入 `app/arena_update.py` 的 `PUBLIC_KEY` 后再构建。现有渠道请沿用原发布账户和密钥。密钥丢失时先恢复原密钥，新密钥签出的清单无法通过已安装版本的校验。私钥及其加密文件均不得放入仓库或发行包。[Ed25519 签名与验证](https://cryptography.io/en/latest/hazmat/primitives/asymmetric/ed25519/)

### 每次发布，包括同版本修订

1. 在 `app/arena_update.py` 更新 `VERSION` 和 `REVISION`。新版本使用三段数字，修订号从 1 开始。**同一版本再次发布必须递增 `REVISION` 并重新构建 EXE**。客户端先比较版本，再比较修订号，只有更高的组合才会触发提醒。
2. 按[开发说明](DEVELOPMENT.md)安装依赖、测试和构建。将测试通过的 `ArenaDraftCompanion-<版本>.exe` 放入 `release/`，核对 `Start.cmd`、`release/data/card-art.sqlite3` 及 `release/SHA256SUMS.txt`。签名前必须准备好实际文件，不能使用 Git LFS 指针代替。
3. 在整理好的发行目录根部，用已安装依赖的 Python 执行下列命令。将说明换成本次变更，长度为 1 至 1000 个字符。

   ```powershell
   python -B .\scripts\sign_update.py . --notes "新增 GitHub 版本提醒和一键更新。"
   ```

4. 核对生成的 `release/update.json` 中的版本、修订号、两份文件的大小和 SHA-256。程序、卡图库或更新说明变化后需重新签名。若生成 ZIP，请确认其中包含同一份清单和对应的文件。
5. 将清单、程序、卡图库及配套文件一起推送到 [GitHub 主分支](https://github.com/iMchael/Hearthstone-Arena-Assistant/tree/main)。确认 Git LFS 对象可下载，远端清单与本地一致，再用旧版测试副本检查提醒、安装和重启。仅发布 GitHub Release 不会触发本渠道的提醒。

用实际打包的 EXE 执行 `--check-startup --write-result startup.json` 会离线检查 HTTPS 证书验证是否可用。发布前后还需执行 `--check-updates --write-result channel.json`，在线读取并验证 GitHub 签名清单，检查版本及程序摘要。此命令只检查，不会触发安装。请把诊断输出保存在发行目录外。

安装程序会在替换前再次验签并核对文件。单文件版启动独立安装进程和重启助手时设置 `PYINSTALLER_RESET_ENVIRONMENT=1`，避免复用旧进程即将清理的临时文件。详见 [PyInstaller 应用重启说明](https://pyinstaller.org/en/stable/common-issues-and-pitfalls.html)。
