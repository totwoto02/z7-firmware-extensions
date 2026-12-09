# 尼康 Z7 滤镜/胶片模拟移植可行性分析

> **2026-12-09 勘误与最新现状**：
> 1. **纠正早期“Z7 未官方获得 20 种创意优化校准”的误判**：初代 Z7/Z6 2018 年首发即官方原生支持全部 20 种创意优化校准；对 `Z_7_0380.bin` 的深度反汇编也证实，主优化校准注册表（`0x1154A568`，28 字节 × 37 项）、菜单渲染循环（`0x10359484`，`cmp r6, #0x25`）、PTP `0xD200` 枚举器（`0x1053303A`，37 项）均原生放行全部 20 种创意优化校准，**不存在休眠门控**。
> 2. **纠正 `0x04390080` 含义**：§5.7 中 `0x04390080` 实为 Z7 文件读取接口的操作成功返回码（与 `sound_layout_z7.py` 中 `SUCCESS` 一致），并非文件头中的机型产品码。
> 3. **渲染参数表主索引已定位（`0x11712DC8`）并已落地实验性实现**：该表共 344 个指针，前 28 组（每组 8 个子表指针）对应 8 套标准优化校准（约 15 KB/套）和 20 套创意优化校准（`0x1298` = 4,760 字节/套，另配 `0x11713268` 的 20 项 129 点 RGB 曲线指针）。本仓库已在 `src/z30_extensions/features/film_sim_z7.py` 落地实验性 `film-sim` 预设（重定向 `Toy` 槽位 9 个指针注入 Classic Chrome 4,760 字节块，并按实测硬件 32 扇区非连续 `atan(k/4)` 角度映射与三线性插值支持 `.cube` 3D 查找表拟合）。
>
> 以下正文已同步修正早期第一、二轮逆向中与上述事实冲突的表述；离线逆向结论均**未经真机实测**。

分析日期：2026-10-15。分析对象：`Z_7_0380.bin`（SHA-256 `07cf1951...441a2`，已校验为原厂镜像）。
修订记录：2026-10-15 第二轮逆向追加 §5.6-§5.8（基础枚举提取、文件解析层、UI 参数 ID），并**纠正首轮「零 NP3 痕迹」的误判**（首轮字符串扫描 minlen=5 漏掉 3 字符 magic，详见 §5.5/§5.7）。

---

## 1. 术语与背景

