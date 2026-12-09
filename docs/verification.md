# Z7 离线验证

## 单元测试

在项目根目录执行，无需原厂固件（本地若存在 `Z_7_0380.bin` 会一并执行 Z7 集成与不变量测试）：

```powershell
python -m pytest -v
# 或使用标准库 unittest：
$env:PYTHONPATH = (Join-Path (Get-Location) 'src')
python -m unittest discover -s tests -v
```

覆盖输入身份、容器与模块 CRC、补丁边界与重叠、原字节校验、追加对齐、含 CRC 容量检查、Thumb 指令生成与汇编护栏、
Z7 容器识别、Z7 MAIN 提取、Z7 各 preset 构建、关键地址/槽位不变量以及 CLI 报告校验。

## Z7 原厂指令执行检查

准备匹配的 Z7 C 3.80 原版固件并安装可选依赖：

```powershell
python -m pip install '.[sound,verify]'
python tools/verify_liveview_gates.py --source "Z_7_0380.bin" --preset full
python tools/verify_extended_features.py --source "Z_7_0380.bin"
python tools/preview_film_sim.py --source "Z_7_0380.bin" --verify-unicorn
```

工具使用 Unicorn 执行选定的 ARM Thumb 指令路径，输出 JSON 结果；`passed: true`
表示相应断言通过。

| 检查器 | 覆盖内容 | 限制 |
| --- | --- | --- |
| `verify_liveview_gates.py` | 两个原厂与补丁 DISP 判断窗口、256 种值、续接地址、栈及保存寄存器（自动识别 Z7/Z30） | 使用合成 RAM，在原厂后续绘制服务前停止 |
| `verify_extended_features.py` | Z7 的 WAV `validate` / `convert` 校验与全链路 21 个声音函数 / 6 处钩子仿真（含原生 `sound_id` 范围检查、`AUDIO_BUSY_FLAG`、连拍打断、第 411 页设置菜单、槽位隔离、`open` 清错与 `action` 全分支；Z30 包含 `m900` 与 WAV） | 使用合成 RAM 与桩函数，不覆盖真实扬声器或文件系统 |
| `preview_film_sim.py --verify-unicorn` | 执行 Z7 原生 `get_pc_tables`（`0x10194038`）全部 28 个优化校准槽位，核对仅 `Toy`（第 19 组）9 个指针重定向、其余 27 槽逐字节不变 | 不验证真机图像信号处理器实际出图观感 |
| `tests/test_z7_integration.py` | 容器 SHA-256、MAIN payload 哈希、完整 EG CRC、Z7 `liveview-dual`/`shutter-sound`/`full`/`film-sim` 构建、`m900` 拒绝、S 曲线正斜率与 `.cube` 恒等表三线性拟合、32 MiB 容量护栏、设置页/忙碌标志/声音槽/动态槽不变量及 `prepare_wav.py` 异常处理 | 需要本地存在 `Z_7_0380.bin`；不执行相机硬件 |

构建器还核对匹配固件、修改前字节、窗口重叠、含 CRC 容量、CRC 和视频快门原厂窗口。JSON
构建报告记录解包模块摘要（`source_sha256`）、容器摘要（`container_sha256`）、补丁 offset 和输出摘要。

## 未覆盖范围

这些检查不验证完整启动、刷写、屏幕像素、触摸、扬声器或传感器真实曝光。Z7 的
CMOS/ISP 图像管线、CFexpress/XQD 实际文件读取、机械/电子快门切换和扬声器播放
都需要独立验证，不能由离线结果推出。
