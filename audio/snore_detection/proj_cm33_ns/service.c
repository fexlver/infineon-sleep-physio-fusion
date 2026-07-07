/*
 * service.c
 *
 * CM33_NS 侧服务逻辑。
 *
 * 职责：
 * 1. 周期性扫描共享事件池中是否有 READY 的 10 秒音频事件。
 * 2. 找到事件后把 slot 标记为 UPLOADING，防止重复上传。
 * 3. 使用 HTTP POST 上传原始 PCM 数据。
 * 4. 上传成功释放 slot；上传失败恢复 READY，等待下次重试。
 *
 * 注意：
 * 这里上传的是原始 pcm_s16le 数据，不是 JSON，也不是 WAV。
 * metadata 放在 URL query 参数里，服务端需要用这些参数解释 body。
 */

#include "service.h"

#include "board_config.h"
#include "cJSON.h"
#include "cy_http_client_api.h"
#include "cy_rtc.h"
#include "FreeRTOS.h"
#include "log_utils.h"
#include "secure_http_client.h"
#include "shared_memory.h"
#include "task.h"
#include "time_utils.h"

#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define SNORE_AUDIO_UPLOAD_PATH "/api/audio/events"
#define SNORE_AUDIO_NODE_ID     BOARD_CONFIG_NODE_ID
#define AUDIO_CONTENT_TYPE      "application/octet-stream"
#define SNORE_AUDIO_MAX_UPLOAD_ATTEMPTS (5U)
#define DEVICE_HEARTBEAT_PATH   "/api/devices/heartbeat"
#define DEVICE_HEARTBEAT_INTERVAL_MS (60000UL)
#define DEVICE_FIRMWARE_VERSION BOARD_CONFIG_FIRMWARE_VERSION

static uint64_t cm33_log_time_ms(void);
static void send_device_heartbeat_if_due(void);
static bool send_device_heartbeat(bool force);
static bool upload_audio_event(uint32_t slot_id, shared_audio_event_slot_t *slot);
static bool build_audio_upload_path(char *path,
                                    size_t path_len,
                                    uint32_t slot_id,
                                    const shared_audio_event_slot_t *slot);
static uint64_t last_device_heartbeat_ms = 0U;

static uint64_t cm33_log_time_ms(void)
{
    return (uint64_t)xTaskGetTickCount() * (uint64_t)portTICK_PERIOD_MS;
}

void send_hachimitsu_log()
{
    uint32_t slot_id = 0;
    shared_audio_event_slot_t *slot = NULL;

    /*
     * 当前 secure_http_client.c 中的 HTTPS task 每 50ms 调用一次本函数。
     * 如果没有 READY slot，直接返回，不阻塞网络任务。
     */
    send_device_heartbeat_if_due();

    if (!shared_audio_acquire_ready_slot(&slot_id, &slot))
    {
        return;
    }

    if (upload_audio_event(slot_id, slot))
    {
        /* 上传成功后清空 slot，CM55 可以复用它录制新事件。 */
        shared_audio_mark_uploaded(slot_id);
    }
    else if ((slot != NULL) &&
             (slot->meta.upload_attempts >= SNORE_AUDIO_MAX_UPLOAD_ATTEMPTS))
    {
        /*
         * 长时间采集优先保证系统继续运行。
         * 同一事件连续上传失败太多次时丢弃该 slot，避免 3 个 slot 被失败事件永久占满。
         */
        LOG_WARN("CM33_NS", "UPLOAD", "UPLOAD_DROP", cm33_log_time_ms(),
                 "event_id=%lu slot=%lu attempts=%lu reason=max_upload_attempts release_slot=1",
                 (unsigned long)slot->meta.event_id,
                 (unsigned long)slot_id,
                 (unsigned long)slot->meta.upload_attempts);
        shared_audio_discard_slot(slot_id);
    }
    else
    {
        /* 上传失败不能丢数据，恢复 READY，下轮继续重试。 */
        shared_audio_mark_upload_failed(slot_id);
    }
}

static void send_device_heartbeat_if_due(void)
{
    (void)send_device_heartbeat(false);
}

bool service_send_device_heartbeat_now(void)
{
    return send_device_heartbeat(true);
}

