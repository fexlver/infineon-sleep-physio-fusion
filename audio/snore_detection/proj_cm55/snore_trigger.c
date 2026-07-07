/******************************************************************************
 * File Name:   snore_trigger.c
 *
 * 鼾声事件触发器实现。
 *
 * 当前策略刻意贴近最早可用版本：
 * 1. 模型分数达到启动阈值后立即确认事件。
 * 2. 事件确认后由 audio.c 负责录制固定 10 秒 PCM。
 * 3. 本模块不再用 ZCR、分数间隔、多帧确认去压制误检，优先保证真实鼾声能触发。
 ******************************************************************************/

#include "snore_trigger.h"

#include <string.h>

#define SNORE_TRIGGER_CANDIDATE_THRESHOLD       (0.80f)
#define SNORE_TRIGGER_STRONG_THRESHOLD          (0.80f)
#define SNORE_TRIGGER_COOLDOWN_MS               (2000U)

static snore_trigger_state_t trigger_state = SNORE_TRIGGER_STATE_IDLE;
static uint64_t cooldown_until_ms = 0;

void snore_trigger_init(void)
{
    trigger_state = SNORE_TRIGGER_STATE_IDLE;
    cooldown_until_ms = 0;
}

snore_trigger_result_t snore_trigger_update(const snore_trigger_input_t *input)
{
    snore_trigger_result_t result;

    memset(&result, 0, sizeof(result));
    result.state = trigger_state;

    if (input == NULL)
    {
        return result;
    }

    if ((trigger_state == SNORE_TRIGGER_STATE_COOLDOWN) &&
        (input->timestamp_ms < cooldown_until_ms))
    {
        result.state = SNORE_TRIGGER_STATE_COOLDOWN;
        return result;
    }

    if (trigger_state == SNORE_TRIGGER_STATE_COOLDOWN)
    {
        trigger_state = SNORE_TRIGGER_STATE_IDLE;
    }

    result.state = trigger_state;

    if (!input->has_inference)
    {
        return result;
    }

    result.total_hits = input->inference_count;
    result.confidence = input->snoring_score;

    if (input->snoring_score >= SNORE_TRIGGER_CANDIDATE_THRESHOLD)
    {
        trigger_state = SNORE_TRIGGER_STATE_CANDIDATE;
        result.state = trigger_state;
        result.action = SNORE_TRIGGER_ACTION_CONFIRMED;
        result.positive_hits = 1U;
        result.evidence_start_ms = input->timestamp_ms;

        if (input->snoring_score >= SNORE_TRIGGER_STRONG_THRESHOLD)
        {
            result.strong_hits = 1U;
        }
    }
    else
    {
        trigger_state = SNORE_TRIGGER_STATE_IDLE;
        result.state = trigger_state;
    }

    return result;
}

void snore_trigger_enter_cooldown(uint64_t now_ms)
{
    trigger_state = SNORE_TRIGGER_STATE_COOLDOWN;
    cooldown_until_ms = now_ms + SNORE_TRIGGER_COOLDOWN_MS;
}
