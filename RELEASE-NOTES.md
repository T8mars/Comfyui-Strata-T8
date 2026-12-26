## Strata-T8 ComfyUI 1.3.6

推荐搭配 [Strata-T8 0.2.31-t8.6](https://github.com/T8mars/Strata-T8/releases/latest)，也可连接 0.2.31-t8.5。保留原有 14 个节点 ID、协议 1、连接档案和工作流。无需重新下载模型。

- **视频分段**：修正小数秒边界。相邻片段不再因浮点误差重复采到交界帧，恰好落在分界上的对白也不会出现两次。
- **字幕与转录**：保留需要复核的标记。时间偏移把所有字幕移出范围时返回无对白；SRT / VTT 两条字幕之间缺少空行时给出明确错误，不再把下一条时间码当正文。
- **无音轨视频**：按实际片长截断结束时间，拒绝空区间及越过片尾的起点，避免把无效选择误报成无音轨。

安装：解压 ZIP 到 `ComfyUI/custom_nodes/Comfyui-Strata-T8`，只保留一份节点，重启 ComfyUI。已有用户也可在节点目录更新 Git 后重启。ZIP 不含模型、Python 或引擎。详见[安装与模型路径](https://github.com/T8mars/Comfyui-Strata-T8/blob/v1.3.6/README.md#模型与路径)。本次仅发布 GitHub Release，不提交 Registry。

## Strata-T8 ComfyUI 1.3.5

推荐搭配 [Strata-T8 0.2.26-t8.2](https://github.com/T8mars/Strata-T8/releases/tag/v0.2.26-t8.2)。保留原有 14 个节点、协议 1、连接档案和工作流。

- **视频**：修复原帧裁切边界和拼接时标；共享视频缓冲区可由后续节点继续读取。自适应采样按实际结果报告。仅改刷新计数不会丢掉已完成的分段。
- **语音**：修复长音频请求、多声道选择、短音频裁切和源音轨时标问题。
- **结构化输出与连接**：兼容 Windows 带 BOM 的 JSON。开启修复时，空白或只有推理的 JSON 回复可按设定重试；明确拒答不重试。加载期间切换服务或模型不再误报成功。

ZIP 不含模型、Python 或引擎。参见[安装、模型来源和路径](https://github.com/T8mars/Comfyui-Strata-T8/blob/v1.3.5/README.md#模型与路径)。本次发布 GitHub Release，不提交 Registry。感谢 Strata、ComfyUI 与各依赖维护者。

## Strata-T8 ComfyUI 1.3.4

建议搭配 [Strata-T8 0.2.26-t8.1](https://github.com/T8mars/Strata-T8/releases/tag/v0.2.26-t8.1)。已有 14 个节点 ID、协议 1 与本机连接档案保持兼容。

- 裁切视频后按输入时间轴匹配人工字幕和外接音轨，并保留原片画面时间戳。转录时间修正跨边界时保留有效对白，报告裁剪或丢弃条数。
- 清除断点前先核对服务能力；断线、取消、配置变化时不会误删已有进度或卸载替换服务中的模型。
- 改善长视频分段、源帧计数、缓存配额和摘要恢复；反相音轨降混为静音时不启动转录或申请显卡交接。

Windows 本地节点回归 586 项通过，覆盖 CPU 真视频、HTTP 替身和断点边界；本轮未重跑 GPU 模型推理。ZIP 不含模型、Python 或引擎。[安装、模型路径与来源](https://github.com/T8mars/Comfyui-Strata-T8/blob/v1.3.4/README.md#模型与路径)。本次只发布 GitHub Release，不提交 Registry。

## Strata-T8 ComfyUI 1.3.3

配套 [Strata-T8 0.2.6-t8.2](https://github.com/T8mars/Strata-T8/releases/tag/v0.2.6-t8.2)，保留 14 个节点 ID、协议 1、既有工作流和外置连接档案。

- 自动语音与画面分析共用档案锁，阶段间核对配置和设备；准备服务使用既有显存交接回调，保留旧运行包能力协商。
- 修复生成、采样和 Control 最终阶段的取消处理，释放资源后仍报告取消。
- 视频进度启动清理保留未知 JSON、目录和链接；其他旧文件的 I/O 错误不阻断无关初始化，当前记录校验及配额保持严格。
- 同步主端语音契约，巨大时标和时长换算溢出显示输入错误，保留正常中文字幕及原有采样舍入。

CPU/HTTP 回归覆盖取消、配置变化、手工字幕、旧版兼容和进度恢复。本轮未重新运行大模型 GPU 推理。节点 ZIP 不含 Python、引擎或模型，更新后重启 ComfyUI；连接档案保留在节点目录外。[安装与模型路径](https://github.com/T8mars/Comfyui-Strata-T8/blob/v1.3.3/README.md#模型与路径)。Registry 本次不发布。

## Strata-T8 ComfyUI 1.3.2

配套 [Strata-T8 0.2.6-t8.1](https://github.com/T8mars/Strata-T8/releases/tag/v0.2.6-t8.1)，保留 14 个节点 ID、协议 1 和已有工作流。

修复视频进度的有效期、替换存储配额、排队时缓存快照过旧，以及“清除进度”被旧任务最终提交覆盖的问题。排队期间连接配置变化，会在托管服务启动或语音准备之前提示重跑，避免使用旧身份继续分析。可选语音、进度保存与连续窗口功能仍默认关闭。

438 项 CPU/HTTP 回归通过，包含取消、清除、模型/配置变化和语音准备的执行顺序。本轮未重新进行大模型 GPU 推理测试。节点 ZIP 不含 Python、引擎或模型；安装后重启 ComfyUI，连接档案保留在节点目录外。[模型与路径](https://github.com/T8mars/Comfyui-Strata-T8/blob/v1.3.2/README.md#模型与路径)。Registry 本次不发布。

## Strata-T8 ComfyUI 1.3.1

配套 Strata-T8 **0.1.45-t8.1**（上游 v0.1.45），更新兼容性说明与固定版本 CI。保留全部 14 个节点 ID、协议 1、既有工作流和外置连接档案；本版不改变节点的推理和视频算法。

424 项 CPU/HTTP 回归通过。Windows / RTX 4060 Ti 16GB 与 SC117 IQ3_S 完成真实文本、结构化 JSON、图片、语音转录及 12 秒视频时标对白融合；清空 ComfyUI 内存缓存后，5 个阶段从磁盘进度恢复。上述测试不代表长视频理解准确率或其他显卡实测结论。

节点包不含 Python、引擎或模型。请使用 [Strata-T8 整合包](https://github.com/T8mars/Strata-T8/releases/tag/v0.1.45-t8.1)，模型安装与路径见 [README](https://github.com/T8mars/Comfyui-Strata-T8#模型与路径)。Registry 本次不发布。

## Strata-T8 ComfyUI 1.3.0

Full Video Analyze 新增默认关闭的**自适应采样、跨段末帧参考和进度保存**。开启 `save_progress` 后，同一原片与参数可复用已经校验的分析及汇总响应，保留 24 小时；原片仍需存在，重跑仍会在 CPU 重建帧证据。`progress_key` 留空自动选择任务，`clear_progress` 可清除。

自适应采样保留全程覆盖并将部分预算分配到像素变化附近。跨段参考不重复计入帧覆盖；官方 VIDEO 的裁切、拼接、源 PTS 与 IMAGE 显式时间戳继续保留。新增模块已纳入 Release ZIP。

配套 Strata-T8 **0.1.42-t8.9**，保存进度需运行包提供上下文校验能力。保留 14 个节点 ID、V3/V1、协议 1 和已有语音对白分析；未开启新选项时沿用原工作流行为。CPU/HTTP 与官方 VIDEO/PyTorch 回归覆盖来源校验、末段覆盖和缓存复用；不提供连续播放、对象追踪或真实长片质量保证。

节点 ZIP 不含 Python、引擎或权重。升级后重启 ComfyUI，连接档案保留在节点目录外。[安装与模型路径](https://github.com/T8mars/Comfyui-Strata-T8/blob/v1.3.0/README.md) · [进度设置与验证范围](https://github.com/T8mars/Strata-T8/blob/v0.1.42-t8.9/docs/VIDEO-PROGRESS.zh-CN.md)

## Strata-T8 ComfyUI 1.2.0

新增 **Speech Transcribe**：VIDEO/AUDIO 转文字、时标 JSON 和 SRT。Video Analyze / Full Video Analyze 可按原时间戳结合对白与画面；`enable_asr` 默认关闭，也可直接输入已有时标字幕，不加载语音模型。转录一次后跨片段复用并按 cue ID 去重。

修复低帧率源空窗口中断、首尾对白丢失、正负字幕时间校正，以及裁切/拼接的时钟映射。无画面而有对白的窗口使用纯文本阶段，拒绝虚构镜头。保留原 **13 个节点 ID** 与输出顺序，共 **14 个节点**，协议 1、V3/V1 适配继续兼容。

语音功能需要 [Strata-T8 **0.1.42-t8.8**](https://github.com/T8mars/Strata-T8/releases/tag/v0.1.42-t8.8) 或更新版本，模型路径在 runtime 独立配置；推荐最小 2B Q4_K_M 与 Q8 音频 projector。节点不含 Python、引擎或任何权重，不在 ComfyUI Python 内加载 ASR 原生库。关闭 ASR 后既有功能仍可使用兼容旧运行包。

**419 项 CPU/HTTP 回归通过**，另经官方 VIDEO/PyAV/torch CPU 验证 12 秒素材、裁切、空窗口与拼接。真实 Q4 转录及 native 视觉链路另做本机验收；对白时间是段级近似，不提供逐词对齐、说话人分离或音乐/环境声识别。[安装、模型来源、路径和示例](https://github.com/T8mars/Comfyui-Strata-T8/blob/v1.2.0/README.md)

GitHub/ComfyUI-Manager 更新后重启 ComfyUI，本机连接档案保持在节点目录外。此版发布 GitHub Release；Registry 保持手动发布。

## Strata-T8 ComfyUI 1.1.3

README 增加 **By T8star**、两个项目仓库和社媒/资源入口，说明运行包 **0.1.42-t8.7** 的后台版本检查与一键更新。节点继续通过 Git/ComfyUI-Manager 更新并重启；保留 13 个节点、协议 1 和 1.1.2 的视频功能，不引入新的推理行为或依赖。节点 ZIP 不含 Python、引擎或模型，安装路径、模型来源与致谢见 [README](https://github.com/T8mars/Comfyui-Strata-T8/blob/v1.1.3/README.md)。本次发布 GitHub Release，Registry 保持手动发布。

## Strata-T8 ComfyUI 1.1.2

新增 **Strata 全程视频分析 / Full Video Analyze**，直接接官方 VIDEO 或原始 IMAGE 批次。填写分析秒数与每秒观察帧数即可规划全程分段，例如 10 秒、24 FPS 规划约 240 帧；逐段采样与分析，再有界汇总，总帧数可超过 64。输出报告、JSON、证据、实际覆盖与用量，全部分段共享一次服务租约。

修复浮点时间边界漏帧、汇总证据范围及片段时间错位；中间观察默认 temperature:0。均匀背景可提供 CPU 主色与前景区域坐标，辅助核对颜色和位移；复杂画面不提供此统计，不作为对象跟踪。保留原有 12 个节点 ID、V3/V1 和协议 1，共 13 个节点。配套运行包 **0.1.42-t8.6**，模型与视觉权重可沿用。

**359 项 CPU/HTTP 回归通过**；真实官方 VIDEO / torch CPU 验证 240、288、360 帧覆盖，生成服务为模拟。SC117 IQ3_S / RTX 4060 Ti 16GB / 128GB RAM / 32K 上下文完成 2 秒、24 FPS、48 帧合成视频的 frames 与 native 实际推理，两者正确汇总红→蓝与白圆向右。复杂动作和真实长片质量尚未验收，两种模式都使用采样帧，不含音轨识别。

节点 ZIP 不含 Python、引擎或权重。安装、模型路径、来源与示例见 [README](https://github.com/T8mars/Comfyui-Strata-T8/blob/v1.1.2/README.md)。本次发布 GitHub Release；Registry 保留手动发布流程。

## Strata-T8 ComfyUI 1.1.1

修复视频分段汇总的证据范围与时间、空反推提示词、混合尺寸和透明帧；修正 MKV 时间偏移、尾部截取及列表拼接。服务备用重启后重新校验协议、并发、忙碌、视觉和原生能力，拒绝时不沿用旧清理权限。

官方 VIDEO 的文件、BytesIO、拼接与 Components 输入一致处理。PQ/HLG HDR 文件及非 sRGB Components 需先转换 SDR/sRGB；不提供自动 HDR tone mapping。支持 1–64 个真实采样帧与原生末帧配对，保留原始证据 ID；字幕或转写可作为文字输入。

**347 项 CPU/HTTP 回归通过**，实际官方 VIDEO / torch CPU 验证透明度、时间与 SDR 基线一致；本版未重跑模型 GPU 或真实长片质量验收。12 个节点 ID、V3/V1 和协议 1 保持兼容，配套 Strata-T8 **0.1.42-t8.3**；现有模型及视觉权重可继续使用。

节点 ZIP 不含 Python、引擎或权重，安装及模型路径见 README。本次发布 GitHub Release；Registry 保留官方工作流，手动选择后才发布。

## Strata-T8 ComfyUI 1.1.0

新增 Video Sample 和 Video Analyze，支持官方 VIDEO、IMAGE 批次及显式时间戳。提供概述、时间轴、分镜观察、问答和提示词反推，输出报告、JSON、证据图片和采样覆盖；支持分段与有界汇总，在同一模型加载会话完成。原生双帧模式须由 Strata 服务明确协商能力，使用 Strata-T8 **0.1.42-t8.2** 或更新版本。

真实 ComfyUI 0.38 队列完成视频分段、汇总和下游报告/图片保存；官方 ModelPatcher 同卡交接与 Strata 双进程清理通过。另通过 260 项回归、官方 VIDEO 变换/拼接 CPU 探针，以及 SC117 IQ3_S / RTX 4060 Ti 16GB 的短视频真值、旧文字/图片与取消验收。分发器拒绝任意层级或大小写的私人 roadmap.md。抽帧可能遗漏短暂动作，音频可附字幕或转写文本。

保留原有 10 个节点 ID、V3/V1 和协议 1，独立包不含 Python、主模型或视觉权重；运行包、模型路径和来源见 README。Publisher `t8star`，节点 `strata-t8`；Registry 审核状态以官方平台为准。

## Strata-T8 ComfyUI 1.0.7

修复 Release ZIP 和 Registry 安装后托管服务因缺少开发用 `meta.json` 而无法启动的问题。最低运行包版本集中在随包提供的 `version.json`，打包前核对节点版本、协议与最低运行包版本，防止错误兼容信息进入发行包。

新增 20 个场景，239 项节点与真实 HTTP 回归通过，无跳过；覆盖安装产物、取消期间的迟到连接、GPU 交接边界、64 项顺序批次、递归 Schema、面板及示例工作流。10 个节点 ID、ComfyUI V3/V1、协议 1 和最低运行包版本 `0.1.39-t8.14` 保持。模型、MTP 和视觉权重无需重新下载。证据见 docs/AUDIT-20-ROUND8-NODES.md。

Publisher `t8star`，节点 `strata-t8`。按官方流程发布新版本，Registry 审核状态以平台为准。

## Strata-T8 ComfyUI 1.0.6

完成第七组 20 个新焦点。修复结构化错误误重试、选项覆盖消息、JSON及无效批次在资源事务后才失败，以及显存小数阈值截断。通过 HTTP 状态和精确错误码识别可修复错误；全部请求在释放显存前校验。新增 23 方法，211 例回归通过。

保留 10 个节点 ID、ComfyUI V3/V1 和协议 1。支持文字、图像理解、结构化分镜、批处理和服务控制；托管模式要求 Strata-T8 0.1.39-t8.14 或更新版本。节点包不含 Python或权重，模型路径、安装与来源见 README。

Publisher t8star，节点 strata-t8，使用官方 Comfy Registry 发布流程。审核状态以平台为准，审核期间可使用 GitHub Release。逐轮证据见 docs/AUDIT-20-ROUND7-NODES.md。