- **优化校准（Picture Control, PC）**：尼康的色彩/色调渲染方案。标准优化校准（Standard/Neutral/Vivid/Monochrome/Portrait/Landscape/Flat）内置于所有 Z 机型。
- **创意优化校准（Creative Picture Control，共 20 种）**：滤镜/胶片模拟类效果，效果强度可调，自 2018 年初代 Z7/Z6 起即内置于 EXPEED 6 系列全系机身（Z7/Z6/Z50/Z5/Z6II/Z7II/D780 均原生支持）。本文研究目标是在 Z7 原生创意优化校准框架下，自定义或复刻第三方胶片模拟（如 Classic Chrome）。
- **NCP**：自定义优化校准文件（老格式），Z7 可经「管理优化校准」菜单从存储卡 `NIKON\CUSTOMPC\` 目录加载。
- **NP3（Flexible Color Picture Control）**：EXPEED 7 世代新格式（色彩混合器/三级调色/257 点曲线），配合尼康云创（Nikon Imaging Cloud）配方分发，仅 Zf/Z8/Z9/Z6III/Z5II/Z50II/ZR 支持。
- **Rich Tone Monochrome/Portrait**：EXPEED 7 机型固件新增的重色调系列优化校准。

## 2. 本仓库可复用基础设施

| 资产 | 位置 | 对滤镜移植的作用 |
|---|---|---|
| 容器 XOR 解码 + 模块提取 | `src/z30_extensions/container.py` | 取得 EG/MAIN 模块做逆向（本次已复用） |
| 地址映射（BASE=0x10020000、SCATTER） | `src/z30_extensions/platform/z7_380.py` | 文件偏移↔运行地址换算 |
| 等长校验补丁 + 尾部追加 + CRC 重建 | `patch.py` / `plan.py` | 最终打补丁的承载框架 |
| 设置菜单注入（page table 空闲页/空闲控件扫描） | `features/shutter_sound.py` | 若需为创意优化校准加 UI 入口可复用 |
| 属性系统地址（Z7 描述符组表 `0x114D8D9C`、存储表 `0x114D09AC`；Z30 为 `0x114F774C` / `0x114EB97C`） | `tools/native_runtime.py` | 定位 PC 选择状态对应的属性键 |
| Keystone/Thumb 发射器 + Unicorn 离线验证链 | `assembly.py` / `tools/verify_*.py` | 补丁逻辑先离线仿真再考虑刷机 |

边界声明：`docs/z7-differences.md` 中「不修改 ISP/RAW/CMOS 参数」是此前三功能的范围声明；本次分析为只读逆向，未越过该边界，但后续**启用创意优化校准必然触碰图像管线**，需按新任务重新评估风险。

## 3. 先例开源项目借鉴矩阵

已克隆至 `reference/`（gitignore，不入库）并研读：

| 项目 | 平台 | 可借鉴资产 | 对本项目的映射 |
|---|---|---|---|
| [horshack-dpreview/NikonPictureControlsDev](https://github.com/horshack-dpreview/NikonPictureControlsDev) | 尼康 | NCP 结构逆向：记录 1 中偏移 0x24 为**基础曲线枚举**（u16 BE，基础 TRC 内嵌于相机固件、NCP 仅引用枚举）；自定义曲线=257 点 1D LUT（输出 0–32767）；TRC→sRGB gamma→PC 参数的管线顺序 | 路线 A（文件级移植）的格式基础；其自制 NCP（Linear/ISOless 等）即「不改固件、只改文件」思路的实证 |
| [simeonpilgrim/nikon-firmware-tools `dumpncp.pl`](https://github.com/simeonpilgrim/nikon-firmware-tools/blob/master/nfiles/dumpncp.pl) | 尼康（DSR 时代延续） | NCP 为 TLV 记录格式（magic `NCP\0`，记录=ID+长度+体）；遗留基础枚举表：STANDARD=0x0001、VIVID=0x00C3、NEUTRAL=0x03C2、PORTRAIT=0x0486、LANDSCAPE=0x04C7、MONOCHROME=0x064D（**FLAT 与 20 创意枚举值不在其中，2014 年后新增，需另行提取**）；未知记录按长度跳过=向前兼容 | 解析/构造 NCP 的参考实现；「创意枚举数值」列为后续任务 |
| [ssssota/nikon-flexible-color-picture-control](https://github.com/ssssota/nikon-flexible-color-picture-control) | 尼康 | NP3 字段级布局（MIT、零依赖 TypeScript）：名称 0x18、清晰度 0x5C、对比度 0x110、饱和度 0x142、8 色色彩混合器 0x14C-0x161、三级调色 0x170-0x182、257×u16 曲线 0x1CC | 若未来做 NP3 兼容层或解析测试向量可直接移植其常量表 |
| [shouryan01/Nikon-Recipes](https://github.com/shouryan01/Nikon-Recipes) | 尼康 | 474 个配方文件；实测确认**绝大多数为 NP3（版本串 `0310`）**，即现代滤镜生态已全面 EXPEED 7 化；SD 卡加载路径 `NIKON\CUSTOMPC\` 与 Z7 固件内 `B:\NIKON\CUSTOMPC\` 字符串一致 | 路线 A 的测试素材库；同时印证「NP3 上老机」是该生态的核心痛点 |
| [fujihack/patcher](https://github.com/fujihack/patcher)（另见 [fujihack.org](https://fujihack.org)、[wiki](https://wiki.fujihack.org)） | 富士（其他品牌先例） | 固件解析→载荷导出反汇编→暴力搜索替换→keystone.js 汇编补丁→CI 自动校验和，全链路工具化；「尽可能多的防错检查」原则 | 与本仓库 Keystone Python + 等长校验思路同构，验证了方法论；其 CI 自动化补丁+校验流程值得后续引入 |
| [Magic Lantern](https://www.magiclantern.fm)（[reticulatedpines 镜像](https://github.com/reticulatedpines/magiclantern_simplified)） | 佳能（其他品牌先例） | 运行时 hook/模块化加载架构——业界最成熟的相机固件扩展范式 | Z 系列无运行时加载入口（静态补丁模式），借鉴仅限 hook 设计与功能开关组织方式 |
| [Wonder-Lantern](https://github.com/vic2349/Wonder-Lantern) | 尼康 Z6 | 自定义快门声音（本仓库 shutter-sound 的参考，已消化为既有功能；克隆仓库现为空壳） | 证明 Z6（Z7 姐妹机、同代固件）静态补丁可行，间接支撑 Z7 图像管线外/内补丁的工程可信度 |
| [RawTherapee 社区：Recreating Nikon Picture Control](https://discuss.pixls.us/t/recreating-nikon-picture-control/55192) | 跨平台 | 开源复刻尼康 PC 渲染管线的社区实践：确认 PC 由「固件内嵌基础曲线 + 参数微调」构成、大半为数据驱动 | 支撑「创意优化校准=固件内数据表+引擎，跨同代固件可搬」的判断 |

**借鉴结论**：没有任何公开项目实现过「跨机型整块移植滤镜引擎到固件」；社区路线分两支——文件级（horshack：改 NCP 内容）与固件级（本仓库/Wonder-Lantern：等长补丁+尾部追加）。本仓库的差异化机会在于第三条：**启用固件内已存在的休眠子系统**。

## 4. 官方功能矩阵（滤镜家族）

| 机型（上市） | 处理器 | 20 创意优化校准 | Rich Tone 系列 | NP3/云创配方 | 自定义 NCP 卡加载 |
|---|---|---|---|---|---|
| Z7/Z6（2018） | EXPEED 6 | ✓（原生支持 20 种） | ✗ | ✗ | ✓ |
| Z50（2019-11） | EXPEED 6 | ✓（首发） | ✗ | ✗ | ✓ |
| Z5（2020-07） | EXPEED 6 | ✓ | ✗ | ✗ | ✓ |
| Z6II/Z7II（2020-10） | 双 EXPEED 6 | ✓ | ✗ | ✗ | ✓ |
| D780（2020） | EXPEED 6 | ✓ | ✗ | ✗ | ✓ |
| Zf（2023） | EXPEED 7 | ✓ | + Rich Tone Monochrome | ✓ | ✓ |
| Z8/Z9 | EXPEED 7 | ✓ | + Rich Tone Mono/Portrait | ✓ | ✓ |
| Z6III（2024）/Z50II（2024）/Z5II/ZR | EXPEED 7 | ✓ | ✓ | ✓（云创主打） | ✓ |

20 种创意优化校准官方名单（Nikon USA 教程）：**Dream, Morning, Pop, Sunday, Somber, Dramatic, Silence, Bleached, Melancholic, Pure, Denim, Toy, Sepia, Blue, Red, Pink**（彩色 16）+ **Charcoal, Graphite, Binary, Carbon**（单色 4）。

社区共识（[DPReview 2024-09 讨论](https://www.dpreview.com/forums/threads/picture-controls.4775763)、[Reddit](https://www.reddit.com/r/Nikon/comments/1t41ojn/i_downloaded_every_nikon_creative_picture_control)）：EXPEED 7 新创意控制（NP3 类）无法在老机身加载，普遍归因「处理器限制」——**该说法未经固件级验证**，本次逆向证明至少在名称/枚举/服务层，Z7（EXPEED 6）固件已内置同代创意优化校准的完整骨架。

## 5. Z7 C 3.80 固件实逆向发现（核心证据）

方法：`container.py` 解码容器 → 提取 `eg1610_038000.bi`（33,052,090 字节）→ ASCII/UTF-16 全量字符串提取（99,807 + 88,375 条）→ 关键词定位 → Capstone Thumb 反汇编 → 绝对指针/BL 交叉引用扫描。工作产物在 `analysis/`（gitignore）：`eg1610_038000.bi`、`strings_all.txt`。

### 5.1 容器四模块布局

| 模块名 | 大小 | 推测职责 |
|---|---|---|
| `ex1610_037000.bi` | 524,290 B | EXPEED 协处理器/ISP 相关（待逆向） |
| `_tpj01_v140.bin` | 57,346 B | 未知小模块（待逆向） |
| `eg1610_038000.bi` | 33,052,090 B | **MAIN（本仓库补丁对象，创意优化校准服务层在此）** |
| `vr1610_010200.bi` | 838,664 B | VR/防抖固件 |

### 5.2 名称表与匹配函数（创意优化校准存在性实证）

VA = 文件偏移 + 0x10020000（MAIN 装载基址）。

**名称表 `0x10325678-0x10325B4A`**（null 结尾、4 字节对齐，前面紧邻白平衡/闪光模式名称表，属同一「枚举→名称」字符串包）：

```
0x10325678  STANDARD    NEUTRAL    VIVID     MONOCHROME
0x1032569C  LANDSCAPE   PORTRAIT   FLAT                    ← Z7 官方 7 种
0x103256C0  DREAM       MORNING    POP       SUNDAY
0x103256E4  SOMBER      DRAMA(TIC) SILENCE                ← 创意·彩色簇 1
            …（间隔一段代码，见下）…
