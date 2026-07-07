/*
 * log_utils.c
 *
 * 统一串口日志输出实现。
 */

#include "log_utils.h"

#include <stdbool.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#define LOG_MESSAGE_BUFFER_SIZE (256U)
#define LOG_U64_BUFFER_SIZE     (21U)

static bool string_equals(const char *left, const char *right)
{
    return (left != NULL) && (right != NULL) && (strcmp(left, right) == 0);
}

static bool info_event_is_visible(const char *event)
{
#if defined(APP_LOG_VERBOSE)
    (void)event;
    return true;
#else
    static const char *const visible_info_events[] =
    {
        "APP_VERSION",
        "APP_CONFIG",
        "INIT_OK",
        "JOIN_OK",
        "IP_ASSIGNED",
        "PERSISTENT_CONNECTED",
        "PERSISTENT_RESTORED",
        "DETECT_STATUS",
        "AUDIO_HEALTH",
        "SNORE_TRIGGER",
        "RECORD_PROGRESS",
        "EVENT_READY",
        "UPLOAD_START",
        "UPLOAD_SUCCESS"
    };

    for (uint32_t index = 0U;
         index < (sizeof(visible_info_events) / sizeof(visible_info_events[0]));
         index++)
    {
        if (string_equals(event, visible_info_events[index]))
        {
            return true;
        }
    }

    return false;
#endif
}

static bool log_should_print(const char *level, const char *event)
{
    /*
     * 默认只过滤 INFO，WARN/ERROR 全部保留。
     * 调试阶段如需全量串口日志，在 Makefile 中定义 APP_LOG_VERBOSE。
     */
    if (!string_equals(level, "INFO"))
    {
        return true;
    }

    return info_event_is_visible(event);
}

static void u64_to_dec_string(uint64_t value, char *buffer, uint32_t buffer_len)
{
    char temp[LOG_U64_BUFFER_SIZE];
    uint32_t index = 0;

    if ((buffer == NULL) || (buffer_len == 0U))
    {
        return;
    }

    if (value == 0U)
    {
        buffer[0] = '0';
        if (buffer_len > 1U)
        {
            buffer[1] = '\0';
        }
        return;
    }

    while ((value > 0U) && (index < sizeof(temp)))
    {
        temp[index++] = (char)('0' + (value % 10U));
        value /= 10U;
    }

    uint32_t out_index = 0;
    while ((index > 0U) && (out_index + 1U < buffer_len))
    {
        buffer[out_index++] = temp[--index];
    }

    buffer[out_index] = '\0';
}

void log_event_print(const char *level,
                     const char *core,
                     const char *module,
                     const char *event,
                     uint64_t t_ms,
                     const char *fmt,
                     ...)
{
    char message[LOG_MESSAGE_BUFFER_SIZE];
    char t_ms_text[LOG_U64_BUFFER_SIZE];
    va_list args;

    if (level == NULL)
    {
        level = "INFO";
    }
    if (core == NULL)
    {
        core = "UNKNOWN";
    }
    if (module == NULL)
    {
        module = "APP";
    }
    if (event == NULL)
    {
        event = "LOG";
    }

    if (!log_should_print(level, event))
    {
        return;
    }

    u64_to_dec_string(t_ms, t_ms_text, sizeof(t_ms_text));

    if (fmt != NULL)
    {
        va_start(args, fmt);
        (void)vsnprintf(message, sizeof(message), fmt, args);
        va_end(args);
    }
    else
    {
        message[0] = '\0';
    }

    printf("t=%s core=%s mod=%s lvl=%s evt=%s %s\r\n",
           t_ms_text,
           core,
           module,
           level,
           event,
           message);
}
