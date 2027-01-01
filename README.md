<p align="center">
  <img src="https://raw.githubusercontent.com/tina1yan/meow-assistant/f89c6efbc3506e2b3897e613734909ecf7dbc788/docs/images/meow-assistant.png" width="840" alt="喵喵小助手 · 双猫转镜、实时浮窗、战斗复盘">
</p>

<p align="center">
  <strong>《燕云十六声》竞速与复盘</strong> · Windows&nbsp;x64
</p>

<p align="center">
  <a href="#第一次使用"><strong>下载与使用</strong></a> &nbsp;·&nbsp;
  <a href="#双猫转镜">双猫转镜</a> &nbsp;·&nbsp;
  <a href="#实战浮窗">实战浮窗</a> &nbsp;·&nbsp;
  <a href="#战后复盘">战后复盘</a>
</p>

## 第一次使用

**[下载当前版 ZIP](https://github.com/tina1yan/meow-assistant/archive/refs/heads/main.zip)**　完整解压后，打开 `喵喵小助手.exe`。

本次实时采集更新在主分支（main）。如果你用的是旧版 v1.2.3 安装包，里面还没有这次更新。

1. **准备进本**　打开「战斗助手」，点「开始采集」。看到「YYLOGS 已连接，等待开战」再进本。
2. **摆好浮窗**　在「浮窗布局」选好窗口，拖到顺手的位置，点「应用布局」。
3. **只看复盘**　跳过前两步，直接到「数据来源 → 战报与榜单 → 导入战报」。

<details>
<summary><strong>已经打开喵喵，为什么看不到数据？</strong></summary>

「采集目录已就绪」表示喵喵找到了数据目录。收到本次会话后才会显示「已连接」。如果进本前看不到浮窗，先检查「浮窗布局 → 启动时显示浮窗」。Buff 和冷却默认在有内容时出现。

游戏更新后遇到「未适配」，到「通用设置 → YYLOGS 采集更新」检查版本。采集组件默认每 4 小时检查一次，战斗和回放期间会推迟。详见[更新与恢复说明](./使用说明.md#yylogs-采集更新)。

</details>

## 双猫转镜

**先看金星，再看镜号和剩余次数。** 两只猫按出场顺序排好，优先路线改变时只移动星星。

| 绿猫先出场 | 金猫先投满 |
| :---: | :---: |
| ![金星在绿猫行，3 号镜转 2 次](./指南/双猫先出优先.png) | ![金星移到金猫行，金猫路线已通](./指南/双猫优先切换.png) |

投错一两枚不会换星。另一只先投满或准备出发时，星星才会移过去。已经出发的猫优先。

<details>
<summary><strong>两条路都用到同一面镜子，次数怎么算？</strong></summary>

![绿猫和金猫共用 5 号镜，金猫一行的 5 号镜变淡](./指南/双猫共用镜子.png)

图里先按绿猫这一行，把 **5 号镜转 3 次、2 号镜转 1 次**。金猫的 1 号镜可以先转，淡色的 5 号镜先别动。等绿猫通过，再看金猫那行的新数字。两行的次数不能相加。

![蓝猫路线从 2 号镜转 2 次，到剩 1 次、最后一转变淡，再到已通](./指南/转镜连续提示.png)

最后一次转动开始时，提示会变淡，先别多按。「已通」表示当前路线已对齐，送达结果看游戏结算。

</details>

## 实战浮窗

在「浮窗布局」里，每个窗口都可以单独开关。想少看点提示，打妙算时只留转镜指引也可以。

| 浮窗 | 看什么 |
| --- | --- |
| 血量与真气 | 上排血量，下排真气。金色盾条单独显示，带「约」的是估算值。 |
| 团队共享 | 伞增和鼓覆盖了几个人。绿点代表你也吃到了这个效果。 |
| 首领减益 | 只看首领身上的效果。切流派后，这一栏和团队共享都会保留。 |
| 我的 Buff、我的 CD | 分开显示自己的状态和技能冷却，默认只显示生效中的项目。 |
| 机制提示 | 妙算和虚妄身可以分别设置。位置、字号和透明度都能调整。 |

<details>
<summary><strong>看图设置团队增益</strong></summary>

在「团队共享」选「竞速重点」，把常看的效果移到前面，点「保存监控」。想让每个图标一直留在原来的位置，再打开「固定栏位」。

![团队共享设置示例，顶部以模拟数据预览增益、覆盖人数和剩余时间](./指南/团队增益设置.png)

</details>

## 战后复盘

在「战斗记录」选一场，打开「战斗分析」。

- **两位奶妈的伞增接上了吗？** 在「总览」往下找到「伞增接力」，切换受益队员，对照两次施放的来源、持续时间和空档。
- **谁打出了最高爆发？** 打开「战后小助手」，点队员名字看每 10 秒的伤害变化，点「看全队」回到团队曲线。
- **这次快了多少？** 到「竞速榜单」做本机对比，或查看跨队伤害和用时分布。榜单按用时从短到长排列，数据时间以导入的快照为准。

## 常用资料

[使用说明](./使用说明.md) · [实战浮窗图解](./指南/实战浮窗.md) · [战报保存与备份](./使用说明.md#保存退出和重装) · [历史版本](https://github.com/tina1yan/meow-assistant/releases)

<details>
<summary>旧版文档与项目来源</summary>

**v1.2.3 独立版**　[发布说明与安装包](https://github.com/tina1yan/meow-assistant/releases/tag/v1.2.3) · [原版首页](https://github.com/tina1yan/meow-assistant/blob/v1.2.3/README.md) · [规则笔记](https://github.com/tina1yan/meow-assistant/blob/v1.2.3/docs/RULES.md) · [常见问题](https://github.com/tina1yan/meow-assistant/blob/v1.2.3/docs/FAQ.md) · [验证记录](https://github.com/tina1yan/meow-assistant/blob/v1.2.3/docs/VALIDATION.md) · [构建说明](https://github.com/tina1yan/meow-assistant/blob/v1.2.3/build/BUILD.md) · [维护说明](https://github.com/tina1yan/meow-assistant/blob/v1.2.3/docs/DEVELOPMENT.md)

**来源与许可**　[第三方说明](./THIRD-PARTY.txt) · [历史声明](./NOTICE.txt) · [GPL](./COPYING) · [LGPL](./LGPL-3.0.txt) · [Lucide 图标](./yylogs/resources/icons/LICENSE.lucide)

</details>

---

喵喵小助手由玩家制作，与游戏官方无隶属关系。实战时只提供提示，走位、投币和转镜由你决定。分享战报前，请遮住自己和队友的个人信息。