static bool send_device_heartbeat(bool force)
{
    uint64_t now_ms = cm33_log_time_ms();
    if ((!force) &&
        (last_device_heartbeat_ms != 0U) &&
        ((now_ms - last_device_heartbeat_ms) < DEVICE_HEARTBEAT_INTERVAL_MS))
    {
        return true;
    }

    char payload[256];
    cy_http_client_response_t resp;
    memset(&resp, 0, sizeof(resp));

    int written = snprintf(payload,
                           sizeof(payload),
                           "{\"node_id\":\"%s\",\"device_type\":\"audio\","
                           "\"firmware_version\":\"%s\",\"uptime_ms\":%lu,"
                           "\"target_host\":\"%s\",\"target_port\":%lu,"
                           "\"last_error\":\"%s\"}",
                           SNORE_AUDIO_NODE_ID,
                           DEVICE_FIRMWARE_VERSION,
                           (unsigned long)(now_ms & 0xFFFFFFFFUL),
                           board_config_backend_host(),
                           (unsigned long)board_config_backend_port(),
                           board_config_last_error());
    if ((written <= 0) || ((size_t)written >= sizeof(payload)))
    {
        LOG_ERROR("CM33_NS", "HEARTBEAT", "PAYLOAD_TOO_LONG", now_ms,
                  "buffer_bytes=%lu", (unsigned long)sizeof(payload));
        last_device_heartbeat_ms = now_ms;
        return false;
    }

    cy_rslt_t result = fetch_https_client_binary_method(CY_HTTP_CLIENT_METHOD_POST,
                                                        DEVICE_HEARTBEAT_PATH,
                                                        (const uint8_t *)payload,
                                                        (uint32_t)strlen(payload),
                                                        "application/json",
                                                        &resp);
    if ((result == CY_RSLT_SUCCESS) &&
        (resp.status_code >= 200U) &&
        (resp.status_code < 300U))
    {
        LOG_INFO("CM33_NS", "HEARTBEAT", "HEARTBEAT_OK", now_ms,
                 "status=%u", (unsigned int)resp.status_code);
        last_device_heartbeat_ms = now_ms;
        return true;
    }
    else
    {
        LOG_WARN("CM33_NS", "HEARTBEAT", "HEARTBEAT_FAIL", now_ms,
                 "result=%lu status=%u", (unsigned long)result, (unsigned int)resp.status_code);
    }

    last_device_heartbeat_ms = now_ms;
    return false;
}

static bool upload_audio_event(uint32_t slot_id, shared_audio_event_slot_t *slot)
{
    char upload_path[384];
    cy_http_client_response_t resp;

    /*
     * 只上传完整 10 秒事件。
     * 如果大小或样本数不对，说明共享状态异常，不能把半包数据送到云端。
     */
    if ((slot == NULL) ||
        (slot->meta.audio_size_bytes != SHARED_AUDIO_BYTES) ||
        (slot->meta.samples_written != SHARED_AUDIO_SAMPLE_COUNT))
    {
        LOG_ERROR("CM33_NS", "UPLOAD", "INVALID_EVENT", cm33_log_time_ms(),
                  "slot=%lu audio_bytes=%lu samples=%lu expected_bytes=%lu expected_samples=%lu",
                  (unsigned long)slot_id,
                  (unsigned long)((slot != NULL) ? slot->meta.audio_size_bytes : 0UL),
                  (unsigned long)((slot != NULL) ? slot->meta.samples_written : 0UL),
                  (unsigned long)SHARED_AUDIO_BYTES,
                  (unsigned long)SHARED_AUDIO_SAMPLE_COUNT);
        return false;
    }

    memset(&resp, 0, sizeof(resp));

    /*
     * 把 metadata 放到 URL query 中：
     * - body 保持纯二进制 PCM，便于服务端直接落盘。
     * - query 参数用于生成文件名、转 WAV、后续清洗和标注。
     */
    if (!build_audio_upload_path(upload_path, sizeof(upload_path), slot_id, slot))
    {
        LOG_ERROR("CM33_NS", "UPLOAD", "PATH_TOO_LONG", cm33_log_time_ms(),
                  "event_id=%lu slot=%lu path_buffer_bytes=%lu",
                  (unsigned long)slot->meta.event_id,
                  (unsigned long)slot_id,
                  (unsigned long)sizeof(upload_path));
        return false;
    }

    LOG_INFO("CM33_NS", "UPLOAD", "UPLOAD_START", cm33_log_time_ms(),
             "event_id=%lu slot=%lu trigger_t_ms=%lu samples=%lu bytes=%lu attempts=%lu format=pcm_s16le sample_rate=%lu channels=%lu",
             (unsigned long)slot->meta.event_id,
             (unsigned long)slot_id,
             (unsigned long)(slot->meta.trigger_timestamp_ms & 0xFFFFFFFFUL),
             (unsigned long)slot->meta.samples_written,
             (unsigned long)slot->meta.audio_size_bytes,
             (unsigned long)slot->meta.upload_attempts,
             (unsigned long)slot->meta.sample_rate_hz,
             (unsigned long)slot->meta.channels);

    /*
     * body 指向共享 slot 中的 pcm 数组。
     * fetch_https_client_binary_method() 是同步发送，返回前不能释放 slot。
     */
    cy_rslt_t result = fetch_https_client_binary_method(CY_HTTP_CLIENT_METHOD_POST,
                                                        upload_path,
                                                        (const uint8_t *)slot->pcm,
                                                        slot->meta.audio_size_bytes,
                                                        AUDIO_CONTENT_TYPE,
                                                        &resp);

    /*
     * HTTP 2xx 才认为上传成功。
     * 网络发送成功但服务端返回 4xx/5xx 时，仍然保留数据等待重试。
     */
    if ((result == CY_RSLT_SUCCESS) &&
        (resp.status_code >= 200U) &&
        (resp.status_code < 300U))
    {
        LOG_INFO("CM33_NS", "UPLOAD", "UPLOAD_SUCCESS", cm33_log_time_ms(),
                 "event_id=%lu slot=%lu trigger_t_ms=%lu status=%u bytes=%lu attempts=%lu",
                 (unsigned long)slot->meta.event_id,
                 (unsigned long)slot_id,
                 (unsigned long)(slot->meta.trigger_timestamp_ms & 0xFFFFFFFFUL),
                 (unsigned int)resp.status_code,
                 (unsigned long)slot->meta.audio_size_bytes,
                 (unsigned long)slot->meta.upload_attempts);
        return true;
    }

    LOG_WARN("CM33_NS", "UPLOAD", "UPLOAD_FAIL", cm33_log_time_ms(),
             "event_id=%lu slot=%lu trigger_t_ms=%lu result=%lu status=%u attempts=%lu keep_slot=1",
             (unsigned long)slot->meta.event_id,
             (unsigned long)slot_id,
             (unsigned long)(slot->meta.trigger_timestamp_ms & 0xFFFFFFFFUL),
             (unsigned long)result,
             (unsigned int)resp.status_code,
             (unsigned long)slot->meta.upload_attempts);
    return false;
}

