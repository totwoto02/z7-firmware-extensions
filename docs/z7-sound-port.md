# Z7 C 3.80 shutter-sound 逆向进展

本文记录 Z30 `shutter-sound` 功能向 Z7 C 3.80 移植时已经确认的地址、数据结构和事件映射。
当前已经注册为可用 preset；Z7 的音频 config 调用被内联在更大的函数中，因此使用 call-site
trampoline + tail custom config 方案。

## 已完成确认的 Z7 数据结构

```text
page table base      0xA1833548   (Z30 0xC1832D24)
page 1 root          0xA1833574
SETUP_OBJECT         0xA1837BEC   (page 411 / 0x19B; Z30 0xC1837160 为 page 397)
SETUP_META_SOURCE    0x11F10854   (运行时 0xA1874640; Z30 0x11FF71AC; row count 0x23 = 35)
last dispatch event  0x113D91E0   (Z30 source event map 0x1140ED20)
```

Z7 的 `SETUP_META_SOURCE` 结构：

```text
[0] 0x1002
[1] 0x11441728
[2] 0x11392B30
[3] 0x113A2ED0   controls table
[4] 0x113DE640   dispatch table
[5] 0x080023     low16 = 35 stock setup rows
[6] 0x1108
```

Z7 页面表布局与 Z30 一致：44 字节/页。`page 0` 是空闲状态锚点，`page 411`（`0x19B`，对象地址 `0xA1837BEC`，虚函数表 `0x1066D41C`）是 settings 设置页对象（`page 397` 仅 17 行且元数据不同，并非设置页）。

## 确认的 hook 站点

| 功能 | Z30 | Z7 | 备注 |
| --- | --- | --- | --- |
| row | 0x1045E33C | 0x1040389A | 函数入口 |
| getter | 0x104571FE | 0x103FCCC2 | 由 Z7 函数 0x103FCCB4 + 0xE 对齐 |
| shot | 0x10072598 | 0x10072728 | 8 字节窗口，continuation 0x10072731 |
| data | 0x1006BE90 | 0x1006BFE6 | 10 字节窗口，r5 原值 0xA188D190，continuation 0x1006BFF1 |
| config parser | 0x1006B5F4 | 0x1006B794 | Z7 config 逻辑被内联，调用点在 0x1006BD54，尾调用 trampoline 位于 0x1002D804 |
| route | 0x103CE804 | 0x1048B3FA | 12 字节窗口，重放 `movw r9,#0x3a0`，continuation 0x1048B407，激活目标 0x3A0 |

## 确认的 native / UI 函数映射

| Z30 | Z7 |
| --- | --- |
| 0x1006B5F4 | 0x1006B794 |
| 0x1006B7B2 | 0x1006B94A |
| 0x100725A1 | 0x10072731 |
| 0x10096CA0 | 0x100A2D78 |
| 0x101993DE | 0x1016FEF2 |
| 0x10199BDC | 0x10170A1C |
| 0x10199C40 | 0x10170A80 |
| 0x101DB84F | 0x101BFA29 |
| 0x101DBA7C | 0x101BFC1C |
| 0x10211F4C | 0x1016FE38 |
| 0x10211F5E | 0x1016FE4A |
| 0x102C89EE | 0x1027BFCC |
| 0x1033829E | 0x102D8562 |
| 0x103382A2 | 0x102D8566 |
| 0x1033832E | 0x102D85F2 |
| 0x10338414 | 0x102D86D8 |
| 0x10454210 | 0x103FAEBE |
| 0x104546C6 | 0x103FB344 |
| 0x10453AC3 | 0x103FA771 |
| 0x10453FAC | 0x103FAC5A |
| 0x10454EFE | 0x103FBB5C |
| 0x1045720B | 0x103FCCCF |
| 0x1045745E | 0x103FCF0E |
| 0x104574A8 | 0x103FCF5C |
| 0x1045D54C | 0x10402BC2 |
| 0x1045F732 | 0x10404C42 |
| 0x1045FDA1 | 0x1040525F |

## 确认的全局指针

