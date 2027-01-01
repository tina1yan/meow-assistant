# 维护说明

[首页](../README.md) · [构建](../build/BUILD.md) · [规则笔记](RULES.md) · [验证](VALIDATION.md)

## 一条提示怎样到达屏幕

1. 原生入口 [Launcher.cpp](../src/Launcher.cpp) 启动随包提供的 Python 环境。[start.py](../src/start.py) 设置个人资料目录、单实例锁和 Qt。
2. [combat_source.py](../src/yylogs/combat_source.py) 查找已发布的本地记录，按目录、会话和时间确认数据归属。战斗统计、状态和镜位分开判断，不能从其中一项推断其他两项齐全。
3. [tracking_feed.py](../src/yylogs/tracking_feed.py) 与 [tracking_runtime.py](../src/yylogs/tracking_runtime.py) 整理四组状态、过期和显示方式。[status_catalog.py](../src/yylogs/status_catalog.py) 解释效果范围，[tracking_profile.py](../src/yylogs/tracking_profile.py) 定义预设。更改作用范围时同步核对两处。
4. [MirrorRound.cs](../src/lens/MirrorRound.cs) 分别保存两路的掌柜、货物、目标、准备、出发和失败重试状态。[Mirrors.cs](../src/lens/Mirrors.cs) 校验五面镜位置与朝向，[Planner.cs](../src/lens/Planner.cs) 求解候选路径，[PathProgress.cs](../src/lens/PathProgress.cs) 判断仍需保护的镜子。
5. [LensFeed.cs](../src/lens/LensFeed.cs) 把原始结果筛成竞速提示。主路线负责语音和占用判断，屏幕行序独立。检查改动时要同时验证 `Top`、`Bottom`、`Next`、`Pending` 与 `Done`，避免顺序正确却重复播报。
6. [meow_calls.py](../src/yylogs/meow_calls.py) 保存高危提醒的实测时间参数，[encounter_vitals.py](../src/yylogs/encounter_vitals.py) 处理首领资源。每个计时器都应有失效条件。新增预警先确认起手、中断和结束，再决定何时出声。
7. [move_in.py](../src/yylogs/move_in.py) 和 [inbox.py](../src/yylogs/inbox.py) 负责复制、导入兼容记录。[replay.py](../src/yylogs/replay.py) 执行回放。[postbattle.py](../src/yylogs/postbattle.py)和 [rank_data.py](../src/yylogs/rank_data.py) 分别处理战后分析和榜单。

## 修改规则时优先检查

| 改动 | 需要保持的行为 |
| --- | --- |
| 送货状态 | 双猫固定行序，误投不换星。已出发优先。单猫时其他掌柜收款不能抢走路线。 |
| 方向和镜号 | 改显示编号不改场地位置。动画中的目标朝向只更新剩余次数。 |
| 共用镜子 | 未过镜不得提前放开。已经通过的镜子不能重新出现在第一路。送错重试清掉上一趟进度。 |
| Buff 合并 | 区分队员、首领、本人和施放事件。同一人多个档位只能算一人。未知来源保留未知。 |
| 首领识别 | 分开处理首领、副本、阶段和计时。房间切换、数据中断、回放结束后不能残留旧提示。 |
| 榜单 | 竞速按用时，跨队伤害按 DPS，本机逐场对比不去掉低分场次。 |

## 新规则怎样留证据

写一条不含身份的合成顺序，例如「甲猫先出 → 乙猫一枚 → 乙猫投满 → 乙猫出发 → 乙猫送达」。逐步写明期望星标、可转的镜子、应静音的行，以及缺事件时应该隐藏什么。将程序选择、实战观察和估算参数分开写。请勿提交原始会话、真实战报或用户目录。

## 版本与来源

发布时核对 [Inno 安装脚本](../build/Meow.iss)、[入口资源版本](../src/Assistant.rc)、[源码包脚本](../build/source_bundle.py) 和首页的版本号。保留适用的版权声明与对应源码。部分兼容分析文件注明源自 `Liquidzk/LQ-yysls-logs`，原始标记保留在源文件中。历史声明不是本版安装清单。独立版继续读取 YYLOGS 已发布的本机 JSON，并在其不可用时改读 ClientLocalLog。抓包解析因需要游戏进程内的会话状态而停用。实时采集切换、客户端名单和原生日志见 [数据来源](DATA_SOURCES.md)。引擎目录和迁移见 [采集引擎与目录](ENGINE_LAYOUT.md)。
