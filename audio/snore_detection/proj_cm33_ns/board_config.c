/*
 * board_config.c
 *
 * 当前实现先把编译默认值统一收敛到运行配置结构中。Flash 双槽持久化需要绑定
 * 具体安全/非安全 Flash 分区后再启用，避免误写应用镜像区域。
 */

#include "board_config.h"

#include "cJSON.h"
#include "secure_http_client.h"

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
    copy_text(cfg->backend_host, sizeof(cfg->backend_host), HTTP_SERVER_HOST);
    cfg->backend_port = (uint16_t)HTTP_PORT;
    cfg->audio_service_port = 8081u;
    cfg->radar_udp_port = 9988u;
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

static void read_json_string(cJSON *root, const char *key, char *dst, size_t dst_len)
{
    cJSON *item = cJSON_GetObjectItemCaseSensitive(root, key);
    if (cJSON_IsString(item) && (item->valuestring != NULL))
    {
        copy_text(dst, dst_len, item->valuestring);
    }
}

static void read_json_u16(cJSON *root, const char *key, uint16_t *dst)
{
    cJSON *item = cJSON_GetObjectItemCaseSensitive(root, key);
    if (cJSON_IsNumber(item) && (item->valuedouble > 0.0) && (item->valuedouble <= 65535.0))
    {
        *dst = (uint16_t)item->valuedouble;
    }
}

bool board_config_apply_json(const char *json_text, char *error, size_t error_len)
{
    board_runtime_config_t pending = *board_config_get();
    cJSON *root = cJSON_Parse(json_text);
    if (root == NULL)
    {
        set_error(error, error_len, "invalid_json");
        return false;
    }

    read_json_string(root, "wifi_ssid", pending.wifi_ssid, sizeof(pending.wifi_ssid));
    read_json_string(root, "wifi_password", pending.wifi_password, sizeof(pending.wifi_password));
    read_json_string(root, "backend_host", pending.backend_host, sizeof(pending.backend_host));
    read_json_u16(root, "backend_port", &pending.backend_port);
    read_json_u16(root, "audio_service_port", &pending.audio_service_port);
    read_json_u16(root, "radar_udp_port", &pending.radar_udp_port);
    cJSON_Delete(root);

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
                   "{\"node_id\":\"%s\",\"device_type\":\"%s\",\"firmware_version\":\"%s\","
                   "\"wifi_configured\":%s,\"target_host\":\"%s\",\"target_port\":%u,"
                   "\"audio_service_port\":%u,\"radar_udp_port\":%u,\"last_error\":\"%s\"}",
                   BOARD_CONFIG_NODE_ID,
                   BOARD_CONFIG_DEVICE_TYPE,
                   BOARD_CONFIG_FIRMWARE_VERSION,
                   cfg->wifi_configured ? "true" : "false",
                   cfg->backend_host,
                   (unsigned int)cfg->backend_port,
                   (unsigned int)cfg->audio_service_port,
                   (unsigned int)cfg->radar_udp_port,
                   last_error);
}