| Z30 | Z7 | 用途 |
| --- | --- | --- |
| 0xC21C0E28 | 0xA21AB994 | 音频选择状态（活动任务记录） |
| 0xC1885A50 | 0xA188D190 | 音频播放状态标志（0 空闲 / 1 播放 / 2 停止；`0xA188D1A0` 为声音表第 0 项，常驻 `0x02`） |
| 0xC2006594 | 0xA200DA5C | UI page/value 表 |
| 0xC1832D24 | 0xA1833548 | page table / state anchor |

## Z7 事件映射

Z7 最后一行 settings 的 dispatch event map 位于 0x113D91E0，前 55 条记录是一张完整的
event map。Z7 的导航回调集合为：

```text
0x10404F8B, 0x10404F8D, 0x10404FB3, 0x10404F6F,
0x10404F7B, 0x10404F87, 0x10404FEF
```

与 Z30 `0x104D0A47` 对应的 Z7 回调是 0x104C8BF7；在 Z7 event map 中它对应事件：

```text
0x239, 0x23E, 0x252, 0x25F
```

因此 Z7 的 activation events 应为上述四个，neutral destination 使用 0x3A0/0x3A1
（对应 Z30 的 0x3BB/0x3BC）。

## 实现要点

1. Z7 专用 `sound_layout_z7` 定义：
   - 3 个由 `getter` 钩子拦截的私有虚拟页索引 `0x1C5A..0x1C5C`（原厂 type-2 页表仅包含 `0..0x39F` 共 928 项，不触碰原厂页表）；
   - 空闲 control ids（构建时全表扫描防冲突）与空闲动态字符串槽 `120..145`（避开原厂 `0x10391D7E` 占用的 40 号槽）；
   - 自定义音频槽编号 `17`（Z7 声音表仅 `0..17` 共 18 项，原生范围检查 `0x100A2C04` 拒绝 `>= 18`）。
2. 复用 Z30 `sound_audio.py` 的算法，替换 Z7 native 地址和全局指针；data hook 直接 patch
   `0x1006BFE6` 入口，fallback 到 `0x1006BFF1`（对应 `adds r5, #0x10`）。
3. config hook 不能直接 patch `0x1006B794` 入口，因为自定义 config 代码仍需调用原 parser。
   做法是把 `0x1006BD54` 的 `bl 0x1006B794` 改为指向 `0x1002D804`（MMU 页表 `0x10030000` 对齐前的无引用全零空洞）的近距离 trampoline，再跳到 tail 中的
   custom config；原 parser 保持可调用。
4. `sound_ui_z7.py` 替换 activation events `0x239`/`0x23E`/`0x252`/`0x25F`、目标 `0x3A0`、音频忙碌标志 `0xA188D190`、动态字符串槽 `120..145`，
   并将 header object id 设为 Z7 叶子页 `0x2A` 的原厂值 `0x203`。
5. 离线验证覆盖：
   - 单元测试与 Z7 集成/不变量测试（`python -m pytest -v`）；
   - Unicorn 验证 `liveview-dual` 门控、Z7 WAV `validate`/`convert` 与全链路 21 个声音函数 / 6 处钩子（含 `action` 全分支、数据缓存清理、原子状态机与第 411 页设置菜单，见 `tools/verify_liveview_gates.py`、`tools/verify_extended_features.py`）。


## 已实现

Z7 `shutter-sound` 已经可以使用：

```powershell
python patch.py shutter-sound --source "Z_7_0380.bin" --output "output/EG16100380_sound.BIN"
python patch.py full --source "Z_7_0380.bin" --output "output/EG16100380_full.BIN"
```

实现内容包括：

- Z7 使用 CFexpress/XQD 卡，卡内路径仍为 `A:\SHUTTER.WAV` / `A:\SHUTTER\N.WAV`；
- 使用 Z7 的最后一行 settings event map 生成 entry/owned event map；
- 动态检查 control ID 冲突，并使用空闲高段 ID；
- data hook 适配 Z7 的 10 字节入口窗口；
- config 调用点 0x1006BD54 通过 code cave trampoline 跳到 tail 中的 custom config；
- route hook 适配 Z7 的 12 字节入口窗口和 0x3A0 destination；
- `validate` / `convert` 及全部 21 个声音函数 / 6 处钩子已用 Unicorn 做离线执行验证（含连拍取消、数据缓存清理、`open` 清错与 `action` 全分支）。

仍未完成真实相机上的菜单显示、扬声器播放和 CFexpress/XQD 文件读取物理验证。
