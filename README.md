# Z7 Firmware Extensions

面向 Nikon Z7 C 3.80 的固件功能扩展与 patch 工具。项目最初以 Z30 C 1.20 为基础，
现已完成 Z7 C 3.80 的移植，并保留 Z30 支持。

## 功能

- **直方图＋水平仪同屏**：扩展 DISP 可见性判断，保留原厂模式条件和显示顺序。
- **自定义电子快门声音**：从 CFexpress/XQD 卡读取 WAV；提供声音开关、文件选择、预听和重新加载。选择页以 `*` 标记当前选项，按一次 OK 应用。
- **实验性胶片模拟（`film-sim`，仅 Z7 C 3.80）**：以零代码钩子方式替换 `Toy` 创意优化校准槽位的 4,760 字节硬件渲染参数块（内置 Classic Chrome 配方，支持 `.cube` 三维色彩查找表拟合接口与离线 PC 预览 `tools/preview_film_sim.py`）。
- **M 档 900 秒曝光（仅 Z30 C 1.20）**：启用 Z30 固件已有的长曝光路径；初代 Z7 C 3.80 固件不含原生 900 秒快门表，已对 Z7 禁用。

Z7 C 3.80 为当前主要目标。固件修改属于实验性质；离线检查的覆盖范围见
[验证说明](docs/verification.md)，不能保证所有相机行为。

## 使用

第一次使用请看[简单 patch 指引](PATCH_GUIDE.md)。需要 Python 3.10+、完整项目源码和
未经修改的 `Z_7_0380.bin`。

```powershell
python -m pip install '.[sound]'
New-Item -ItemType Directory -Force output | Out-Null
python patch.py full --source "Z_7_0380.bin" --output "output/EG16100380.BIN"
```

程序先检查原始包的 SHA-256，再解包并核对 `eg1610_038000.bi` 模块。随后按 offset
检查并替换原字节、追加功能代码、重建 CRC，输出完整 EG 模块和 JSON 构建报告。
原始文件不会修改，已有输出不会覆盖。

Z7 的默认 `full` 预设包含同屏和自定义声音，也可通过 `liveview-dual`、`shutter-sound` 或实验性 `film-sim` 单独构建（`m900` 仅支持 Z30）。安装依赖后也可直接运行 `z7-extensions` / `z30-extensions` 命令；运行 `tools/preview_film_sim.py` 生成图像对比预览需安装 `python -m pip install '.[preview]'`。具体输入哈希和实现方式见
[构建说明](docs/build.md)。

> **重要提示**：生成的是解密解包后的独立 `eg1610_038000.bi` 模块（原厂主体 + 尾部追加代码/数据 + 末尾 2 字节 CRC），**并非**尼康官方菜单识别的外层加密升级包 `Z_7_0380.bin`，**切勿直接复制到存储卡尝试通过相机原厂固件升级菜单刷入**。若需要给 Z7 QEMU
使用，去掉输出文件的最后 2 字节（即 `output[:-2]`）作为 MAIN payload，不要截断为原厂长度。

## 自定义声音

设置菜单中的 `Shutter sound` 提供开关和声音文件选择。Z7 使用 CFexpress/XQD
主卡，固件路径为 `A:\SHUTTER.WAV`，以及 `A:\SHUTTER\1.WAV` 至
`A:\SHUTTER\4.WAV`。声音格式为 8000 Hz、单声道、16 位 PCM，最长 1.08 秒，
详见[声音说明](docs/shutter-sound.md)。

**注意：未在 `Sound file` 选择其他文件前直接开启开关时，会默认加载卡根目录的 `SHUTTER.WAV`；若先在 `Sound file` 中选中并成功加载 `SHUTTER/1.WAV` 至 `4.WAV` 之一，即使根目录无 `SHUTTER.WAV` 也可正常启用。**

转换短 PCM WAV 或生成内置合成示例：

```powershell
python tools/prepare_wav.py input.wav SHUTTER.WAV
python tools/prepare_wav.py --example 1 SHUTTER.WAV
```

转换器使用线性插值；高采样率音频可先用带抗混叠滤波的重采样器处理。仓库不附第三方
音频，可通过 `--example 1..4`（或脚本中的 `example(slot)`）生成合成示例。

## Z30 C 1.20 支持

Z30 代码路径与平台映射仍然保留。Z30 使用 SD 卡，输入为 `Z_30_0120.bin`：

```powershell
python patch.py full --source "Z_30_0120.bin" --output "output/EG209020.BIN"
```

Z30 详见[Z30 原始说明](docs/z30-support.md)。

## 文档与许可

- [简单 patch 指引](PATCH_GUIDE.md)
- [构建说明](docs/build.md)
- [Z7 移植说明](docs/z7-port.md)
- [Z7 与 Z30 差异审计](docs/z7-differences.md)
- [声音菜单与文件格式](docs/shutter-sound.md)
- [离线验证方法与限制](docs/verification.md)
- [许可证范围与第三方说明](THIRD_PARTY_NOTICES.md)

除声音实现的八个文件（Z30 与 Z7 各四个，见 `THIRD_PARTY_NOTICES.md`）外，本项目原创代码与文档采用 [MIT](LICENSE)。声音实现采用
[Wonder Lantern Community License](licenses/Wonder-Lantern.txt)，包含免费分发等
条件；使用或分发组合代码时须同时遵守相应条款。

本项目与 Nikon、Wonder-Lantern 无隶属关系。许可证不授予 Nikon 固件、原厂资源或
商标的权利。
