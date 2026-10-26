# VisionPro Support （VR support）

对于息壤的访问，我们用网页端作为主线，同时支持 Vision Pro / XR 访问。

技术上来说， VisionOS 的 Safari 默认支持 WebXR 的完全沉浸。AR 透视支持可能有问题，但我们不考虑 AR 透视。

沉浸后，交互能自然很多：
  - 主人有了身体：你的头部位置和所在区域进入世界模型。她们会感知到"Yingte 站在池边，正看着你"，自然地转头、走近。
  - 用目光点名：说话时看着谁，就是对谁说。现在语音识别把"小空"听成"小魏"的点名问题，也就顺带解决了。
  - 手势和指代：捏合等于"用这个"或"指着这个"。你说"把这盏点亮"，"这盏"就是你指着的灯笼。挥手、招手也可以变成感知。
  - 空间音频：声音从角色所在的位置传来，离远了就听不清，"同区域才听得到"会变得很自然。
  - 1:1 尺度：角色和你一样高，可以有眼神接触。
- 和现有架构契合：这些都只是新的感知流。新增一个"主人在场"（presence）环境模块就行，上一轮做的热插拔可以直接接上。
- 性能：Vision Pro 双眼分辨率很高，刷新率 90Hz，要用刚做的省电档，反射之类也要降级。我这边没有设备，只能用 WebXR 模拟器做基本检查，真机效果要你来测。

不过一个问题是纯文本的 Agent 应该如何处理多模态输入。对于自然的 Vision Pro 交互，这是一个需要解决的问题。这应该通过模块这个抽象来解决。


--------------
和 Agent 讨论的结果

（2026-10-26）

## 1. 结论

- 网页端（WebGPU + WebXR）作为主线；Vision Pro 和一般 VR 设备都通过网页接入，不做专门的 APP。
- 只有 Vision Pro 上的 AR 透视网页做不到。需要时再加一个轻量的 RealityKit 原生客户端，和网页共用同一套世界协议，心智体一行不用改。按目前的决定，不考虑 AR 透视。

## 2. Vision Pro 网页接入

- visionOS 的 Safari 从 visionOS 2 起默认支持 WebXR 的 immersive-vr（完全沉浸），输入方式是目光加捏合，也能追踪手部。
- immersive-ar（透视）：资料互相矛盾，开发者向的来源大多说网页端目前不可用，需要真机验证。
- WebXR 要求 HTTPS；`tailscale serve` 已经满足。three.js 和 three-vrm 都能直接进入 XR。

## 3. 网页端的上限

- WebGPU：Safari 26 起默认开启（含 visionOS 26）。three.js 的 WebGPURenderer 可以自动回退到 WebGL2。可以叠加的技术：
  - GPU compute 驱动的粒子和实例化；
  - 后处理：环境光遮蔽、屏幕空间反射、抗锯齿、Bloom、景深；
  - 体积雾、物理天空、光照探针或烘焙光照；
  - 用 Gaussian Splatting 做写实远景。
- 大致天花板：精致独立游戏、风格化的准 3A。
- 做不到的：
  - 硬件光追；
  - Nanite、Lumen 级别的虚拟几何和全动态全局光照；
  - 超大开放世界的资源流（受下载和内存限制）。
- 工程上的坑：JS 主线程、着色器编译卡顿、Safari 的差异、手机发热。
- 对我们的风格（二次元角色、日式庭院、风格化场景）来说，上限足够高。瓶颈会是美术资产和美术方向，不是渲染器。

## 4. 网页不够时的备选

| 选项 | 适合 | 代价 |
|---|---|---|
| visionOS 原生（RealityKit） | AR 混合现实：角色在真实房间里、遮挡、空间锚点 | 只服务 Apple 设备；VRM 要转成 USDZ，卡通着色要重做近似 |
| Unity | 跨平台（Quest、visionOS、桌面），VRM 生态最成熟 | visionOS / PolySpatial 需要 Unity Pro 及以上的付费档 |
| Unreal | 写实画面上限最高 | visionOS 支持弱，VRM 生态弱，成本最高，不推荐 |

架构已经为此留好了路：世界服务器是唯一的真相，客户端只是讲同一套协议的薄客户端。

## 5. 像我的世界那样可扩展（设计方向）

- **语义层和视觉层分开**：
  - 语义场景图（区域、位置、物体、用途、状态）是唯一的真相，由服务器掌管、持久保存。心智体在这一层推理。LLM 擅长"在池边建一张长椅"，不擅长体素坐标。
  - 画面只是投影：可以是体素方块，也可以是 glTF 预制件拼装，或两者混合（待定）。
