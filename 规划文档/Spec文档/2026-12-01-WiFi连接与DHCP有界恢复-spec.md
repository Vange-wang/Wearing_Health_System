# BOX3 WiFi连接/DHCP等待与重扫竞态最小Spec（主线程同意隔离候选，未上机）

## 目标和证据

只解决已执行真实基线C函数证明的两项应用调度缺陷：DHCP仍进行时每5秒重新扫描；GOT_IP在重连退避期间到达后仍扫描。不以本Spec宣称当前27.43秒关联或10.50秒DHCP时间已归因/已优化。

源基线为tag `box3-before-mic-boot-20261110` 的 `recovery/box3/2026-11-10-running/firmware/main/voice_agent.c`。已与HEAD canonical导出逐字节核对：SHA256 `aa36a9a99e2b14fd370e7f5a97c58155799c2f041af4705e961a00b49e931e4d`。诊断候选由audio线程维护，未来只由主线程组合，不直接改其目录。

## 不变项

不改手工AP选择、优先级/RSSI排序、WPA2阈值、PMF、channel、BSSID、ALL_CHANNEL扫描方式、凭据或NVS。不改音频/唤醒/ASR/TTS/会话热路径。不增加模型启动等待、不改变首字链路。不引入额外网络任务或定时器。

## 最小状态和所有权

既有wifi任务仍是唯一scan/config/connect/disconnect操作所有者。事件回调只发布小状态快照和唤醒事件；不得调用扫描或等待。状态快照带单调epoch，相关字段在同一短临界区更新/读取，不跨临界区调用WiFi、mDNS、日志或任何阻塞API。

状态：RETRY（可重扫）、SCANNING（阻塞扫描进行中）、CONNECTING（驱动正在关联）、DHCP（已关联等IP）、READY（已有IP）、DISCONNECTING（超时恢复已请求断开）。

独审补充的发布边界：事件入口立即在短锁内更新guard并标记publishing，受控断开标记的清除/消费在同一短锁。发布s_wifi_up和origin代次期间，owner不进行驱动或发现动作；状态与publishing必须同一次锁内一致读取，不能只检查循环顶部。发布完成后事件唤醒等待者，GOT_IP的发布屏障在mdns_init之前解除，避免mDNS初始化挡住认证发现。外部调用前仍校验票据，但不承诺撤销驱动已接收操作。

- 首次立即RETRY，保留现有重连退避1/2/4/8/16/30秒。
- 开始扫描前占用SCANNING与epoch票据；阻塞扫描返回后、set_config前、connect前都复查。若期间GOT_IP、CONNECTED或DISCONNECTED改变epoch，丢弃本次迟到选网结果，释放AP列表后回到状态分派，不覆盖新网络。
- connect成功返回后进入CONNECTING；必须在调用前预留该状态，避免异步CONNECTED先到而被同步返回覆盖。只有票据仍有效时才提交失败/成功结果。
- STA_CONNECTED进入DHCP并记录该阶段起点；在READY收到重复/迟到CONNECTED不得降级。DHCP重复CONNECTED不得重置超时。
- GOT_IP进入READY并立即唤醒任务，取消旧连接/DHCP/退避票据。与既有s_wifi_up/origin网络代次更新保持一致。
- STA_DISCONNECTED清理关联状态，取消旧票据并进入RETRY。不存在“仍在DHCP所以不再恢复”的路径。
- IP_EVENT_STA_LOST_IP：若已关联，进入DHCP并使当前origin/session网络证据失效；等待新的GOT_IP。重复LOST_IP不能无限延长DHCP期限。若已断开则保持RETRY。需要单独注册该事件，不能把netif up当IP就绪。

## 有界等待（候选参数）

