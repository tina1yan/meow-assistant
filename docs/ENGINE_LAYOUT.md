# 采集引擎与目录

[首页](../README.md) · [数据来源](DATA_SOURCES.md)

喵喵分成三层：`src/capture` 启动本机采集引擎，`src/analysis` 做战斗规则和机制提示，`src/ui` 使用现有界面。入口仍是 `start.py`。

公开仓库不包含引擎的配置、预设、证据文件、运行库或偏移。这些文件只从本机旧目录复制。

## 新位置

| 内容 | 位置 |
| --- | --- |
| 采集引擎 | `<安装目录>\engine\packet`，以及引擎需要的 `scripts`、`yylogs`、`runtime\python.exe` |
| 采集输出 | `%LOCALAPPDATA%\MeowAssistant\captures\logs_research\manual_captures` |
| 个人资料 | 仍在 `%LOCALAPPDATA%\MeowAssistant` |

当前代码不把会话写到 `%LOCALAPPDATA%\yysls` 或 `%APPDATA%\yysls`。迁移脚本会检查这两处，若里面有旧采集文件，只复制到 `captures\imported-yysls`，不删除原件。

## 旧目录里还要留什么

从 `components\燕云竞速工具` 复制：

- `runtime\packet\` 全部，包括本机改过的 `config\client-build.json`（可含 `cn-win64rh-20261231`）
- `runtime\python.exe` 及同目录运行库
- `scripts\`
- `yylogs\`
- `COPYING`、`NOTICE`、`yylogs-install.json`

可以在测试通过后另行删除，本步骤不删：

- `燕云竞速工具_py.exe`
- `战鉴版本适配器.exe`
- `code.pak`
- 安装目录里的 `upgrade-*` 残留目录
- 整个 `components\燕云竞速工具`，但必须先确认 `engine\packet\config` 已保留本机名单

## 本机命令

```powershell
powershell -ExecutionPolicy Bypass -File .\build\Migrate-And-Smoke.ps1
```

脚本会先备份，再迁移，再检查引擎配置和采集目录是否到位。它不启动游戏，不启动采集，也不删除旧目录。实机测试时查看 `%LOCALAPPDATA%\MeowAssistant\meow.log`，其中会记录选用的采集端、匹配到的客户端版本、采集会话开始，以及第一条战斗和机制事件。
