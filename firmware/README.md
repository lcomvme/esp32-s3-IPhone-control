# ESP32-S3 蓝牙 HID 固件

`bridge/bridge.ino` 将 USB 串口命令转换为 iPhone 的蓝牙键盘和鼠标报告。蓝牙名称为 `S3-iPhone-Control`，串口参数为 115200、8N1，每条命令以换行结尾。

构建使用 Espressif Arduino-ESP32 **3.3.12** 自带的 ESP-IDF/NimBLE 接口。源码直接包含 `esp32-hal-alloc-ble-mem.h`，用于在 Arduino 启动时保留 BLE 内存。更换开发板包版本后需要重新验证这些底层接口。

在 Arduino IDE 的附加开发板管理器地址中加入 `https://espressif.github.io/arduino-esp32/package_esp32_index.json`，安装 **esp32 by Espressif Systems 3.3.12**，然后打开 `bridge/bridge.ino`。安装入口详见 [Espressif 官方说明](https://docs.espressif.com/projects/arduino-esp32/en/latest/installing.html)。

本项目使用的开发板设置如下。

| 设置 | 值 |
| --- | --- |
| Board | ESP32S3 Dev Module |
| USB CDC On Boot | Enabled |
| USB Mode | Hardware CDC and JTAG |
| Flash Size | 4 MB |
| Partition Scheme | Default 4MB with spiffs |
| PSRAM | Disabled |

这些设置通过 ESP32-S3 原生 USB 口接收控制命令。使用带多个 USB 接口的板子时，选择连接到芯片原生 USB 的接口。开发板的 Flash 容量和连接方式应与所选配置相符。

也可以安装 Arduino CLI，并在项目根目录执行以下 PowerShell 命令。`arduino-cli` 需要位于 PATH 中。

```powershell
arduino-cli core update-index --additional-urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli core install esp32:esp32@3.3.12 --additional-urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli compile --fqbn esp32:esp32:esp32s3:CDCOnBoot=cdc --output-dir ./build/firmware ./firmware/bridge
```

编译产物位于 `build/firmware`。上传前关闭占用该串口的控制程序或串口监视器，将下面的 `COM6` 替换为开发板实际端口，然后执行上传。

```powershell
arduino-cli upload --fqbn esp32:esp32:esp32s3:CDCOnBoot=cdc --port COM6 --input-dir ./build/firmware ./firmware/bridge
```

首次启动会将 NVS 中 `hidfix/version` 升级至 3，并清除旧的 `nimble_bond` 配对记录。固件根据芯片出厂 MAC 派生一个本地管理的蓝牙身份，随后启动广播。在 iPhone 蓝牙设置中连接 `S3-iPhone-Control`，并打开「设置 → 辅助功能 → 触控 → 辅助触控」。如果手机保留着此名称的旧配对记录，先忽略旧设备再配对。

串口日志中的 `READY_NATIVE_HID` 表示初始化完成，`ADVERTISING=0` 表示广播启动成功。`BLE_ENCRYPTED=1 status=0` 表示加密连接建立。发送 `S` 返回 `1` 表示当前已连接且加密，返回 `0` 表示连接尚未就绪。状态回复可用于等待前面的串口命令处理完成，鼠标实际落点仍需通过手机画面确认。

| 命令示例 | 操作 |
| --- | --- |
| `S` | 查询连接状态 |
| `M 10,-5` | 相对移动鼠标，右移、上移 |
| `C` / `R` | 单击左键 / 右键 |
| `D` / `U` | 按下 / 松开左键 |
| `T hello 123` | 输入 ASCII 字母、数字、空格、句点、逗号或连字符 |
| `K enter` / `K tab` | Enter / Tab |
| `K esc` / `K backspace` | Esc / Backspace |

文字单条保持在 253 个 ASCII 字符以内。中文输入需借助手机的拼音输入法，并根据画面选择候选词。鼠标使用相对坐标，iOS 的指针加速会改变移动距离，电脑端负责视觉校正。

本次源码整理未重新完成全新环境的固件编译和烧录验证。早期版本已在 ESP32-S3 与 iPhone 13 mini 上验证加密配对、键盘输入和鼠标移动。

固件调用 Arduino-ESP32、ESP-IDF 和 NimBLE 接口，依赖由 Espressif 开发板包提供。依赖来源及其许可证见项目根目录的 [THIRD_PARTY.md](../THIRD_PARTY.md)。