- **区块化**：区域按需加载和流式传输，编辑记进数据库，多个观看者同步。
- **建造动作**：心智体用高层动作（放置预制件、开辟新区域），由服务器检查约束；主人在 XR 里可以直接用手搭。
- **世界本身也是模块**：每个区域就是一个可热插拔的世界模块（沿用 M6 的签名类型和热插拔），"世界可扩展"和"心智体可重构"在架构上是同一件事。
- 体素渲染在网页上很成熟（贪婪网格合并、实例化、在 worker 里生成网格），不是瓶颈。

## 6. 多模态输入如何进入纯文本 Agent（对上面问题的建议）

用模块这个抽象来解决：每种输入由一个环境模块"翻译"成感知，心智体只看到感知，看不到原始信号。

- **"主人在场"（presence）模块**：把 XR 的原始信号（头部位姿、目光射线、手部关节、捏合）在客户端和服务器侧整理成语义事件，例如：
  - "Yingte 站在池边，正看着你"；
  - "Yingte 一边看着天野一边说话"（用于目光点名）；
  - "Yingte 指着石灯笼说：『把这盏点亮』"（指代消解在模块里完成，心智体收到的是已经解析好的目标）；
  - "Yingte 向你挥手"。
- **节流**：连续信号（位姿每秒很多帧）不直接给模型，只在有语义变化时产生感知（走近、离开、注视超过约 2 秒、手势完成）。用现有的 rx 缓冲和 Coalescer 节流，大部分设成不唤醒，只有点名或指向时才唤醒。
- **按需看图**：确实需要"看"的时候（"这是什么？"），再由模块截一帧，作为图像块送进那次唤醒，和现在的 glance 模块一样。
- 这样多模态的复杂度留在模块里，可以单独测试、热插拔，心智体的核心保持纯文本。

## 7. 开发阶段怎么调试

1. **服务器侧，无设备**：用 Meta 开源的 IWER（Immersive Web Emulation Runtime，MIT 许可，npm 包），在无头 Chrome 里用 Playwright 自动化：
   - 进入沉浸会话，用代码控制头部位置、手柄和手势；
   - 截图，检查页面发给服务器的协议消息（主人位置、目光点名、捏合）；
   - 输入层做抽象（手柄、手、目光统一成"指向 / 选择"）。抽象层在模拟器里测，Vision Pro 的目光加捏合在真机上验证。
2. **真机遥测，第一天就做**：
   - 开发模式 `?debug=1`：页面通过 WebSocket 把 console 日志、报错、XR 会话信息（特性、输入源）、帧时间和掉帧、draw call 数、渲染分辨率发回服务器，记到 `runs/xr/` 下。
   - XR 里有浮动调试面板。构建完成后服务器推送刷新，不用摘头显。
   - 视觉问题：用 visionOS 的"录制我的视角"或 AirPlay 镜像到 Mac，把录像给 Agent 逐帧看。
3. **Mac，需要深入排查时才用**：
   - Safari Web Inspector：Mac 上 Safari 的"开发"菜单 → Vision Pro → 页面，可以打断点、看网络和性能时间线。前提：先用 Xcode 配对一次设备（免费，不需要付费开发者账号），再在 Vision Pro 设置里打开 Web Inspector（visionOS 1.2 之后可用）。
   - Xcode 的 visionOS 模拟器：免费，模拟器里的 Safari 也能测 WebXR，适合调交互流程，不代表性能。
   - 网页路线不需要写任何 Xcode 项目。

需要的环境：

- **Vision Pro**：装 Tailscale 并登录同一个 tailnet（Tailscale 文档把 Vision Pro 列为支持设备，用的是 iOS 版 App）；Safari 的 WebXR 在 visionOS 2 及以上默认开启。
- **服务器**：`tailscale serve`（HTTPS）已经就绪。开发时另起端口跑模拟世界，不消耗 LLM。
- **Mac**：可选（Web Inspector、模拟器）。

## 8. 一般 VR 设备：网页足够

- WebXR 覆盖的设备：
  - **Meta Quest**：Quest 浏览器的支持最完整，有手柄、手部追踪，还支持 immersive-ar 透视加平面检测。角色可以站在真实房间的地板上，这一点 Quest 网页端比 Vision Pro 网页端强。
  - **Pico 浏览器**。
  - **PC VR**：Chrome / Edge 加 SteamVR 等 OpenXR 运行时。
  - **Android XR**：Chrome 的支持还没确认。
- 同一个网页，按设备能力自适应：
  - 输入：手柄、手、目光加捏合，统一成"指向 / 选择"；
  - 移动：传送加分段转向，防晕动；支持坐姿和站姿。Vision Pro 没有手柄，用捏合地面传送；
  - 画质：Quest 是移动 GPU，用省电档；PC VR 开满画质；
  - 特性检测：支持 immersive-ar 时提供"在你房间里"模式。
