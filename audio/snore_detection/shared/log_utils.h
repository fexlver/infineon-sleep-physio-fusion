/*
 * log_utils.h
 *
 * 跨 CM55 / CM33_NS 复用的串口日志工具。
 *
 * 设计目标：
 * 1. 每条关键日志都带 t_ms，方便后续和雷达、PPG、环境传感器等模态对齐。
 * 2. 日志格式固定为 key=value，便于后续用脚本解析。
 * 3. 不依赖 FreeRTOS，CM55 裸循环和 CM33_NS RTOS 任务都能使用。
 */

#ifndef LOG_UTILS_H
#define LOG_UTILS_H

#include <stdint.h>

void log_event_print(const char *level,
                     const char *core,
                     const char *module,
                     const char *event,
                     uint64_t t_ms,
                     const char *fmt,
                     ...);

#define LOG_INFO(core, module, event, t_ms, fmt, ...) \
    log_event_print("INFO", core, module, event, t_ms, fmt, ##__VA_ARGS__)

#define LOG_WARN(core, module, event, t_ms, fmt, ...) \
    log_event_print("WARN", core, module, event, t_ms, fmt, ##__VA_ARGS__)

#define LOG_ERROR(core, module, event, t_ms, fmt, ...) \
    log_event_print("ERROR", core, module, event, t_ms, fmt, ##__VA_ARGS__)

#endif /* LOG_UTILS_H */