0x10325AE0  BLEACH      MELANCHOLIC  PURE    DENIM  TOY
0x10325B08  SEPIA       BLUE       RED       PINK         ← 创意·彩色簇 2
0x10325B24  CHARCOAL    GRAPHITE   BINARY    CARBON       ← 创意·单色簇
0x10325B4C  NEUTRAL     MONOCHROME  FLAT                   ← 兜底/单色基线
```

与第 4 章官方 20 种名单**逐字吻合**。

**名称→枚举匹配函数 `~0x103256E8-0x10325807`**：strcmp 链（`blx 0x10239278` 为比较函数）逐个以 `adr` 取上表字符串比较，命中返回枚举 ID。已核对 ADR 落点：`#0x3E8`→BLEACH、`#0x3E4`→MELANCHOLIC/PURE、`#0x3E0`→DENIM、`#0x3DC`→TOY、`#0x3D4`→SEPIA。返回值覆盖 1–0x1B（含全部 20 创意 ID 段），链尾未匹配返回 0x26（38）——**优化校准枚举空间至少 0–38**（约 = 1 Auto + 7 标准 + 20 创意 + 9 自定义槽 C-1..C-9 + 余量），创意优化校准被完整编入 Z7 的枚举体系。

**分类服务函数簇 `0x10325808-0x103259BC+`**：约 12 个小函数，读 `状态基址+0x1000+{0x4D0,0x4E8,0x4EA,0x4F6,0x538,0x53A,0x920,0x925-0x927,0x92E}` 等字段并归一化为小枚举；其中 `0x10325808` 将当前优化校准名（状态基址+0x150E 处缓冲）与 NEUTRAL/MONOCHROME/FLAT 比较（ADR 落点 0x10325B4C/0x10325B54/0x10325B60 已核对）。这是 `SettingDataService_PictureControl.c` 风格的服务层。

