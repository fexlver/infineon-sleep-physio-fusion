/*
 * board_config.h
 *
 * 雷达板运行配置模块。集中管理 Wi-Fi、云端 UDP 目标和状态导出，避免配置散落在宏里。
 */

#ifndef BOARD_CONFIG_H_
#define BOARD_CONFIG_H_

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define BOARD_CONFIG_SSID_MAX_LEN            (64u)
#define BOARD_CONFIG_PASSWORD_MAX_LEN        (64u)
#define BOARD_CONFIG_HOST_MAX_LEN            (96u)
#define BOARD_CONFIG_LAST_ERROR_MAX_LEN      (128u)

typedef struct
{
    char wifi_ssid[BOARD_CONFIG_SSID_MAX_LEN];
    char wifi_password[BOARD_CONFIG_PASSWORD_MAX_LEN];
    char backend_host[BOARD_CONFIG_HOST_MAX_LEN];
    uint16_t backend_port;
    uint16_t audio_service_port;
    uint16_t radar_udp_port;
    bool wifi_configured;
} board_runtime_config_t;

void board_config_init(void);
const board_runtime_config_t *board_config_get(void);
const char *board_config_wifi_ssid(void);
const char *board_config_wifi_password(void);
const char *board_config_backend_host(void);
uint16_t board_config_backend_port(void);
uint16_t board_config_audio_service_port(void);
uint16_t board_config_radar_udp_port(void);
uint32_t board_config_radar_target_ip(void);
bool board_config_wifi_configured(void);

bool board_config_apply(const board_runtime_config_t *pending, char *error, size_t error_len);
bool board_config_apply_json(const char *json_text, char *error, size_t error_len);
void board_config_set_last_error(const char *error);
const char *board_config_last_error(void);
void board_config_build_status_json(char *buffer, size_t buffer_len);

#endif /* BOARD_CONFIG_H_ */
