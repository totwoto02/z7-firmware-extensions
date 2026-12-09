# Z7 固件 patch 简单指引

目前主要支持 **Z7 原版 C 3.80 固件**。Z7 默认 `full` 预设加入直方图＋水平仪同屏和自定义快门声音；另提供实验性 `film-sim` 预设（Classic Chrome，替换 `Toy` 创意优化校准槽位）。M 档 900 秒曝光仅支持 Z30 C 1.20，初代 Z7 无原生 900 秒快门子系统。Z30 C 1.20 仍保留支持，见 [Z30 支持说明](docs/z30-support.md)。

## 1. 准备文件

安装 Python 3.10 或更新版本，下载并解压本项目的完整源码。

把原版固件 **Z_7_0380.bin** 放进项目文件夹，与 `patch.py` 放在一起。不要只下载
`patch.py`，项目中的 `src` 文件夹也需要保留。

## 2. 运行命令

在项目文件夹里打开 PowerShell，依次执行：

```powershell
python -m pip install '.[sound]'
New-Item -ItemType Directory -Force output | Out-Null
python patch.py full --source "Z_7_0380.bin" --output "output/EG16100380.BIN"
```

第一条命令安装依赖，只需首次执行。程序会自动检查原版固件的 SHA-256 并完成 patch，
原始文件不会被修改。

## 3. 找到生成的固件

看到 `Built` 和输出文件路径，就表示 patch 成功。

打开 `output` 文件夹：

- **EG16100380.BIN**：生成的自定义独立 EG 模块（已解密解包，**并非**尼康官方菜单识别的外层加密升级包 `Z_7_0380.bin`，**不能直接复制到存储卡通过原厂升级菜单刷入**）。
- **EG16100380.json**：构建报告信息，仅供核对哈希与补丁清单。

生成文件末尾带 2 字节 CRC。若需要给 Z7 QEMU 使用，去掉输出文件的最后 2 字节（即
`output[:-2]`）作为 MAIN payload，不要按原厂未打补丁长度截断。

## 常见问题

- **找不到 python**：确认已安装 Python。Windows 下也可以把命令里的 `python` 换成 `py`。
- **SHA-256 mismatch**：固件不匹配，请使用未经修改的原版 Z7 C 3.80。
- **Output or report already exists**：移走 output 中之前生成的 BIN 和 JSON，再运行；程序不会覆盖旧文件。

这是实验性固件修改，离线检查不保证所有相机行为。

## Z30 C 1.20

Z30 的支持说明与旧版命令已移到 [docs/z30-support.md](docs/z30-support.md)。