### 5.3 其他关键锚点

| 锚点 | VA | 含义 |
|---|---|---|
| `PictureControlService.c` | 0x101EEBCC | PC 服务模块断言文件名（模块存在证据） |
| `SettingDataService_PictureControl.c` | 0x101B24DC | 设置数据服务 PC 模块名 |
| `PictureControlSe...`（截断串） | 0x11F991D0 | SCATTER 初始化数据区内又一处 PC 服务串 |
| `B:\NIKON\CUSTOMPC\` ×2 | 0x101F10F8 / 0x101F1544 | 卡加载/保存自定义优化校准的工作路径（与 Nikon-Recipes 的 SD 布局一致） |
| `Creative Picture Control`（ASCII） | 0x104D0628 | 独立于菜单资源的英文串，嵌在代码区（EXIF/元数据标签或调试标签，待逆向） |
| UTF-16 菜单资源 | 0x10D4AB40-0x10E1A09A 等 | Manage Picture Control / Set Picture Control 全语言菜单（Z7 官方功能） |

### 5.4 调用方（BL 交叉引用，指向 0x10325400-0x10325D00 的 30 处）

- `0x102D2310-0x102D24B8`：**15 处密集调用**——重度消费方，疑似 EXIF/元数据写入或 PC 状态聚合模块；
- `0x102D4490-0x102D46FA`：5 处；
- `0x10308168/0x10308172`：2 处；
- `0x10221CDE → 0x10325422`（白平衡名称区）、`0x10325D08/0x10325D10`、`0x1072488C`（疑误报）。

### 5.5 负面信号（不可行性证据，含一处纠正）

- **纠正**：首轮报告称「全镜像零 `NP3` 命中」有误——首轮 ASCII 字符串扫描最小长度取 5，漏掉了 3 字符 magic。第二轮按字节精确搜索证实 **`NP3\0`（2 处）、`NP2\0`（1 处）magic 存在于自定义优化校准文件模块内**（§5.7）；`NPP`/`EXPEED` 仍为零命中；
- 无 `Rich Tone` 字符串 → Rich Tone 系列引擎/数据不在 Z7 固件；
- 渲染参数表已于第三轮逆向定位在 MAIN 内 `0x11712DC8`（28×8 指针）与 `0x11713268`（20 项 129 点 RGB 曲线指针），由 `0x10194038` 读取；且 Z7 菜单原生放行全部 20 种创意优化校准，无隐藏门控。

### 5.6 基础枚举映射表（第二轮：创意枚举值直接从 Z7 固件提取成功）

已知基础枚举常量（dumpncp.pl 遗留表：STANDARD=0x0001、VIVID=0x00C3、NEUTRAL=0x03C2、PORTRAIT=0x0486、LANDSCAPE=0x04C7、MONOCHROME=0x064D）在 MAIN 静态数据 **0x10654E90-0x10654F68（表 A）与 0x10654F6C-0x10655044（表 B）** 两处以 `{u32 内部 ID, u32 基础枚举}` 对的形式共现。破译结果：

| 优化校准 | 基础枚举 | 内部 ID（表 A / 表 B） |
|---|---|---|
| STANDARD | 0x0001 | 0x1423 / 0x14E2 |
| NEUTRAL | 0x03C2 | 0x1423 / 0x14E2 |
| VIVID | 0x00C3 | 0x1424 / 0x14E3 |
| MONOCHROME | 0x064D | 0x1425 / 0x14E4 |
| PORTRAIT | 0x0486 | 0x1428 / 0x14E7 |
| LANDSCAPE | 0x04C7 | 0x1427 / 0x14E6 |
| FLAT（推定，遗留表未收录） | 0x028E | 0x1429 / 0x14CD |
| **20 种创意优化校准** | **0x0801-0x0814（连续 20 值）** | 0x13FC-0x1420 连续段 / 0x14CE-0x14E0 连续段 |
| 兜底/未指定（推定） | 0x02CF | 0x1422 / — |

创意 20 枚举与名称表顺序一一对应：**Dream=0x0801、Morning=0x0802、Pop=0x0803、Sunday=0x0804、Somber=0x0805、Dramatic=0x0806、Silence=0x0807、Bleached=0x0808、Melancholic=0x0809、Pure=0x080A、Denim=0x080B、Toy=0x080C、Sepia=0x080D、Blue=0x080E、Red=0x080F、Pink=0x0810、Charcoal=0x0811、Graphite=0x0812、Binary=0x0813、Carbon=0x0814**。

两张表的引用者已定位：字面量 0x10356EC4（→表 B 尾）、0x103594F0（→表 A 首），即 0x10356xxx-0x10359xxx 的优化校准服务/UI 模块。**第 8 章原任务 3（提取创意枚举数值）就此完成，无需供体固件。**

另有四处升序「合法内部 ID 清单」包含创意族整段 **0x0800-0x0813（20 项）**：0x11549E3C、0x11552BF4、0x11553774（ROM 静态数据）与 0x11F844F4（SCATTER 初始化数据源区内、运行时驻留 RAM）——同清单还含 0x0700-0x0710（17 项，疑标准+自定义族）与 0x0D00-0x0D10（17 项，数量与白平衡预置吻合），佐证这是分域合法 ID 校验/枚举表。

### 5.7 自定义优化校准文件解析层（第二轮：路线 A 的文件层证据）

`B:\NIKON\CUSTOMPC\` 所在的 0x101F0xxx 模块为自定义优化校准文件栈，含 **NCP、NP3、NP2、"0100"（版本串）、"PICCON"（PICture CONtrol 格式名）全部 magic**：

- **`NCP\0` magic（0x101F03B0）是代码字面量池中的 u32 比较常量**（0x0050434E），非字符串资源——专用于文件头比对；
- **解析主函数 0x101F0252**：初始化 0x28 字节解析上下文 → 调用文件接口并与字面量 **0x04390080** 比对（**第三轮纠偏**：`0x04390080` 实为 Z7 文件读取接口的操作成功返回码，即 `sound_layout_z7.py` 中的 `SUCCESS`，并非 NCP/PICCON 文件头内的目标机型产品码）→ 随后进入 TLV 记录循环：每条记录 ID 为**大端 u32**（`rev` 字节序反转，与 dumpncp.pl 的 `unpack 'N'` 一致）；
- **记录 ID 白名单**：`1`、`2`（NCP 遗留主记录/曲线记录，走独立分支）与 `0x100-0x1700` 的 0x100 粒度族：0x200/0x300/0x400/0x500/0x600/0x700/**0x800**/0x900/0xA00/0xB00/0xC00/0xD00/0xE00/0xF00/0x1000-0x1700。**0x800 族（创意优化校准参数）在白名单内**；未知 ID 走 0x101F0444 错误路径；
- 族记录经 0x101F03C6 的统一处理器（`bl 0x101EFF2E`，按 0x101F07AC 所指注册表分发 handler）处理后回到记录循环；**成功路径 0x101F041A-0x101F043E 将解析结果提交进输出对象并返回 1**——是「解析应用」而非「跳过」；
- 0x101F10E8 处 `NP3\0`/`PICCON\0`/`B:\NIKON\CUSTOMPC\` 与一组 0xA28xxxxx RAM 指针同池，属卡目录扫描/文件识别代码。

**判定**：Z7 的自定义优化校准文件解析器在记录 ID 层明确接受创意参数族（0x800），并持有创意基础枚举↔内部 ID 的完整映射（§5.6）。0x800 族 handler 是否完整应用创意参数、以及后续 UI/渲染环节是否放行，仍待逆向/真机（第 8 章）。

### 5.8 UI 层创意参数证据（第二轮）

优化校准编辑对话框构建器（0x10356E40-0x10356E8C 一带）在构建控件时使用 **`movw r2,#0x8030`、`movw r2,#0x8032`——0x8xxx 创意参数子 ID**（疑为效果强度等编辑项），并将生成的资源挂接进对话框对象（`[r4,#0x58]/[r4,#0x5C]`）。结合 §5.6 的合法 ID 清单（含 0x0800-0x0813 整段）及第三轮确认的 `0x10359484` 菜单渲染循环，UI 基础设施与菜单列表均原生支持全部 20 项创意优化校准。

