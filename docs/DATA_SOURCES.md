# 数据与资源来源

`app/data/` 是应用数据目录。`assets/` 保存打包图标。完整本地包保留发布件所需的原始资源，Git 工作树中的 `.gitignore` 保护待核对再分发条件的内容。

| 文件 | 作用 | 来源 |
| --- | --- | --- |
| `catalog.sqlite3` | 中英文卡牌资料和竞技场评级快照。完整源码启动和打包首选 | HearthstoneJSON、HearthArena、HSReplay |
| `snapshot.json.gz` | SQLite 不存在时的回退及源数据往返验证 | 与卡库相同 |
| `opening-stats.json` | 英雄评分及传奇开局选项统计 | HSReplay |
| `ranked-meta.json` | 标准及狂野排位的公开套牌参考样本 | HSMonk |
| `battle-card-labels.json.gz` | 战斗与衍生卡牌的名称和规则文本 | HearthstoneJSON |
| `card-strips.sqlite3` | 卡牌横幅、头像和简中卡面 | HearthstoneJSON 图像服务 |
| `release/data/card-art.sqlite3` | 当前和历年卡牌的离线列表图片与简中卡面 | HearthstoneJSON 图像服务 |
| `stats-template.csv` | 导入统计使用的表头示例 | 项目文件 |
| `assets/arena-app.ico` | 当前 EXE 图标 | 随原构建保留，公开发布前核对来源 |

从 Git 工作树运行时，把有权使用的同名文件放入上述路径。启动至少需要 `catalog.sqlite3` 或 `snapshot.json.gz`。开局统计、图像或衍生卡资料缺失时，相关显示会减少。可以通过托盘导入有权使用的 Excel 或 CSV 统计。 [统计导入模板](../app/data/stats-template.csv)

`app/arena_data.py` 可把本地来源文件转换为压缩快照，`app/arena_store.py` 可把压缩快照转换为 SQLite。图像构建脚本是 `app/build_card_strips.py`。如要重新获取来源数据，先核对对应服务条款。

HearthstoneJSON 的站点许可与底层炉石游戏内容的版权分开。随包卡牌和图片的权利归其权利人。HearthSim 条款对 HSReplay 内容的复制、再发布和分发设有限制，第三方 API 文档也将全局统计列在 API 的范围之外。HearthArena 的本地评级快照同样应在发布前核对再分发条件。 [HearthstoneJSON](https://hearthstonejson.com/) · [图像来源](https://hearthstonejson.com/docs/images.html) · [HearthArena](https://www.heartharena.com/) · [HearthSim 条款](https://hearthsim.net/legal/terms-of-service.html#8-intellectual-property) · [HSReplay 第三方 API](https://github.com/HearthSim/hsreplaynet-api-docs)

标准和狂野排位参考数据从 HSMonk 可复制的公开套牌样本生成，来源地址及观察日期随文件保存。使用托盘刷新数据时，助手会尝试更新本地缓存。 [标准套牌](https://hsmonk.com/decks) · [狂野套牌](https://hsmonk.com/decks/wild)

离线机制规则与卡牌属性由 arena_counter_catalog.py 从 HearthstoneJSON 简中卡表生成。规则库提供部分进度映射，应用仅依据本机对局日志显示实际计数。
