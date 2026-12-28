# BOX3 应用源码与重建

[源文件清单](manifest.json)记录了 75 个输入文件的 SHA-256 和最近一次安装的应用摘要。已安装的应用为 3c9d8020，大小 3,954,480 字节。时间戳、构建目录和工具版本均可能影响重编译的镜像摘要。

## Windows 离线构建

使用 PowerShell 7、Git、Python 3.11 和 PyYAML。准备以下依赖后，在仓库根目录执行命令。选择全新的输出目录，并留出临时盘符 R。

- D:\esp-box 为 Espressif esp-box 仓库的 4025b22 版本，提供 components/bsp。
- D:\esp-idf-tools 内已安装 ESP-IDF v5.2.7、idf5.2_py3.11_env、CMake、Ninja 和对应的 ESP32-S3 交叉工具链。路径集中在 [build.ps1](build.ps1) 中。
- 本机 %LOCALAPPDATA%\Espressif\ComponentManager\Cache\service_d92d8f1e 需要有 [锁文件](firmware/dependencies.lock) 指定的组件。缺少缓存时应先按锁文件备齐依赖。

~~~powershell
$release = 'recovery/box3/2026-12-28-running'
$env:PYTHONUTF8 = '1'
python -B "$release/prepare.py" D:\box3-rebuild
if ($LASTEXITCODE) { throw 'Prepare failed' }
pwsh.exe -NoProfile -File "$release/build.ps1" -Sdk D:\box3-rebuild\sdk -Configure
~~~

准备脚本在独立目录复用 12 月 26 日的组件整理工具，复制仓库内的 [SPIFFS 资源](../../../Code文档/固件/box3_voice_agent/spiffs)，核对源码、应用 [11 个组件文件的差异](components.patch) 并检查前后摘要。不需要再叠加历史 BSP 补丁。若构建中断，保留输出目录，只重跑最后一行。

构建目标为 app，输出在 D:\box3-rebuild\sdk\build\voice_agent.bin。脚本不连接串口、不刷机。原设备使用已有唤醒模型、配网及模型分区。11 月归档的 main 目录不参与本次构建。预览图使用模拟数据，安装记录与源码重建都不能替代现场听感验收。

## 本次验证

从 Git 暂存内容重建后，75 个输入文件通过摘要校验。6,133 个组件文件在统一换行后与安装版工程一致。ESP-IDF v5.2.7 构建 app 通过，重建镜像为 3,954,368 字节，SHA-256 为 7a65f596b7523bd944bf63c86d7d41401afebc1d55f6365ef14288d99100f261。它比上次安装镜像小 112 字节，未验证二进制等价，也未刷入。设备回退使用原安装备份。
