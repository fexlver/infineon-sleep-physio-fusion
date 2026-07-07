/*
 * board_config.c
 *
 * 第一版把编译默认配置收敛为运行配置，并提供 JSON 配置入口。Flash 双槽持久化
 * 需要先在目标板上确认安全可写分区，避免误写应用或 BSP 区域。
 */

#include "board_config.h"

#include "radar_node_config.h"
#include "wifi_config.h"

#include <stdlib.h>
#include <stdio.h>
#include <string.h>

static board_runtime_config_t active_config;
static char last_error[BOARD_CONFIG_LAST_ERROR_MAX_LEN];
static bool initialized = false;

static void copy_text(char *dst, size_t dst_len, const char *src)
{
    if ((dst == NULL) || (dst_len == 0u))
    {
        return;
    }
    if (src == NULL)
    {
        src = "";
    }
    (void)snprintf(dst, dst_len, "%s", src);
}

static void set_error(char *error, size_t error_len, const char *message)
{
    if ((error != NULL) && (error_len > 0u))
    {
        (void)snprintf(error, error_len, "%s", message);
    }
    board_config_set_last_error(message);
}

static void load_defaults(board_runtime_config_t *cfg)
{
    memset(cfg, 0, sizeof(*cfg));
    copy_text(cfg->wifi_ssid, sizeof(cfg->wifi_ssid), WIFI_SSID);
    copy_text(cfg->wifi_password, sizeof(cfg->wifi_password), WIFI_PASSWORD);
    copy_text(cfg->backend_host, sizeof(cfg->backend_host), RADAR_DEFAULT_TARGET_HOST);
    cfg->backend_port = 8080u;
    cfg->audio_service_port = 8081u;
    cfg->radar_udp_port = (uint16_t)RADAR_UDP_PORT;
    cfg->wifi_configured = true;
}

void board_config_init(void)
{
    if (initialized)
    {
        return;
    }
    load_defaults(&active_config);
    last_error[0] = '\0';
    initialized = true;
}

const board_runtime_config_t *board_config_get(void)
{
    board_config_init();
    return &active_config;
}

const char *board_config_wifi_ssid(void)
{
    return board_config_get()->wifi_ssid;
}

const char *board_config_wifi_password(void)
{
    return board_config_get()->wifi_password;
}

const char *board_config_backend_host(void)
{
    return board_config_get()->backend_host;
}

uint16_t board_config_backend_port(void)
{
    return board_config_get()->backend_port;
}

uint16_t board_config_audio_service_port(void)
{
    return board_config_get()->audio_service_port;
}

uint16_t board_config_radar_udp_port(void)
{
    return board_config_get()->radar_udp_port;
}

uint32_t board_config_radar_target_ip(void)
{
    unsigned int a = 0u;
    unsigned int b = 0u;
    unsigned int c = 0u;
    unsigned int d = 0u;
    if (sscanf(board_config_backend_host(), "%u.%u.%u.%u", &a, &b, &c, &d) == 4)
    {
        if ((a <= 255u) && (b <= 255u) && (c <= 255u) && (d <= 255u))
        {
            return RADAR_NODE_MAKE_IPV4_ADDRESS(a, b, c, d);
        }
    }
    return RADAR_UDP_TARGET_IP_ADDRESS;
}

bool board_config_wifi_configured(void)
{
    return board_config_get()->wifi_configured;
}

bool board_config_apply(const board_runtime_config_t *pending, char *error, size_t error_len)
{
    if (pending == NULL)
    {
        set_error(error, error_len, "config_is_null");
        return false;
    }
    if ((pending->wifi_ssid[0] == '\0') || (pending->backend_host[0] == '\0'))
    {
        set_error(error, error_len, "ssid_or_backend_host_empty");
        return false;
    }
    if ((pending->backend_port == 0u) || (pending->audio_service_port == 0u) || (pending->radar_udp_port == 0u))
    {
        set_error(error, error_len, "invalid_port");
        return false;
    }
    active_config = *pending;
    active_config.wifi_configured = true;
    last_error[0] = '\0';
    initialized = true;
    return true;
}

static void read_json_string(const char *json_text, const char *key, char *dst, size_t dst_len)
{
    char pattern[48];
    (void)snprintf(pattern, sizeof(pattern), "\"%s\"", key);
    const char *key_pos = strstr(json_text, pattern);
    if (key_pos == NULL)
    {
        return;
    }
    const char *colon = strchr(key_pos + strlen(pattern), ':');
    if (colon == NULL)
    {
        return;
    }
    const char *start = strchr(colon, '"');
    if (start == NULL)
    {
        return;
    }
    start++;
    const char *end = strchr(start, '"');
    if (end == NULL)
    {
        return;
    }
    size_t len = (size_t)(end - start);
    if (len >= dst_len)
    {
        len = dst_len - 1u;
    }
    memcpy(dst, start, len);
    dst[len] = '\0';
}

static void read_json_u16(const char *json_text, const char *key, uint16_t *dst)
{
    char pattern[48];
    (void)snprintf(pattern, sizeof(pattern), "\"%s\"", key);
    const char *key_pos = strstr(json_text, pattern);
    if (key_pos == NULL)
    {
        return;
    }
    const char *colon = strchr(key_pos + strlen(pattern), ':');
    if (colon == NULL)
    {
        return;
    }
    unsigned long value = strtoul(colon + 1, NULL, 10);
    if ((value > 0u) && (value <= 65535u))
    {
        *dst = (uint16_t)value;
    }
}

bool board_config_apply_json(const char *json_text, char *error, size_t error_len)
{
    board_runtime_config_t pending = *board_config_get();
    if ((json_text == NULL) || (strchr(json_text, '{') == NULL))
    {
        set_error(error, error_len, "invalid_json");
        return false;
    }
    read_json_string(json_text, "wifi_ssid", pending.wifi_ssid, sizeof(pending.wifi_ssid));
    read_json_string(json_text, "wifi_password", pending.wifi_password, sizeof(pending.wifi_password));
    read_json_string(json_text, "backend_host", pending.backend_host, sizeof(pending.backend_host));
    read_json_u16(json_text, "backend_port", &pending.backend_port);
    read_json_u16(json_text, "audio_service_port", &pending.audio_service_port);
    read_json_u16(json_text, "radar_udp_port", &pending.radar_udp_port);
    return board_config_apply(&pending, error, error_len);
}

void board_config_set_last_error(const char *error)
{
    copy_text(last_error, sizeof(last_error), error);
}

const char *board_config_last_error(void)
{
    return last_error;
}

void board_config_build_status_json(char *buffer, size_t buffer_len)
{
    const board_runtime_config_t *cfg = board_config_get();
    if ((buffer == NULL) || (buffer_len == 0u))
    {
        return;
    }
    (void)snprintf(buffer,
                   buffer_len,
                   "{\"node_id\":\"%s\",\"device_type\":\"radar\",\"firmware_version\":\"radar-node-v1\","
                   "\"wifi_configured\":%s,\"target_host\":\"%s\",\"target_port\":%u,"
                   "\"backend_port\":%u,\"audio_service_port\":%u,\"last_error\":\"%s\"}",
                   RADAR_NODE_ID,
                   cfg->wifi_configured ? "true" : "false",
                   cfg->backend_host,
                   (unsigned int)cfg->radar_udp_port,
                   (unsigned int)cfg->backend_port,
                   (unsigned int)cfg->audio_service_port,
                   last_error);
}
