# 喵喵同学 · BOX3 界面和字幕候选

![真实 LVGL 软件渲染，320×240 每屏](overview.png)

第一排为待机、聆听和思考，第二排为搜索、播报和离线。连接指示使用真实 Wi-Fi 和语音服务状态，音波是装饰动画。橘猫画稿、图标和山景来自本目录的 box_art.cjs，编译时读取生成的 box_art.h，不依赖外部图标包。手机通知、健康告警、网络凭据和识别模型都不由这个界面修改。

## 字幕与播放

字幕在对应音频的首个成功写入后才进入显示队列的可见区域。字幕晚到时使用已经播放的帧号，下一次获得显示锁即可绘制。按采集代次和修订号隔离，使用有界存储，不从声音回调中取显示锁、分配文本或等待滚动。句读优先换行，最多五行，正常结束保留 1.6 秒，下一问和取消会清除上轮内容。搜索的提示语不会让动画提前退出。语音桥发送第一帧正文音频后的退出标志，设备要等那一帧实际提交才切换正文。字幕按语音片段同步，不是逐字强制对齐。

容量不足时优先保留最新内容，字幕错误不终止音频。字幕存储分配失败显示“字幕不可用”，字幕任务启动失败另有降级提示。正文内容有单独静态显示缓冲。LVGL 绘制过程中仍会分配小块内存。单条 caption:ready 日志不足以证明硬件已显示。

## 重放

先依照上级 README 在隔离目录还原 997a8aba 所用的 sdk，完成 voice.patch、bsp.patch 和 diagnostics.patch。以下命令在当前 screen 目录运行。用实际路径设置环境变量 BOX_BASE_SDK、BOX_SCREEN_OUT 和 BOX_PREVIEW_CC，分别指向已准备好的 SDK 工程、新建目标目录、原生 Windows MinGW Clang 编译器。Python 需支持 Path.is_relative_to。主机 C 测试使用 D 盘 ESP 工具链的 esp-clang 与 lld-link。预览使用该 SDK 的 LVGL 9.5 源码和同一中文字库。

```powershell
python -B -X utf8 prepare_screen.py $env:BOX_BASE_SDK $env:BOX_SCREEN_OUT
Set-Location -LiteralPath $env:BOX_SCREEN_OUT
python -B -X utf8 host_test.py new
python -B -X utf8 wire_test.py
python -B -X utf8 preview_host/preview.py --steps 20
```

重放工具会验证源码散列，换行符以 LF 归一。overview.png 和原生分屏图写入 preview_host/out。该目录下的 screen.rgb565 为无声模拟画面，20 帧每秒、320×240、RGB565LE，可用 FFmpeg 编码。模拟器替代 FreeRTOS、显示锁和硬件事件，界面与文字排版使用真实 LVGL。静态图片是模拟结果。

在已激活 ESP-IDF 5.2.7 的短英文路径下，使用既有 sdkconfig 和分区，保留 VOICE_WAKE_DIAGNOSTICS 及 VOICE_V2_FAILURE_DIAGNOSTICS，组件来自已经准备好的本地 components，只编译 app。不要用 SDK 默认模型覆盖盒子原有的喵喵同学唤醒模型。

## 已验证与限制

- 原版可复现英文末尾延后、答完末句消失和长文尾部积压。新版通过 69 项界面检查与 12 项合成音频收发、播放联动检查。实际 C 模块运行，传输和硬件边界模拟。
- 候选应用 3,500,768 字节，SHA-256 为 `1c654ca7af516f1887c3160a43762c07d25303869cdd76d14d94d95af4ca7cf7`。应用分区剩余 693,536 字节。工具链、构建目录、日期会影响镜像摘要。
- 这是基于重建音频驱动的候选，不能以编译或主机验证代替刷写、实际首字、真实显示刷新、打断及真人唤醒率验收。原板回退镜像仍单独保存在本机。
