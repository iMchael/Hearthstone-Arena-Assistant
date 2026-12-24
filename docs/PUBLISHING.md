# GitHub 发布说明

从 3.23.0 起，发布到 main 前请按[自动更新说明](UPDATES.md)生成并核验签名清单。将两个 Windows EXE、两个 Mac ZIP、卡图库、`release/SHA256SUMS.txt` 和 `release/update.json` 一同发布，不要提交签名私钥。主分支的下载链接见[项目首页](../README.md)。

## 维护更新公告

1. 在 `app/arena_announcements.py` 的 `BULLETINS` 开头添加版本、发布日期和本次改动。按新到旧保留最近 5 版。每个要点用一两句话说明玩家能看到的变化。详细说明保留在 `CHANGELOG.md`。
2. 用 `readme_section()` 生成两份首页的公告，只替换 `<!-- announcements:start -->` 与 `<!-- announcements:end -->` 之间的内容。保留各自的正文、下载表、预览图及原图链接。
3. 重新打包并签名，核对更新清单中的 `announcements`、两份首页和客户端公告的版本、日期和内容一致。把本版摘要写入 `notes`，兼顾旧版客户端。

## 仓库与发行文件

本地目录可以作为新仓库工作树。上传前先决定项目源码的开源许可证，再检查 Git 暂存清单。

```powershell
git init
git add --dry-run .
```

当前 `.gitignore` 会排除本地 EXE、源快照、第三方卡图与统计、运行日志、数据库和生成目录。通过 Git 添加源码可以保留这些规则。已有仓库通过 `.gitattributes` 明确标注了六个 Git LFS 路径，对应四份发行文件和两个离线卡图数据库。发布前请核对路径、文件大小及摘要。整份本地 ZIP 包含完整资源和现成 EXE，适合作为本地备份。 [GitHub 许可证说明](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository)

在确认第三方再分发条件后，可以考虑用 GitHub Releases 分发可执行文件。3.27.0 EXE 内嵌基础卡库、统计和竞技场卡图。完整卡图包随本地 ZIP 的 release/data/ 目录提供。依赖和资源请分别按来源核对。 [GitHub 大文件与 Release 说明](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github) · [数据来源](DATA_SOURCES.md) · [第三方依赖](THIRD_PARTY_NOTICES.md)