## 6. 可移植列表（核心交付）

评级含义——可行性：高（证据充分/基础设施齐备）、中（需关键验证）、低（存在未证实的硬依赖）、✗（不可行）；工作量：人日级（≤3）/周级（1-4 周）/月级（>1 月）。

| # | 功能 | 来源机型（固件） | 移植路线 | 可行性 | 工作量 | 风险 | 依据 |
|---|---|---|---|---|---|---|---|
| 1 | **自定义硬件胶片模拟**（替换选定创意优化校准槽位，如 `Toy` → Classic Chrome） | Z7 本机原生渲染表 `0x11712DC8` + 自定义 4,760 字节参数块 | **D：参数表指针重定向**（零代码钩子，已实现 `film_sim_z7.py`） | **高（已实现离线验证）** | 已落地 MVP；调色精调需真机实拍闭环 | 中：触碰图像色彩参数表，最终色彩观感只能真机确认 | `0x11712DC8`、`0x11713268` 与 `0x10194038` 已由 Unicorn 28 槽位验证通过；Z7 硬件 32 扇区非连续 `atan(k/4)` 映射已由原厂 `Blue` 矩阵校准 |
| 2 | 创意优化校准的 NCP/PICCON 文件化加载 | 无需供体（自造文件） | **A：文件级**——用创意基础枚举（0x0801-0x0814）构造 NCP/PICCON 文件，经现有「管理优化校准」菜单从 `NIKON\CUSTOMPC\` 加载 | **中高（升级）** | 人日级（枚举值已到手，直接进入造文件+真机实测） | 低：不刷机、可随时删除；剩余风险为 0x800 族 handler 完整性与 UI 列表放行 | §5.6 枚举映射表、§5.7 解析器白名单含 0x800 族（注：`0x04390080` 为文件接口成功码而非文件头字段）、§3 horshack 格式知识；**原「待提取枚举」任务已完成** |
| 3 | 第三方胶片模拟配方（Portra/Kodachrome/Classic Chrome 复刻等，NCP 部分） | Nikon-Recipes 等社区的 NCP 文件 | 直接用现有官方能力，必要时改写基础枚举/曲线 | **高（本来就可用/待实测具体文件）** | 人日级 | 低 | Z7 官方支持 NCP 卡加载；Recipes 库中 NCP 子集即测试集 |
| 4 | Rich Tone Monochrome / Rich Tone Portrait | Zf/Z8/Z9（EXPEED 7） | B'：跨代引擎移植 | **低** | 月级+ | 高：新代引擎+数据结构差异大，Z7 固件零痕迹 | §5.5：无 Rich Tone 字符串 |
| 5 | NP3 Flexible Color（色彩混合器/三级调色/云创配方加载） | EXPEED 7 机型 | B'：需自写 NP3 解析器并把新参数映射进老管线 | **低（接近✗）** | 月级+ | 高 | §5.7 纠正：NP3 magic 被 Z7 文件层识别（非首轮误判的「零痕迹」），但 flexible-color 参数族的完整管线支持未证实；现代配方生态（Recipes 库 474 文件绝大多数 NP3）与 Z7 断层依旧 |
| 6 | 尼康云创配方在线下载 | Z6III/Z5II/Zf/Z50II/ZR | 依赖云端账户栈+Wi-Fi 服务栈整体移植 | **✗** | — | — | 官方明确仅 EXPEED 7 新机型；服务端也会校验机型 |
| 7 | 自制配方基线（Picture Control Utility 2 / NX Studio 导出 NCP） | 官方工具 | 不打补丁的对照路线 C | 高（现有能力） | 0 | 无 | 富士感直出社区实践；作为路线 A/D 的效果对照基准 |

**推荐主线**：#1（已在 `film_sim_z7.py` 落地 `Toy` 槽位指针重定向与 `.cube` 拟合，进入真机色彩标定）与 #2/#3（零刷机风险 NCP 文件加载）并行推进；#4/#5/#6 明确排除出路线图。

## 7. 技术路线结论

- **路线 A（文件级，NCP/PICCON 构造）**：基础曲线内嵌固件、NCP 仅引用枚举（horshack 实证）→ **第二轮逆向已确认 Z7 解析器持有创意基础枚举映射（0x0801-0x0814，§5.6）且记录族白名单含创意参数族 0x800（§5.7）**。下一步即按 dumpncp.pl 的标准 TLV 布局+大端记录 ID 构造测试文件（记录 1 基础枚举置 0x0801 起、强度字节按 0x80 偏移编码；**注意：不要把文件接口成功码 `0x04390080` 写入文件头**），插卡经「管理优化校准→载入/保存→复制到照相机」验证。零刷机风险，失败模式是 0x800 族 handler 不完整或 UI 列表不放行（第三轮逆向已证实 Z7 固件渲染参数表 `0x11712DC8` 与菜单全链路均已就绪，见文首纠偏）。
- **路线 D（固件级，渲染参数表指针重定向）**：已定位 Z7 原生创意优化校准渲染参数表 `0x11712DC8`（28 组 × 8 子表）与 `0x11713268`（20 项 129 点 RGB 曲线），且菜单原生放行全部 20 项，无需修改任何 ARM 代码。通过重定向选定创意槽位（当前选 `Toy`，第 19 组 / 创意第 11 项）的 9 个指针到尾部 4,760 字节自定义参数块，即可注入硬件级胶片模拟（已在 `film_sim_z7.py` 落地）。
- **路线 B（同代整机搬运）**：仅当路线 D 证实引擎/数据缺失时启动；供体选 Z50/Zfc（eg2090 家族，本仓库有 Z30 同家族逆向知识）。
- **路线 C（官方工具基线）**：不构成移植，作为效果对照与降级方案。
- **路线 B'（跨代搬运，EXPEED 7→6）**：Rich Tone/NP3 均属此类，证据（§5.5）与生态判断均不支持，**排除**。

## 8. 后续任务清单（按优先级，2026-12-09 修订）

1. **✅ 已完成：创意基础枚举提取**——0x0801-0x0814 + FLAT=0x028E，直接取自 Z7 固件映射表（§5.6）。
2. **✅ 已完成：菜单放行与渲染参数表定位**——确认 Z7 原生无隐藏菜单门控，渲染参数表位于 `0x11712DC8` 与 `0x11713268`，并已落地 `film_sim_z7.py` 与 28 槽位 Unicorn 验证。
3. **构造并实测路线 A 测试文件（零刷机风险）**：按 dumpncp.pl 标准 TLV 布局构造自定义 NCP/PICCON 文件（记录 ID 大端；注意 `0x04390080` 是固件文件读取接口成功码，**无需也不应**写入文件头），插卡走「管理优化校准」加载。
4. **真机实拍验证与色彩标定**（用户手动执行）：在真实 Z7 机身上验证 `film-sim`（`Toy` 槽位 Classic Chrome）实拍色彩与离线 PC 预览的一致性，必要时微调 `sub1`/`sub2`/`extra` 参数。

## 9. 参考资料

- [Nikon USA – Picture Controls Step-by-Step](https://www.nikonusa.com/learn-and-explore/c/tips-and-techniques/picture-controls-step-by-step)（20 创意名单）
- [Nikon Asia – Creative Picture Controls](https://www.nikon-asia.com/articles/how-to-give-your-images-and-video-a-different-look-using-creative-picture-controls)
- [Nikon Digitutor – Z7II/Z6II Creative Picture Controls](https://imaging.nikon.com/imaging/support/digitutor/z_7II_z_6II/techniques/201902_25_03_ml.html)
- [Nikon Z50II 在线手册 – 优化校准/云创](https://onlinemanual.nikonimglib.com/z50II/zh-cn-prc/18-07.html)、[尼康云创产品页](https://www.nikon.com.cn/sc_CN/product/software/nikon-imaging-cloud)
- [DPReview Forums – Picture Controls（2024-09）](https://www.dpreview.com/forums/threads/picture-controls.4775763)、[Reddit – I downloaded every Nikon Creative Picture Control](https://www.reddit.com/r/Nikon/comments/1t41ojn/i_downloaded_every_nikon_creative_picture_control)
- [Nikon Asia – Z8 新固件（Rich Tone Portrait）](https://www.nikon-asia.com/articles/enhance-your-creative-process-with-the-new-firmware-upgrade-for-the-nikon-z-8)
- 开源项目见第 3 章矩阵内链接。

## 10. 诚实性声明

- 本文全部固件结论来自**离线静态逆向与 Unicorn 仿真**，未做任何真机刷写与实拍验证；`film-sim` 在真机图像信号处理器上的最终色彩观感与路线 A 文件加载结果均须以真机实测为准。
- **首轮报告的一处误判已在第二轮纠正**：`NP3` magic 实际存在于 Z7 固件（首轮字符串扫描最小长度参数漏检 3 字符串），相关结论已全文修正（§5.5/§5.7/§6）。
- `analysis/`（解码镜像、字符串导出）与 `reference/`（先例项目克隆）为不入库工作产物；`Z_7_0380.bin` 为用户手动下载的原厂镜像（哈希已验）。
- 官方功能矩阵基于尼康公开资料整理，个别上市月份可能有出入，不影响结论。