- CONNECTING从本轮connect调用起最多30秒。DHCP从本轮STA_CONNECTED起最多30秒，二者分别计算，不能共用不断被轮询重置的时间戳。
- 所有等待使用已有事件组可打断等待；每次返回先重读状态/epoch。退避结束也必须重读。READY直接进入发现，绝不补做一轮scan。
- 超过某阶段上限后，以epoch票据预留DISCONNECTING，仅在票据未被GOT_IP/断开覆盖时由wifi任务请求一次esp_wifi_disconnect。暂态API失败记录错误类别，不使用ESP_ERROR_CHECK导致自动复位。
- 等待DISCONNECTED最多5秒。若回调未到，通过WiFi关联查询做确认：已断开可进入RETRY；仍关联则保持恢复状态，以5秒有界节拍复核，不直接scan/config/connect。READY只由真实GOT_IP事件发布，关联查询与netif up均不能代替IP就绪。若查询API本身失败，不伪造已断开或已就绪。此前“有效IP查询直接进入READY”的扩大范围已于2026-12-01按Hermes复审建议缩窄，本轮不实现额外IP轮询。
- 主动超时恢复的断开必须带本地请求标识，不能无意增加既有“连续异常断开导致重启”的计数；真实异常断开原计数策略保持。该区分与并发真实断开需要实测审查。
- 30/30/5秒是候选恢复边界，不是性能目标，也不是成功路径新增等待。现场本次关联/DHCP均在对应候选边界内。30/30/5边界已获主线程同意用于隔离候选；不通过延长语音等待掩盖问题。

## 竞态验收

epoch不能原子化外部WiFi API：最后校验到调用之间，仍可能收到事件。保证范围是取消已观察到的旧操作、且异步事件后不被同步返回覆盖；不能声称撤回已被驱动接收的set_config。连接一旦提交即等待事件/有界恢复，正常DHCP阶段没有新scan/config。要注入最后检查后的CONNECTED/GOT_IP与ESP_ERR_WIFI_STATE，验证不额外connect、失败不复位；若驱动已受理配置对已连网络影响无法离线证实，列真机门槛。不得为追求原子化引入大架构改造。

用C状态helper与基线函数调用点组合执行，不以源码字符串测试替代：

1. CONNECTING、DHCP未超时不发新scan/connect；正常事件及时结束等待。
2. GOT_IP在退避前、期间、结束瞬间、阻塞scan中、config前到达，旧票据失效，后续不得提交过时配置。
3. DISCONNECTED在DHCP/scan/等待中到达可再次重试；迟到CONNECTED不能把READY降级。
4. LOST_IP等待新IP可恢复；重复丢IP/关联事件不刷新旧期限。
5. 两阶段超时分别只申请一次受控断开，5秒无回调不假报断开；IP与超时并发时新epoch优先。
6. 时间戳按uint32毫秒无符号差值处理，覆盖回绕；长时间重复失败节拍封顶而不热循环。
7. 保持原AP选择与安全字段逐项相同；双BLE、待机、WiFi恢复、首字需真机验收。

离线结果只证明调度与资源边界，不能证明闭源驱动回调时序与实际耗时。候选源码445f74ec、镜像299210c9已通过编译、独立审核及Hermes审核，主线程允许进入受控上机。仍须真机冷启至少三次、一次掉线恢复及首字对照；软件重启不得冒称断电冷启动，未完成项须明确保留。

## 后续独立优化

先扫描再ALL_CHANNEL连接的重复扫描已证实存在。但定向channel/BSSID/FAST_SCAN需额外解决安全兼容AP筛选、同SSID AP消失与换信道回退；不得混进本轮。

## 受控断开归属补充（独审点11）

NOT_CONNECT只证明物理关联已经不存在，不能提前消费仍可能排队的DISCONNECTED。受控标记由真实回调消费，或新的CONNECTED/GOT_IP生命周期结算；仅带本地受控标记且reason为WIFI_REASON_ASSOC_LEAVE的回调免计数，auth失败等真实错误保留原计数。跨新关联、违反驱动事件先后顺序的旧回调不能可靠归属，列真机限制。已补实际VERIFY/handler的迟到回调、NOT_CONNECT直接返回、真实错误与新关联边界，源码445f74ec镜像299210c9为后续固定候选，37aa/7fb8已被替代。
