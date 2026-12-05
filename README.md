# ESP32-S3 iPhone Control

通过 Windows 读取 iPhone 投屏画面，再用 ESP32-S3 模拟蓝牙鼠标和键盘操作手机。提供命令行和本地 stdio MCP 接口，可接入 MuseWork 等支持 MCP 的 AI 助手。

```text
AI 助手 ← 手机截图 / OCR 坐标 ← Windows AirPlay 接收端 ← iPhone
AI 助手 → 本地控制程序 → USB 串口 → ESP32-S3 → 蓝牙 HID → iPhone
```

## 当前功能

- 直接截取 `AirPlay Video Stream` 窗口，支持窗口被其他窗口覆盖。
- Windows 本地简体中文 OCR，返回文本框和坐标，可限定识别区域。
- 支持手机截图像素、0–1 和 0–1000 坐标，处理窗口边框及等比例黑边。
- 通过投屏确认鼠标位置，再进行移动修正和点击。
- MCP 返回内嵌手机图片，提供 `iphone_frame`、`iphone_find`、`iphone_move`、`iphone_click`。
- 命令行支持有限的 ASCII 文字和 Enter、Tab、Esc、Backspace。

## 环境

- Windows 10/11，Python 3.10 或更新版本。
- 已安装 Windows 简体中文 OCR 语言组件。
- ESP32-S3 开发板，通过 USB 串口连接电脑。
- iPhone 开启蓝牙与辅助触控，完成 `S3-iPhone-Control` 配对。
- AirPlay 接收端显示手机画面，窗口标题为 `AirPlay Video Stream`。
- 当前坐标和指针参数基于 iPhone 13 mini。更换手机或指针设置后需要重新验证。

投屏接收端可使用 [UxPlay Windows](https://github.com/leapbtw/uxplay-windows)。电脑可以使用网线，手机和电脑需要处于支持 AirPlay 发现与连接的同一局域网。接收端请按上游说明安装，本仓库提供控制代码。

## 安装

在 PowerShell 中进入项目目录，运行以下命令。串口按设备管理器实际显示填写。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Setup.ps1 -Port COM6
```

脚本创建 `.venv`、安装依赖，并生成当前电脑专用的 `muse-mcp.local.json`。固件安装参见 [固件说明](firmware/README.md)。

## MuseWork 接入

1. 打开「连接器」，选择「通过 JSON 导入 MCP」。
2. 导入安装脚本生成的 `muse-mcp.local.json`，为要使用的助理启用连接器。
3. 保持手机投屏和开发板连接，请助理先调用 `iphone_frame` 获取当前画面。

调用截图工具时，当前手机画面会交给所选 AI 助手处理。截图返回的 token 对应这一帧，移动或点击使用该 token 和同一图片中的坐标。操作后重新获取画面，可继续定位下一步。

调用顺序示例，token 使用工具实际返回的值。

```json
{"name":"iphone_frame","arguments":{}}
{"name":"iphone_find","arguments":{"token":"returned-token","label":"设置"}}
{"name":"iphone_click","arguments":{"token":"returned-token","space":"normalized","x":0.5,"y":0.4}}
```

`iphone_find` 可能返回多个匹配结果，请结合画面和区域确定目标。纯图标可以根据截图给出坐标。页面切换后应读取新画面。

## 命令行

命令行 `X/Y` 以完整投屏窗口的物理像素计，包括标题栏。MCP 坐标以返回的手机图片计。

```powershell
# 定位文字并获取匹配坐标
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Control-iPhone.ps1 -Label 设置 -FindOnly

# 移动到完整窗口中的指定坐标
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Control-iPhone.ps1 -X 250 -Y 500 -Port COM6

# 点击唯一匹配的文字
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Control-iPhone.ps1 -Label 设置 -Click -Port COM6
```

本地文字输入使用 HID 键码。中文字可通过手机输入法组合输入，输入法候选选择需要根据当前画面操作。MCP 当前提供截图、查字、鼠标移动和点击。

## 验证记录与限制

早期实机测试使用 iPhone 13 mini，五个移动目标的落点误差为投屏图片中的 0–2 像素，单次定位约 2.5–3.7 秒。一个相同目标的旧脚本用时约 16.1 秒，新方式约 2.5 秒。这些是该设备与当时设置下的记录。当前整理版本包含新增的 MCP 后台，需在自己的手机上验证端到端操作。

本地 OCR 常驻模式的历史测试中，全图识别约 29–56 毫秒，限定小区域约 4–10 毫秒。以上不包括 AI 模型推理、投屏传输和鼠标移动。

投屏延迟、断流、指针隐藏、页面动画和 iOS 的鼠标加速都会影响执行。定位依赖当前画面的指针检测，遇到无法确认的位置会返回错误。执行后请通过新截图确认实际界面结果。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## 文件

- `firmware/bridge/bridge.ino` 为 ESP32-S3 原生 NimBLE HID 固件。
- `PhoneControl/` 包含截图、OCR、坐标换算、串口、指针修正与 MCP 服务。
- `Read-iPhoneText.ps1` 调用 Windows OCR。
- `Setup.ps1` 创建 Python 环境和本机 MCP 配置。

第三方依赖与投屏软件保留其各自的许可证，详见 [依赖来源](THIRD_PARTY.md)。