static bool build_audio_upload_path(char *path,
                                    size_t path_len,
                                    uint32_t slot_id,
                                    const shared_audio_event_slot_t *slot)
{
    /*
     * 示例：
     * /api/audio/events?node_id=node_audio_e84&event_id=1&event_type=snore
     *                 &sample_rate=16000&channels=1&format=pcm_s16le
     *                 &duration_ms=10000&audio_bytes=320000
     *                 &trigger_device_ms=12345&record_start_device_ms=12345
     *                 &record_end_device_ms=22345
     *
     * 服务端收到后：
     * - request body 保存为 .pcm
     * - 按 query 参数转成 WAV 或写入数据库索引
     */
    int written = snprintf(path,
                           path_len,
                           "%s?node_id=%s&event_id=%lu&event_type=snore"
                           "&slot=%lu&sample_rate=%lu&channels=%lu"
                           "&format=pcm_s16le&duration_ms=%lu&audio_bytes=%lu"
                           "&confidence=%.3f&max_db=%.1f"
                           "&trigger_device_ms=%lu&record_start_device_ms=%lu"
                           "&record_end_device_ms=%lu",
                           SNORE_AUDIO_UPLOAD_PATH,
                           SNORE_AUDIO_NODE_ID,
                           (unsigned long)slot->meta.event_id,
                           (unsigned long)slot_id,
                           (unsigned long)slot->meta.sample_rate_hz,
                           (unsigned long)slot->meta.channels,
                           (unsigned long)slot->meta.duration_ms,
                           (unsigned long)slot->meta.audio_size_bytes,
                           slot->meta.trigger_confidence,
                           slot->meta.max_db,
                           (unsigned long)(slot->meta.trigger_timestamp_ms & 0xFFFFFFFFUL),
                           (unsigned long)(slot->meta.record_start_timestamp_ms & 0xFFFFFFFFUL),
                           (unsigned long)(slot->meta.record_end_timestamp_ms & 0xFFFFFFFFUL));

    return (written > 0) && ((size_t)written < path_len);
}

void parse_rtc_resp(cJSON *json_data, void **out_data)
{
    /* 预留 RTC 同步解析逻辑，目前 sync_rtc() 还没有实际实现。 */
    if (!cJSON_IsNumber(json_data))
    {
        *out_data = NULL;
        return;
    }

    int64_t *timestamp = malloc(sizeof(int64_t));
    if (timestamp == NULL)
    {
        *out_data = NULL;
        return;
    }

    *timestamp = (int64_t)json_data->valuedouble;
    *out_data = timestamp;
}

#define RTC_SYNC_PATH "/rtc/get"
void sync_rtc()
{
}
