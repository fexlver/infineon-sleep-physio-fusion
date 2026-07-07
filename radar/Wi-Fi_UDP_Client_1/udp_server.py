#!/usr/bin/env python3
"""兼容入口。

旧版文件名来自 Infineon UDP LED 示例。当前工程已经改为雷达节点，
实际云端接收逻辑在 cloud_radar_collector.py 中。
"""

from cloud_radar_collector import main


if __name__ == "__main__":
    main()
