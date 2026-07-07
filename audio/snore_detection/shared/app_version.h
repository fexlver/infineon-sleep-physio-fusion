/*
 * app_version.h
 *
 * 应用固件版本标识。
 *
 * 设计目标：
 * 1. 启动时通过串口打印，便于确认板子当前运行的是哪一次构建。
 * 2. 版本信息集中维护，避免散落在多个 core 的 main.c 中。
 * 3. APP_BUILD_TAG 每次需要肉眼区分新固件时手动更新。
 */

#ifndef APP_VERSION_H
#define APP_VERSION_H

#define APP_NAME                 "snore_detection"
#define APP_VERSION              "0.3.0"
#define APP_BUILD_TAG            "20260615_original_model_restored"

#define APP_COMPILER_DATE        __DATE__
#define APP_COMPILER_TIME        __TIME__

#endif /* APP_VERSION_H */