- 需要专门 APP 的情况：Vision Pro 上的 AR 透视、需要商店分发或系统集成、网页性能真的不够。Quest 还能把网页装成 PWA。

## 9. 建议的下一轮（M7）

1. **XR 基础**：进入 XR、1:1 尺度、传送移动、捏合或手柄使用物体；IWER 自动化测试。
2. **开发遥测和 XR 调试面板**。
3. **"主人在场"环境模块**：头部位置、目光点名、指代、空间音频（见第 6 节）。
4. **真机调优**：先做 Vision Pro 的沉浸式 VR；有 Quest 的话再加 AR 模式。

之后：可扩展世界（第 5 节）、画面升级（WebGPURenderer、后处理、GPU 粒子）。

待定：世界风格倾向体素方块还是预制件拼装（Voxels 的做法见第 10 节）；是否有 Quest 或 PC VR 设备可以实测。

## 10. 链上世界的 XR 经验

（2026-10-26 查证）

### 现状

之前的链上世界里，只有 Voxels（原 Cryptovoxels）认真支持过 VR，也都没有 Vision Pro 原生应用。

| 世界 | XR 支持 |
|---|---|
| Voxels | 网页里直接进 VR。2018 年起支持 Oculus Go、Gear VR、Rift、Vive，后来的资料也列了 Quest；现在是否还在维护未核实 |
| Decentraland | 2019 年官方明确不支持 VR 头显。SideQuest 上有一个约 4 年前的 "Decentraland VR"，看不出发布者。2024 年有报道说计划做手机版和 VR，到 2026-10 实际上线的只有 Epic 版和手机版 |
| The Sandbox | 不支持，只有 Animoca "有兴趣"的二手报道 |
| Somnium Space | 一开始就为 VR 做的以太坊卖地世界（不在图鉴里） |
| 其余（OPCraft、Biomes、DUST、Dark Forest 和各个边玩边赚游戏） | 网页、PC 或手机上的平面游戏，未见 XR 支持 |

### Voxels 的做法

Voxels 基本就是本文路线的 2018 年版本：网页优先，同一个客户端跑桌面、手机和 VR。

- 渲染：Babylon.js；体素用贪婪网格合并加环境光遮蔽，纹理放在一张图集里由着色器查找。
- 服务器：WebSocket + Node.js，服务器端也跑 Babylon。
- 地块是轴对齐长方体，归属是以太坊上的 ERC721。
- 内容：体素搭结构，上面再放摆件（features：图片、模型、音频、脚本）。

### 可以借鉴的

1. **体素加摆件混合**：对应第 5 节"体素还是预制件"的待定项。建议两样都要：体素做地形和房子骨架，人和心智体都容易改；glTF 预制件做精细物件。
2. **编辑器门槛低**：社区评价它"像 Minecraft 一样简单"，同时有服务器端光照烘焙、拖放文件、多人实时协作。
3. **地块快照**：每块地都有带版本的快照，可以下载成 JSON；社区还把整个世界的快照存进了 Arweave 和 archive.org。这和 Xirang 的"签名快照 + 编辑日志，任何人可镜像"一致。
4. **草稿空间**：每个账号有一块不在地图上的免费空间，可以先在那里试建。对应到 Xirang：主人和心智体各有一块草稿地块，建好再发布，和 `design.py` 的 propose / dry-run / commit 是同一个模式。
5. **导游**：Voxels 最大的抱怨是很难找到值得去的地方；有人带着逛的地方体验最好，评测人也建议找社区老住户带路。Xirang 的常住心智体就是导游，可以接在"主人在场"模块之后：主人在 XR 里跟着她走。
6. **womp（世界内快照）**：玩家在世界里拍照分享，这也是现在从外面唯一能看到的活跃迹象。心智体也可以拍，既当日记，也是对外的动态。

### 要避开的

1. **网页 XR 不会自己变好**：2022 年创始人 Ben Nolan 说 "Our WebXR is terrible. It's absolutely terrible."，在 Quest 2 上会崩溃、加载慢。第 7 节的真机遥测和 IWER 自动化应当从第一天起就是硬要求。
2. **外链会失效**：地块大量引用外部图片，图一挂，地块就残了。地块内容应全部放进签名快照，按内容寻址，不引用外链；这样 XR 里的加载时间也可控。
3. **脚本跑在客户端**：据一份较老的社区文档，地块脚本在每个访客的浏览器沙箱里各跑一份，访客之间不能共享状态。Xirang 让地块服务器跑逻辑，避开了这个问题。
4. **任意 3D 内容难加载**：Voxels 2022 年就承诺支持 VRM 头像，之后一直延期。Mindform 已经在用 three-vrm，但开放给其他地主上传头像和模型时会遇到同样的问题，需要格式、面数和贴图大小的上限。

