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

## 职业统计与卡池更新

打开助手后，先用本地数据展示评级，再在后台更新职业和卡牌统计。运行期间每隔 6 小时自动刷新，也可以手动刷新。若某项统计暂时无法获取，助手会保留上次可用的评级。请留意样本日期和赛制，尤其是在版本更替后。

职业评级依据对应赛制的职业胜率。普通竞技场缺少同赛制统计时，标有「地下」的数据仅供参考。平均胜场和 12 胜率带有估算标记时，表示按胜率和胜负规则推算，不能当作实际战绩。

本机战绩只统计近 90 天内同职业、已在 12 胜或 3 负时结算的地下竞技场轮次，不计入结果未知的轮次。个人样本量较小时，请同时参考公共统计。

地下竞技场的估算假设单局胜率固定，每轮到 12 胜或 3 负为止，忽略平局、补选和对手强度变化。估算的 12 胜率表示一轮最终取得 12 胜的概率。数据源中的 7 胜及以上比例不能直接替代 12 胜率。

助手在刷新时检查卡牌资料和竞技场卡池的变化。游戏补丁发布后，数据源可能需要时间更新。新数据无法核对时，请以游戏中实际出现的候选牌为准。

本版内置[国服 37.2.2 补丁说明](https://hs.blizzard.cn/news/24323167/index.html)中的竞技场移除和职业限制。后续版本会参考 HearthstoneJSON 卡牌目录、HearthArena 评分与 HSReplay 各职业的竞技场样本推断候选范围。推断结果可能受样本量和来源更新速度影响。

## 开发数据

从 Git 工作树运行时，把有权使用的同名文件放入上述路径。启动至少需要 `catalog.sqlite3` 或 `snapshot.json.gz`。开局统计、图像或衍生卡资料缺失时，相关显示会减少。可以通过托盘导入有权使用的 Excel 或 CSV 统计。 [统计导入模板](../app/data/stats-template.csv)

`app/arena_data.py` 可把本地来源文件转换为压缩快照，`app/arena_store.py` 可把压缩快照转换为 SQLite。图像构建脚本是 `app/build_card_strips.py`。如要重新获取来源数据，先核对对应服务条款。

HearthstoneJSON 的站点许可与底层炉石游戏内容的版权分开。随包卡牌和图片的权利归其权利人。HearthSim 条款对 HSReplay 内容的复制、再发布和分发设有限制，第三方 API 文档也将全局统计列在 API 的范围之外。HearthArena 的本地评级快照同样应在发布前核对再分发条件。 [HearthstoneJSON](https://hearthstonejson.com/) · [图像来源](https://hearthstonejson.com/docs/images.html) · [HearthArena](https://www.heartharena.com/) · [HearthSim 条款](https://hearthsim.net/legal/terms-of-service.html#8-intellectual-property) · [HSReplay 第三方 API](https://github.com/HearthSim/hsreplaynet-api-docs)

标准和狂野排位参考数据从 HSMonk 可复制的公开套牌样本生成，来源地址及观察日期随文件保存。使用托盘刷新数据时，助手会尝试更新本地缓存。 [标准套牌](https://hsmonk.com/decks) · [狂野套牌](https://hsmonk.com/decks/wild)

离线机制规则与卡牌属性由 arena_counter_catalog.py 从 HearthstoneJSON 简中卡表生成。规则库提供部分进度映射，应用仅依据本机对局日志显示实际计数。
