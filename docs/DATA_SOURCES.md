# 数据来源与版本提示

[首页](../README.md) · [常见问题](FAQ.md)

## 「版本尚未适配」从哪里来

这句话来自 YYLOGS 的 Packet 采集组件，不在喵喵界面源码里。Packet 用 `yysls.exe` 的 SHA-256 对照两份名单：

- `runtime/packet/config/win64rh-builds.json`
- `runtime/packet/config/client-build.json`

名单里的每一项对应一份解码配置。新客户端要先分析游戏程序，才能补上构造、Lua 根节点和会话加密检查。流量是加密的。

2026-12-31 的 Win64rh `yysls.exe`（SHA-256 `ba178607948ef703d3c1da92357e4e887c51784a19d33b962a579f7f4ca4acbd`，63880696 字节）不在这两份名单里，所以 Packet 提示尚未适配。同机 Win64r（DX11）若仍是 12 月 25 日的程序，并且哈希还在 `client-build.json` 里，就可以先改用 DX11。

喵喵只做三件事：找到这两份名单、计算本机 `yysls.exe` 的哈希、用中文说明原因。它不分析游戏程序，不读取进程，不推导解码配置，也不解密流量。

## 三条可用的数据

| 来源 | 作用 |
| --- | --- |
| YYLOGS 已写出的本机 JSON | 外部采集仍在输出时，继续按原路径读取 |
| ClientLocalLog | Packet 不可用时，读取 `PVE` 与 `SKILL_WIN_DIAG` 下的 CLv2 `.bin` |
| 已有战报 | 「导入战报」继续打开 `.yylogs`、ZIP 和兼容 JSON |

原生日志目前用来确认文件能解开、是否仍在更新。没有样本前，不把日志里的数字显示成 DPS、Buff 或镜位。

日志目录可用环境变量 `MEOW_CLIENT_LOG` 指定。默认还会看资料目录 `logs_research\client_logs`，以及 `D:\yysls\yysls_fast\LocalData\ClientLocalLog`。游戏目录可用 `MEOW_GAME_ROOT` 指定。

## 不重装也能换上新的 Packet 名单

把上游更新后的 Packet 目录，或只把新的 `win64rh-builds.json` 与 `client-build.json`，放到：

```text
%LOCALAPPDATA%\MeowAssistant\components\packet-drop
```

喵喵读取这里的名单，用来更新上面的中文提示。它不运行放入的程序，也不改原来的 YYLOGS 安装目录。官方签名安装包仍走原来的「YYLOGS 采集更新」。

## 还需要的样本

请各提供一份当前 Win64rh 客户端刚写出的文件，文件名保持原样，并注明复制时间：

1. `LocalData\ClientLocalLog\<角色目录>\PVE\` 里最新的一个 `.bin`
2. 同一角色目录下 `SKILL_WIN_DIAG\` 里最新的一个 `.bin`

若改用 Win64r 后再打一场，同样各留一份。不要附带账号、完整角色目录或原始抓包。