囤地和空地（约三分之一地块没人开发）属于土地制度，Xirang.md 第 7 节的设计已经针对它。美术方面的教训见 ArtStyle.md。

## 参考来源

- [visionOS 26 Spatial Web Dev: WebXR, model, USDZ](https://www.buildmvpfast.com/blog/apple-visionos-web-developers-spatial-pwa-2026)
- [WebXR in 2026: VR and AR in the Browser, Explained (DEV)](https://dev.to/aplusgamesstudio/webxr-in-2026-vr-and-ar-in-the-browser-explained-7co)
- [WebXR Compatible Browsers (2026)](https://threejsresources.com/webxr/browsers)
- [WebXR Browser and Headset Support](https://www.abratabia.com/webxr-games/webxr-device-support.php)
- [WebGPU is now supported in major browsers (web.dev)](https://web.dev/blog/webgpu-supported-major-browsers)
- [WWDC25: Safari / WebGPU](https://developer.apple.com/fr/videos/play/wwdc2025/236/?time=511)
- [WebGPU baseline 2026, three.js](https://vr.org/articles/webgpu-baseline-2026-three-js-webxr-default)
- [Unity visionOS package docs (3.1)](https://docs.unity3d.com/Packages/com.unity.xr.visionos@3.1/manual/index.html)
- [Unity PolySpatial docs (3.0)](https://docs.unity3d.com/Packages/com.unity.polyspatial@3.0/manual/index.html)
- [Deploy Tailscale on iOS/tvOS using MDM（列出 Vision Pro）](https://tailscale.com/docs/integrations/mdm/ios)
- [Inspecting visionOS — Safari developer tools (Apple)](https://developer.apple.com/documentation/safari-developer-tools/inspecting-visionos.md)
- [Try out your website in the spatial web (WebKit)](https://webkit.org/blog/15421/try-out-your-website-in-the-spatial-web/)
- [WWDC24 10066: Test and debug WebXR](https://developer.apple.com/jp/videos/play/wwdc2024/10066/)
- [Apple 开发者论坛：visionOS 1.1 "No Inspectable Applications"](https://developer.apple.com/forums/thread/747359)
- [Vision Pro 配对与 Web Inspector 步骤（zenn.dev）](https://zenn.dev/tekion_day/articles/7da94b0bb7caf1)
- [Introducing IWER (Meta)](https://developers.meta.com/horizon/blog/immersive-web-emulation-runtime-iwer-webxr-meta-quest-developer/)
- [iwer (npm)](https://npmjs.com/package/iwer)
- [Immersive Web Emulator (GitHub)](https://github.com/meta-quest/immersive-web-emulator/)
- [WebXR Mixed Reality in Quest Browser (Meta)](https://developers.meta.com/horizon/documentation/web/webxr-mixed-reality/)
- [Meta Quest Browser (Wikipedia)](https://en.wikipedia.org/wiki/Meta_Quest_Browser)

第 10 节：

- [Voices of VR #1117: Deconstructing Voxels (2022-08)](https://voicesofvr.com/1117-deconstructing-voxels-formerly-cryptovoxels-virtual-land-speculation-the-experiential-gap-of-crypto-based-metaverse-neighborhoods/)
- [HTML5 Game Devs: Cryptovoxels（Ben Nolan，2018）](https://www.html5gamedevs.com/topic/38281-cryptovoxels-an-ethereum-based-virtual-world/)
- [HackMD: Voxels notes](https://hackmd.io/@XR/voxels)
- [Cryptovoxels Scripting API (HackMD)](https://hackmd.io/@OgClpWKqTcSEpCf0Hp0u_A/HkCHQy4OS)
- [Crypto Voxel Scripting (GitHub gist)](https://gist.github.com/geggleto/a53c393f0d0d24eec0fab23aa4b1ee8b)
- [101 Blockchains: Cryptovoxels Metaverse（免费的非网格空间）](https://101blockchains.com/cryptovoxels-metaverse/)
- [Ryan Schultz, 2019-05-22（Decentraland 不支持 VR，Cryptovoxels 支持）](https://ryanschultz.com/2019/05/22/)
- [Ryan Schultz: Cryptovoxels: Taking a Second Look（2018 年的头显支持）](https://ryanschultz.com/2018/11/page/3/)
- [Finder: Cryptovoxels vs Decentraland](https://www.finder.com/nfts/cryptovoxels-vs-decentraland)
- [SideQuest: Decentraland VR](https://sidequestvr.com/app/11626)
- [NFT Plazas: Decentraland's Push Toward Mobile and VR](https://nftplazas.com/decentraland-mobile-and-vr/)
- [Cyberpost: The Sandbox VR support](https://cyberpost.co/?p=456584)
- [VRScout: Somnium Space](https://vrscout.com/news/somnium-space-social-vr-ethereum-blockchain/amp/)

