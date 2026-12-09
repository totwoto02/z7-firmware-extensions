# Nikon Z7 C 3.80 移植说明

## 当前状态

本仓库的通用补丁框架、容器解码和以下 Z7 C 3.80 功能已经移植：

| 功能 | 状态 | 说明 |
| --- | --- | --- |
| 固件容器解码 / MAIN 提取 | 已完成 | 使用 Z7 专属零字节观测表恢复 XOR 掩码，不捆绑固件字节。 |
| liveview-dual（直方图 + 水平仪同屏） | 已完成 | 两个原生 DISP 门控窗口和 9 个可见性掩码。 |
| m900（M 档 900 秒长曝光） | 不支持（已对 Z7 禁用） | 初代 Z7 无原生 900 秒快门表；`0x11A3` 在 Z7 为 7 态界面属性，仅 Z30 支持。 |
| shutter-sound（自定义快门声音与菜单） | 已完成 | 已启用 `shutter-sound` 和 `full` preset，使用 Z7 静音摄影键 `0x0578`（PTP `0xD148`）。 |
| film-sim（实验性胶片模拟 Classic Chrome） | 实验性完成 | 替换 `Toy` 创意优化校准（第 19 组 / 创意第 11 项）的 9 个硬件渲染表指针，零代码钩子，含 `.cube` 拟合接口与 PC 预览脚本。 |
| full（Z7 组合预设） | 已完成 | 包含 `liveview-dual` 与 `shutter-sound`，输出完整 EG 模块（含 2 字节 CRC，不含实验性 `film-sim`）。 |

所有结果均未在真实相机上做物理验证。

## 输入指纹

`Z_7_0380.bin` 原始升级容器：

```text
size   34472614
sha256 07cf19513ada5b770caec4cfc3531a6734c48aede28dcec037f0f8374ef441a2
```

容器内提取的 `eg1610_038000.bi` 完整模块：

```text
size   33052090
sha256 7f59d8993080203a12692cf6927a0a8218786d3f72230c04174f1563c506a6f6
crc    crc_hqx == 0
```

QEMU 等研究工具需要的 MAIN payload 是完整模块去掉末尾 2 字节 CRC：

```text
size   33052088
sha256 e6df1764323fb1c287159dd3ce1c84ac93c72b96ba6eb09c070295c093fecbff
```

## Z7 平台参数

```text
BASE     0x10020000
CAPACITY 0x01FE0000
SCATTER  source=0x11E9C214 dest=0xA1800000 length=0x101200 entry=0x1002006C
```

`StockImage` 通过 `SCATTER` 把初始化数据虚拟地址映射回完整 EG 模块中的文件偏移。

Z7 的存储卡是 CFexpress/XQD，固件主卡路径同样使用 `A:\`；快门声音文件应放在
`A:\SHUTTER.WAV` 或 `A:\SHUTTER\1.WAV` .. `A:\SHUTTER\4.WAV`。

## liveview-dual 地址

| 项目 | Z30 C 1.20 | Z7 C 3.80 |
| --- | --- | --- |
| 原生门控函数 A | 0x1044FF70 | 0x103EBB6C |
| 原生门控函数 B | 0x1036E8B4 | 0x1036D58C |
| 快照全局指针 | 0xC2016A68 | 0xA201D4D0 |
| 状态偏移 | +0x196 | +0x18A |
| 直方图描述符 | 0xC1826714 | 0xA1827404 |
| 描述符绑定表项 | 0x1073F8AC | 0x1064D68C |
| 原始 9 个可见性掩码 | 0x444 x 9 | 0x444 x 6 + 0x440 x 3 |
| 补丁后掩码 | 0xCCC x 9 | 0xCCC x 6 + 0xCC0 x 3 |
| 视频快门校验窗口 1 | 0x1016E150 | 0x10150770 |
| 视频快门校验窗口 2 | 0x1016E09E | 0x101506A6 |

`gate_code()` 会按机型写入正确的状态偏移和快照指针；接受 2 或 3，其余值仍走原生拒绝路径。

## m900 说明（Z7 已禁用）

经对原厂 `Z_7_0380.bin` 深度反汇编确认：
- Z7 的 `0x11A3` 属性默认值为 `2` 且仅在界面渲染模块作为 `0..6` 的 7 态枚举使用，并非扩展长曝光开关；
- Z7 固件内不含 900 秒扩展快门速度表（初代 Z7 原厂最高 30 秒，不含 Z7 II / Z30 的 900 秒长曝光子系统）。

为避免误改无关界面属性，已从 Z7 的 `m900` 与 `full` 预设中移除该功能；Z30 C 1.20 保持不变。

## 构建

在项目根目录执行：

```powershell
# 只做同屏
python patch.py liveview-dual --source "Z_7_0380.bin" --output "output/EG16100380_liveview.BIN"

# 自定义快门声音
python patch.py shutter-sound --source "Z_7_0380.bin" --output "output/EG16100380_sound.BIN"

# 实验性胶片模拟（Classic Chrome，替换 Toy 槽位）
python patch.py film-sim --source "Z_7_0380.bin" --output "output/EG16100380_filmsim.BIN"

# 组合功能（同屏 + 自定义快门声音）
python patch.py full --source "Z_7_0380.bin" --output "output/EG16100380_full.BIN"
```

输出是完整 `eg1610_038000.bi` 模块（原厂 33,052,088 字节主体 + 尾部追加代码与数据 + 末尾 2 字节 CCITT CRC）。如果需要给 Z7 QEMU 使用，去掉输出文件末尾 2 字节即可：

```powershell
$bytes = [IO.File]::ReadAllBytes('output/EG16100380_full.BIN')
[IO.File]::WriteAllBytes('output/z7-main-payload.bin', $bytes[0..($bytes.Length - 3)])
```

## 验证

```powershell
python -m pytest -v
python tools/verify_liveview_gates.py --source "Z_7_0380.bin" --preset liveview-dual
python tools/verify_extended_features.py --source "Z_7_0380.bin"
python tools/preview_film_sim.py --source "Z_7_0380.bin" --verify-unicorn
```

集成测试会在本地存在 `Z_7_0380.bin` 时检查：

- 容器指纹和 MAIN 提取哈希（含外层容器 CRC 与全部 4 个子模块 CRC）；
- 完整模块 CRC、`CAPACITY` 32 MiB 上限边界与 `StockImage` 尾部边界防护；
- `liveview-dual`、`shutter-sound`、`full`、`film-sim` 均能重新构建且 CRC 为 0，且 `m900` 被明确拒绝；
- `liveview-dual` 掩码保留后 3 项 `0xCC0`，`shutter-sound` 的 `SETUP_OBJECT`（`0xA1837BEC`）、`AUDIO_BUSY_FLAG`（`0xA188D190`）、`CUSTOM_SOUND_ID`（`17`）和动态字符串槽（`120..145`）均符合 Z7 不变量；
- Report 中 model/firmware/preset 与输入/容器摘要正确。

verify_liveview_gates.py 使用 Unicorn 执行两个门控窗口的全部 256 个 DISP 值，验证原厂行为和补丁行为。
