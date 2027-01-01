# 在 Windows 上构建 1.2.3 独立版

[首页](../README.md) · [目录与维护](../docs/DEVELOPMENT.md) · [验证记录](../docs/VALIDATION.md)

源码 ZIP 解压后进入 `MeowAssistant`。从仓库取得源码时直接进入根目录。请在可写的新目录里构建，避免把过去的构建、个人配置和本机战报混入本次输出。

## 工具与依赖

- Windows x64、完整的 64 位 CPython 3.12（本次使用 3.12.10），安装中要有标准库和原生扩展目录。
- Visual Studio 2022 Build Tools 的 C++ 桌面工作负载与 Windows SDK。`src/Build-Assistant.cmd` 使用默认 Build Tools 安装路径。安装位置不同请先改其中的 `vcvars64.bat` 路径。
- Windows 自带的 .NET Framework 4 x64 C# 编译器和 Windows Forms。安装器使用 Inno Setup 6.7.4 编译。
- PySide6 Essentials 6.12.1 与 shiboken6 6.12.1 的 Windows x64 文件，包含两份发行元数据。`-QtCache` 指向解包后的依赖根目录，下面应有 `PySide6`、`shiboken6` 和相应的 `.dist-info` 目录。

## 从空目录构建

在源码根目录的 PowerShell 中执行。将前两行的示例工具路径换成本机实际位置。第一组命令只负责准备 Qt 依赖，需要可用的软件包源。

```powershell
$python = 'C:\Python312\python.exe'
$compiler = 'C:\Inno Setup 6\ISCC.exe'
& $python -m pip install --only-binary=:all: --target .\build\vendor PySide6_Essentials==6.12.1 shiboken6==6.12.1
```

已有兼容的独立版 `deps` 目录或上述缓存时，可以离线构建。若直接使用独立版默认安装位置，可以省去 `-QtCache` 和相应参数。

```powershell
& $python -I -B -X utf8 .\tests\check_source.py
.\tests\Test-Mirrors.ps1
.\build\Assemble.ps1 -Python $python -Compiler $compiler -QtCache .\build\vendor
```

构建脚本依次编译桌面入口与镜子浮窗，整理运行环境，编译安装器，按 `build/source-files.txt` 导出源码包。它不会安装生成的软件。

## 产物

| 路径 | 说明 |
| --- | --- |
| `build/payload/` | 安装前的程序文件。含桌面入口、运行环境、浮窗、中文图解、采集监督和分析源码。引擎二进制不在源码包内。 |
| `install/MeowAssistant-1.2.3-Setup-x64.exe` | 当前用户安装器。安装目录为 `%LOCALAPPDATA%\Programs\MeowAssistantReader`。 |
| `install/MeowAssistant-1.2.3-Source.zip` | 相同版本的源码与文档。顶层目录名为 `MeowAssistant`。不含编译后的程序。 |

只想查看或重做源码 ZIP 时，直接运行 `python -I -B -X utf8 build/source_bundle.py`。源码 ZIP 固定内部时间，文件顺序来自清单。不同工具版本、编译时间和本地运行库都可能让安装器的字节不同，重新构建后需要用本次产物生成新的校验文件。

## 检查改动

- 更新显示目录后，运行 `python -I -B -X utf8 build/effects_doc.py` 重新生成速查表，再运行测试。
- 新增或删除项目文件时，手工核对 `build/source-files.txt`。运行时需要的资源还要同步修改 `build/package.py`。不要把整个工作目录递归装入源码 ZIP。
- `--self-test` 与 `--self-test-windows` 供本机验收，建议在独立测试账户或隔离的应用数据目录运行。第一项进行离屏自检，第二项用 Windows 窗口后端。启动程序会使用自己的资料目录和单实例锁。
- `build/Meow.iss` 使用 `/DSANDBOX=1` 编译时生成安装验证包，省略安装注册、快捷方式、迁移和安装后自动启动。只用于试装，不随发布附件交付。

源码和构建中保留了部分上游材料。公开发布前需核实各组件与素材的来源、授权和对应源码交付条件。详见[第三方说明](../src/THIRD-PARTY.txt)。
