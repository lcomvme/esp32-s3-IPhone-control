# 依赖来源

- [NumPy](https://numpy.org/) 用于图像像素比较，采用 BSD 3-Clause 许可证。
- [Arduino ESP32](https://github.com/espressif/arduino-esp32) 和其随附的 ESP-IDF/NimBLE 用于固件构建，具体许可见各自源码和发布包。
- [UxPlay Windows](https://github.com/leapbtw/uxplay-windows) 提供可选的 Windows AirPlay 接收端，请从上游获取并遵循其许可。

本仓库中的 Windows OCR 使用操作系统提供的 API。开发过程中参考过 [VersaiOS](https://github.com/zhaodushabi1/VersaiOS) 的整体流程，本次整理上传的是本地控制模块与原生 NimBLE 固件源码。完整投屏软件、原始下载压缩包及编译缓存保留在各自来源。
