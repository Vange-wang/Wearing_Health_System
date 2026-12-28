# 运行版与回退记录

## 2026-12-28

- 旧主线标签 [before-running-20261228](https://github.com/Vange-wang/Wearing_Health_System/tree/before-running-20261228) 指向 65d3b2310cdefc9c4e954b59c6d53946b514724a。它用于取回更新前的仓库源码。设备固件和本机语音桥各自的实际回退副本仍保存在部署机器上。
- [语音桥](../voice-bridge/)以 12 月 28 日已部署源码为准，含语音回执、语音操作、双检测件、个人记忆、搜索与合成恢复。12 月 26 日的分支 a3b6bdc 及之前提交保留在主线历史中。
- [声迹](../voice-bridge/observer/)保留本机启动、触控设备管理和可见的处理事件。仓库版将 USB 序列号放在本机环境变量中。未配置时仍可查看语音桥事件。
- [BOX3 运行版](../recovery/box3/2026-12-28-running/)对应已记录的应用 3c9d8020，含近远讲收音、唤醒、联网、屏幕和蓝牙修改。
- 本次源码隔离回归 1,972 项通过，排除 8 项依赖外部服务的测试。包含保留的历史回归。网页通过构建和模拟串口身份检查。真实晓晓测试中，含标题和五个步骤的 7 段合成音频按序输出。本次发布没有重新刷机、进行真人远讲验收或验证外部消息投递。

## 2026-11-27 及更早

更新于 2026-11-27。main 的电脑服务在 `64bc1b994f0a7ee1dd1e2139800acf0e25c4eb23` 基线上增加健康微信状态修复与本机开关；[验证及投递限制](../Code文档/测试报告/2026-11-27-健康微信推送诊断与修复.md)。BOX3 工程仍来自该基线的 recovery/box3/2026-11-10-running/firmware，发布至 Code文档/固件/box3_voice_agent。

| 阶段 | 源码入口 | 状态 |
|---|---|---|
| 10月21日语音恢复及唤醒阈值 | [d4ba024](https://github.com/Vange-wang/Wearing_Health_System/tree/d4ba0242bd58d46d8517dec5f6a393656ba0fc0d) | 阶段留存，验收见该版本记录 |
| 10月23日BLE重连 | [f18f6b7](https://github.com/Vange-wang/Wearing_Health_System/tree/f18f6b76c7a5b6a643c6cc40485999e1f78241ef) | 阶段留存 |
| 11月8日运行回退 | [box3-running-rollback-20261108](https://github.com/Vange-wang/Wearing_Health_System/tree/box3-running-rollback-20261108) | 历史运行版 |
| 11月8日搜索时效性 | [搜索版本](https://github.com/Vange-wang/Wearing_Health_System/tree/codex/box3-search-time-20261108) | 历史源码 |
| 11月10日搜索动画 | [box3-before-search-label-20261110](https://github.com/Vange-wang/Wearing_Health_System/tree/box3-before-search-label-20261110) | 加文字之前 |
| 11月10日动画与提示文字 | [box3-before-mic-boot-20261110](https://github.com/Vange-wang/Wearing_Health_System/tree/box3-before-mic-boot-20261110) | 本次main源码基线 |
| 11月17日同步前main | [github-main-before-runtime-sync-20261117](https://github.com/Vange-wang/Wearing_Health_System/tree/github-main-before-runtime-sync-20261117) | 同步前默认分支 |
| 11月27日健康微信状态修复 | [wechat-state-fix-20261127](https://github.com/Vange-wang/Wearing_Health_System/tree/wechat-state-fix-20261127) | 本机已启用；腾讯实际投递仍拒绝，见验证报告 |

## 单独保留的候选

- 12月1日发现地址修复：[源码与重建入口](../recovery/candidates/2026-12-01-discovery-hint/README.md)；[原版失败、对照及修复版联网实测](../recovery/candidates/2026-12-01-discovery-hint/field-report.md)。独立回退标签 `before-round-recovery-20261201`；现用受控镜像为 `2218d123`，电脑服务源码沿用 `4782a541`。仅本次联网恢复通过，唤醒、复杂收声及连续对话仍待验收，不替代 main。

- 12月1日联网与管理器现场候选：回退标签 `before-acoustic-probe-20261201`；[运行范围、实测与未完成项](../Code文档/测试报告/2026-12-01-联网与语音入口阶段记录.md)。仍位于可靠性候选分支，不替代main。

- [12月1日可靠性诊断与恢复](https://github.com/Vange-wang/Wearing_Health_System/tree/codex/reliability-20261201)：电脑发现恢复已受控加载，设备为临时数值诊断；[回退范围与未验收项](../Code文档/测试报告/2026-12-01-发现恢复与诊断回退点.md)。独立回退标签 `before-manager-retry-20261201`，不替代既有正常固件回退标签。
- [11月11日唤醒与上传恢复](https://github.com/Vange-wang/Wearing_Health_System/tree/codex/box3-wake-upload-candidate-20261111)，d63129d，未安装，仅有限真机试验准入，仍有空答语义、打断日志、实际播放与首字验证要求。
- [10月24日提示音期间收音](https://github.com/Vange-wang/Wearing_Health_System/tree/codex/box3-ack-onset-20261024)，历史候选。
- [10月24日英文字幕](https://github.com/Vange-wang/Wearing_Health_System/tree/codex/box3-english-captions-20261024)，历史候选。
- 15秒上传预算、断句和双麦模拟的其余本机实验位于 .work，未作为运行版发布。

所有既有分支和标签均保留。本次仅发布已经保留的运行源及导航；现场启动、复杂收音和长期稳定性仍待验收。设备镜像未在本次重新读取，镜像记录来自最近安装回执。
