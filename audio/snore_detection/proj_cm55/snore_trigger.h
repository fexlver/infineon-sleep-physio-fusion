/******************************************************************************
 * File Name:   snore_trigger.h
 *
 * 呼噜事件确认器。
 *
 * 这个模块只负责把模型分数和轻量音频特征转换成“是否确认触发事件”，
 * 不直接读取 PDM、不写共享内存，避免和采集/上传逻辑耦合。
 ******************************************************************************/

#ifndef SNORE_TRIGGER_H_
#define SNORE_TRIGGER_H_

#include <stdbool.h>
#include <stdint.h>

typedef enum
{
    SNORE_TRIGGER_STATE_IDLE = 0,
    SNORE_TRIGGER_STATE_CANDIDATE,
    SNORE_TRIGGER_STATE_COOLDOWN
} snore_trigger_state_t;

typedef enum
{
    SNORE_TRIGGER_ACTION_NONE = 0,
    SNORE_TRIGGER_ACTION_CONFIRMED
} snore_trigger_action_t;

typedef struct
{
    uint64_t timestamp_ms;
    bool has_inference;
    float snoring_score;
    float unlabeled_score;
    uint32_t inference_count;
    float db;
    float zcr;
    float clip_pct;
} snore_trigger_input_t;

typedef struct
{
    snore_trigger_action_t action;
    snore_trigger_state_t state;
    float confidence;
    uint32_t positive_hits;
    uint32_t strong_hits;
    uint32_t speech_like_hits;
    uint32_t total_hits;
    uint32_t evidence_ms;
    uint64_t evidence_start_ms;
} snore_trigger_result_t;

void snore_trigger_init(void);
snore_trigger_result_t snore_trigger_update(const snore_trigger_input_t *input);
void snore_trigger_enter_cooldown(uint64_t now_ms);

#endif /* SNORE_TRIGGER_H_ */
