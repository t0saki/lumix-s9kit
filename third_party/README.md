`s9_usb.py` 原样取自 https://github.com/wnanbei/lumix-s9 （提交 d5e7f210cecb13e6f39bbb7ca90f16b1e0d69b40，MIT，许可证见 LICENSE.wnanbei）。
这里只用它的 `probe` 和 `enable-console`，把相机 USB 临时切到串口模式。

`LICENSE.wlxz-v` 是 https://github.com/wlxz-v/lumix-s9-mod 的 MIT 许可证（Copyright (c) 2026 wlxz-v and contributors）。下面这些文件里有取自或改写自该项目的内容：

| 文件 | 取用的内容 | 作者 |
|---|---|---|
| `build/video.S`、`tests/test_video.py` | 陀螺仪记录程序：采样、片段命名、排队、JSONL 的算法 | @yshui1 |
| `build/video_profiles.json` | 6K 的读出时间、首帧提前量、防抖位置的偏移 | @yshui1 |
| `tools/measure_timing.py`、`tools/fix_jsonl.py` | 时间参数的测量方法，JSONL 的算法 | @yshui1 |
| `build/video60_words.py`、`build/video60_words.S` | 全画幅 3K 的数值（S7_3kog_2976） | @Roadless |

latent-venus 底座不在本仓库里，也没有取用它的代码。
