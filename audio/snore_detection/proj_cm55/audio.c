/******************************************************************************
 * File Name:   audio.c
 *
 * CM55 侧音频采集与触发逻辑。
 *
 * 当前策略：
 * 1. DETECTING 状态下持续读取 PDM 麦克风数据，并送入 Deepcraft 模型。
 * 2. 一旦模型输出 snore 分数超过阈值，申请共享 slot。
 * 3. 进入 RECORDING_10S 状态，停止模型检测，只保存后续 10 秒原始 PCM。
 * 4. 录满后把 slot 标记为 READY，交给 CM33_NS 上传。
 *
 * 注意：
 * 录制期间不延长、不重叠、不再次触发，这是为了满足“检测到呼噜后只保留后 10 秒数据”的采集目标。
 ******************************************************************************/
#include "audio.h"

#include "LED.h"
#include "cy_pdl.h"
#include "cybsp.h"
#include "log_utils.h"
#include "shared_memory.h"
#include "snore_trigger.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

/******************************************************************************
 * Macros
 *****************************************************************************/
#define PDM_PCM_ISR_PRIORITY                (2u)
#define PDM_CHANNEL                         (3u)
#define HW_FIFO_SIZE                        (64u)
#define RX_FIFO_TRIG_LEVEL                  (HW_FIFO_SIZE / 2u)
#define NUMBER_INTERRUPTS_FOR_FRAME         (FRAME_SIZE / RX_FIFO_TRIG_LEVEL)
#define MODEL_INPUT_GAIN                    (5.0f)
#define AUIDO_BITS_PER_SAMPLE               (16)
#define SAMPLE_NORMALIZE(sample)            (((float)(sample)) / (float)(1 << (AUIDO_BITS_PER_SAMPLE - 1)))
#define DB_OFFSET_SPL                       (96.0f)
#define PDM_PCM_GAIN                        (CY_PDM_PCM_SEL_GAIN_11DB)
#define MS_PER_FRAME                        ((uint32_t)((FRAME_SIZE * 1000UL) / SAMPLE_RATE))
#define DETECTION_DEBUG_LOG_INTERVAL_MS     (2000U)
#define RECORD_PROGRESS_LOG_INTERVAL_MS     (2000U)
#define AUDIO_HEALTH_LOG_INTERVAL_MS        (60000U)
#define PRE_ROLL_SECONDS                    (2U)
#define PRE_ROLL_SAMPLE_COUNT               (SAMPLE_RATE * PRE_ROLL_SECONDS)
#define PRE_ROLL_BUFFER_SAMPLE_COUNT        (((PRE_ROLL_SAMPLE_COUNT + FRAME_SIZE - 1U) / FRAME_SIZE) * FRAME_SIZE)
#define SNORE_LABEL_NAME                    "snore"
#define SNORING_LABEL_NAME                  "snoring"
#define UNLABELED_LABEL_NAME                "unlabeled"

typedef struct
{
    float db;
    float raw_peak;
    float zcr;
    float clip_pct;
} audio_frame_stats_t;

typedef struct
{
    bool has_result;
    float snoring_score;
    float unlabeled_score;
    uint32_t inference_count;
} snore_model_result_t;

typedef enum
{
    /* 正常检测状态：每帧音频都送入模型，用模型输出作为触发器。 */
    AUDIO_DETECTING = 0,

    /* 事件录制状态：不跑模型，只把后续 PCM 写入共享 slot。 */
    AUDIO_RECORDING_10S
} audio_capture_state_t;

/******************************************************************************
 * Global Variables
 *****************************************************************************/
static int16_t audio_buffer0[FRAME_SIZE] = {0};
static int16_t audio_buffer1[FRAME_SIZE] = {0};
static int16_t *active_rx_buffer;
static int16_t *full_rx_buffer;

static const cy_stc_sysint_t PDM_IRQ_cfg =
{
    .intrSrc = (IRQn_Type)CYBSP_PDM_CHANNEL_3_IRQ,
    .intrPriority = PDM_PCM_ISR_PRIORITY
};

static volatile bool pdm_pcm_flag;
static volatile uint32_t pdm_frame_ready_count = 0;
static volatile uint32_t pdm_error_count = 0;

volatile float g_latest_db = 0.0f;
volatile float g_latest_conf = 0.0f;
volatile float g_energy_low = 0.0f;
volatile float g_energy_high = 0.0f;
volatile bool g_data_ready = false;

/* 当前 CM55 采集状态机。 */
static audio_capture_state_t capture_state = AUDIO_DETECTING;

/* 当前正在录制的共享 slot 编号，仅 RECORDING_10S 状态有效。 */
static uint32_t active_slot_id = 0;

/* 事件编号，板端自增，便于云端和串口日志对应。 */
static uint32_t next_event_id = 1;

/* 用帧数累加出的粗略板端时间，单位 ms。 */
static uint64_t audio_time_ms = 0;

/* 录制 10 秒期间观察到的最大 dB，作为 metadata 上传。 */
static float recording_max_db = 0.0f;
static uint64_t recording_start_ms = 0;
static uint64_t last_recording_log_ms = 0;
static uint64_t last_detection_debug_log_ms = 0;
static uint64_t last_audio_health_log_ms = 0;
static uint64_t last_model_result_ms = 0;
static float latest_snoring_score = 0.0f;
static float latest_unlabeled_score = 0.0f;

static int16_t pre_roll_buffer[PRE_ROLL_BUFFER_SAMPLE_COUNT] = {0};
static uint32_t pre_roll_write_index = 0;
static uint32_t pre_roll_valid_samples = 0;

/*******************************************************************************
 * Local Function Prototypes
 ******************************************************************************/
static void pdm_pcm_event_handler(void);
static audio_frame_stats_t calculate_frame_stats(const int16_t *buffer);
static snore_model_result_t run_snore_trigger_model(const int16_t *buffer);
static void log_detection_debug(const snore_model_result_t *model_result,
                                const audio_frame_stats_t *frame_stats,
                                const snore_trigger_result_t *trigger_result);
static void log_audio_health(const audio_frame_stats_t *frame_stats);
static void pre_roll_store_frame(const int16_t *buffer);
static bool write_pre_roll_to_slot(uint32_t slot_id, uint32_t *written_samples);
static void process_recording_frame(float current_db);
static bool start_recording_event(float confidence,
                                  float current_db,
                                  uint64_t trigger_timestamp_ms);

/*******************************************************************************
 * Function Definitions
 ******************************************************************************/
cy_rslt_t pdm_init(void)
{
    cy_rslt_t result;

    /*
     * 使用双缓冲：
     * - active_rx_buffer：ISR 正在写入。
     * - full_rx_buffer：主循环正在处理。
     * ISR 填满一帧后交换两个指针，避免采集和处理抢同一块内存。
     */
    memset(audio_buffer0, 0, FRAME_SIZE * sizeof(int16_t));
    memset(audio_buffer1, 0, FRAME_SIZE * sizeof(int16_t));
    memset(pre_roll_buffer, 0, sizeof(pre_roll_buffer));
    active_rx_buffer = audio_buffer0;
    full_rx_buffer = audio_buffer1;
    pre_roll_write_index = 0;
    pre_roll_valid_samples = 0;
    snore_trigger_init();

    result = Cy_PDM_PCM_Init(CYBSP_PDM_HW, &CYBSP_PDM_config);
    if (CY_PDM_PCM_SUCCESS != result)
    {
        return result;
    }

    Cy_PDM_PCM_Channel_Enable(CYBSP_PDM_HW, PDM_CHANNEL);
    Cy_PDM_PCM_Channel_Init(CYBSP_PDM_HW, &channel_3_config, (uint8_t)PDM_CHANNEL);
    Cy_PDM_PCM_SetGain(CYBSP_PDM_HW, PDM_CHANNEL, PDM_PCM_GAIN);

    Cy_PDM_PCM_Channel_ClearInterrupt(CYBSP_PDM_HW, PDM_CHANNEL, CY_PDM_PCM_INTR_MASK);
    Cy_PDM_PCM_Channel_SetInterruptMask(CYBSP_PDM_HW, PDM_CHANNEL, CY_PDM_PCM_INTR_MASK);

    result = Cy_SysInt_Init(&PDM_IRQ_cfg, &pdm_pcm_event_handler);
    if (CY_SYSINT_SUCCESS != result)
    {
        return result;
    }

    NVIC_ClearPendingIRQ(PDM_IRQ_cfg.intrSrc);
    NVIC_EnableIRQ(PDM_IRQ_cfg.intrSrc);

    pdm_pcm_flag = false;
    active_rx_buffer = audio_buffer0;
    full_rx_buffer = audio_buffer1;

    Cy_PDM_PCM_Activate_Channel(CYBSP_PDM_HW, PDM_CHANNEL);

    return CY_RSLT_SUCCESS;
}

static void pdm_pcm_event_handler(void)
{
    static uint16_t frame_counter = 0;

    uint32_t intr_status = Cy_PDM_PCM_Channel_GetInterruptStatusMasked(CYBSP_PDM_HW, PDM_CHANNEL);

    if (CY_PDM_PCM_INTR_RX_TRIGGER & intr_status)
    {
        /* FIFO 达到触发水位后，把一批 PCM 样本搬到当前 active buffer。 */
        for (uint32_t index = 0; index < RX_FIFO_TRIG_LEVEL; index++)
        {
            int32_t data = (int32_t)Cy_PDM_PCM_Channel_ReadFifo(CYBSP_PDM_HW, PDM_CHANNEL);
            active_rx_buffer[frame_counter * RX_FIFO_TRIG_LEVEL + index] = (int16_t)data;
        }

        Cy_PDM_PCM_Channel_ClearInterrupt(CYBSP_PDM_HW, PDM_CHANNEL, CY_PDM_PCM_INTR_RX_TRIGGER);
        frame_counter++;
    }

    if (NUMBER_INTERRUPTS_FOR_FRAME <= frame_counter)
    {
        /*
         * 已收满 FRAME_SIZE 个样本。
         * 交换缓冲区，并通知主循环有一帧数据可以处理。
         */
        int16_t *temp = active_rx_buffer;
        active_rx_buffer = full_rx_buffer;
        full_rx_buffer = temp;
        pdm_pcm_flag = true;
        pdm_frame_ready_count++;
        frame_counter = 0;
    }

    if ((CY_PDM_PCM_INTR_RX_FIR_OVERFLOW | CY_PDM_PCM_INTR_RX_OVERFLOW |
         CY_PDM_PCM_INTR_RX_IF_OVERFLOW | CY_PDM_PCM_INTR_RX_UNDERFLOW) & intr_status)
    {
        /* 发生溢出/下溢时先清中断，后续可以根据串口日志再扩展错误统计。 */
        pdm_error_count++;
        Cy_PDM_PCM_Channel_ClearInterrupt(CYBSP_PDM_HW, PDM_CHANNEL, CY_PDM_PCM_INTR_MASK);
    }
}

cy_rslt_t pdm_data_process(void)
{
    /* 没有新帧时快速返回，主循环会持续调用本函数。 */
    if (!pdm_pcm_flag)
    {
        return PDM_PCM_DATA_NOT_READY;
    }

    pdm_pcm_flag = false;
    audio_time_ms += MS_PER_FRAME;

    /* dB 只作为事件元信息，不作为最终训练数据。最终数据是 PCM。 */
    pre_roll_store_frame(full_rx_buffer);
    audio_frame_stats_t frame_stats = calculate_frame_stats(full_rx_buffer);
    g_latest_db = frame_stats.db;
    g_data_ready = true;
    log_audio_health(&frame_stats);

    if (capture_state == AUDIO_RECORDING_10S)
    {
        /* 录制期间不再跑模型，避免“10 秒内再次检测到 snore”导致延长。 */
        process_recording_frame(frame_stats.db);
        return CY_RSLT_SUCCESS;
    }

    /* DETECTING 状态下才运行模型。模型预处理仍由 Deepcraft 生成代码处理。 */
    /* DETECTING 状态下运行模型。没有新推理结果时不更新计数，避免流式窗口预热把连续命中清零。 */
    snore_model_result_t model_result = run_snore_trigger_model(full_rx_buffer);
    if (model_result.has_result)
    {
        latest_snoring_score = model_result.snoring_score;
        latest_unlabeled_score = model_result.unlabeled_score;
        g_latest_conf = model_result.snoring_score;
        last_model_result_ms = audio_time_ms;
    }
    snore_trigger_input_t trigger_input =
    {
        .timestamp_ms = audio_time_ms,
        .has_inference = model_result.has_result,
        .snoring_score = model_result.snoring_score,
        .unlabeled_score = model_result.unlabeled_score,
        .inference_count = model_result.inference_count,
        .db = frame_stats.db,
        .zcr = frame_stats.zcr,
        .clip_pct = frame_stats.clip_pct
    };
    snore_trigger_result_t trigger_result = snore_trigger_update(&trigger_input);

    if (trigger_result.action == SNORE_TRIGGER_ACTION_CONFIRMED)
    {
        uint64_t trigger_timestamp_ms = (trigger_result.evidence_start_ms > 0U) ?
                                        trigger_result.evidence_start_ms :
                                        audio_time_ms;

        if (start_recording_event(trigger_result.confidence,
                                  frame_stats.db,
                                  trigger_timestamp_ms))
        {
            return CY_RSLT_SUCCESS;
        }
    }
    log_detection_debug(&model_result, &frame_stats, &trigger_result);

    return CY_RSLT_SUCCESS;
}

static audio_frame_stats_t calculate_frame_stats(const int16_t *buffer)
{
    audio_frame_stats_t stats;
    double sum_squares = 0.0;
    uint32_t zero_crossings = 0;
    uint32_t clip_count = 0;
    int32_t max_abs_sample = 0;
    int32_t previous_sign = 0;

    memset(&stats, 0, sizeof(stats));

    for (uint32_t i = 0; i < FRAME_SIZE; i++)
    {
        int32_t sample = (int32_t)buffer[i];
        int32_t abs_sample = (sample < 0) ? -sample : sample;
        float model_sample = SAMPLE_NORMALIZE(sample) * MODEL_INPUT_GAIN;
        int32_t current_sign = (sample > 0) ? 1 : ((sample < 0) ? -1 : 0);

        sum_squares += (double)sample * (double)sample;

        if (abs_sample > max_abs_sample)
        {
            max_abs_sample = abs_sample;
        }

        if ((model_sample >= 1.0f) || (model_sample <= -1.0f))
        {
            clip_count++;
        }

        if ((previous_sign != 0) && (current_sign != 0) &&
            (previous_sign != current_sign))
        {
            zero_crossings++;
        }

        if (current_sign != 0)
        {
            previous_sign = current_sign;
        }
    }

    float rms = sqrt(sum_squares / FRAME_SIZE);
    if (rms <= 0.0f)
    {
        stats.db = 30.0f;
    }
    else
    {
        stats.db = 20.0f * log10(rms / 32768.0f) + DB_OFFSET_SPL;
        if (stats.db < 0.0f)
        {
            stats.db = 0.0f;
        }
        else if (stats.db > 100.0f)
        {
            stats.db = 100.0f;
        }
    }

    stats.raw_peak = (float)max_abs_sample / 32768.0f;
    stats.zcr = (float)zero_crossings / (float)(FRAME_SIZE - 1U);
    stats.clip_pct = ((float)clip_count * 100.0f) / (float)FRAME_SIZE;

    return stats;
}

static snore_model_result_t run_snore_trigger_model(const int16_t *buffer)
{
    /*
     * Deepcraft 模型采用流式接口：
     * - IMAI_enqueue() 逐个输入归一化后的 float 样本。
     * - IMAI_dequeue() 在内部预处理窗口满足时输出分类分数。
     *
     * 当前只关心鼾声标签的最大分数，用它决定是否触发 10 秒录制。
     * 注意：不同 Deepcraft 数据集导出的标签名可能不同，例如 "snore" 或 "snoring"。
     */
    float sample = 0.0f;
    float label_scores[IMAI_DATA_OUT_COUNT];
    char *label_text[] = IMAI_DATA_OUT_SYMBOLS;
    snore_model_result_t result;

    memset(&result, 0, sizeof(result));

    for (uint32_t index = 0; index < FRAME_SIZE; index++)
    {
        sample = SAMPLE_NORMALIZE(buffer[index]) * MODEL_INPUT_GAIN;
        if (sample > 1.0f)
        {
            sample = 1.0f;
        }
        else if (sample < -1.0f)
        {
            sample = -1.0f;
        }

        if (IMAI_enqueue(&sample) != IMAI_RET_SUCCESS)
        {
            continue;
        }

        if (IMAI_dequeue(label_scores) == IMAI_RET_SUCCESS)
        {
            result.has_result = true;
            result.inference_count++;

            for (int k = 0; k < IMAI_DATA_OUT_COUNT; k++)
            {
                if ((strcmp(label_text[k], SNORE_LABEL_NAME) == 0) ||
                    (strcmp(label_text[k], SNORING_LABEL_NAME) == 0))
                {
                    if (label_scores[k] > result.snoring_score)
                    {
                        result.snoring_score = label_scores[k];
                    }
                }
                else if (strcmp(label_text[k], UNLABELED_LABEL_NAME) == 0)
                {
                    if (label_scores[k] > result.unlabeled_score)
                    {
                        result.unlabeled_score = label_scores[k];
                    }
                }
            }
        }
    }

    return result;
}

static void log_detection_debug(const snore_model_result_t *model_result,
                                const audio_frame_stats_t *frame_stats,
                                const snore_trigger_result_t *trigger_result)
{
    /*
     * 调试外放音频是否能触发模型：低频打印当前分数和音量，避免每帧刷屏。
     * 若 db 有明显变化但 score 长期偏低，通常说明模型不认可当前播放源的声学特征。
     */
    if ((audio_time_ms - last_detection_debug_log_ms) < DETECTION_DEBUG_LOG_INTERVAL_MS)
    {
        return;
    }

    if ((model_result == NULL) || (frame_stats == NULL) || (trigger_result == NULL))
    {
        return;
    }

    last_detection_debug_log_ms = audio_time_ms;

    LOG_INFO("CM55", "AUDIO", "DETECT_STATUS", audio_time_ms,
             "result=%lu snore=%.3f unlabeled=%.3f state=%lu pos=%lu strong=%lu speech=%lu total=%lu evidence_ms=%lu infer=%lu db=%.1f peak=%.3f zcr=%.3f clip=%.2f gain=%.1f",
             model_result->has_result ? 1UL : 0UL,
             model_result->snoring_score,
             model_result->unlabeled_score,
             (unsigned long)trigger_result->state,
             (unsigned long)trigger_result->positive_hits,
             (unsigned long)trigger_result->strong_hits,
             (unsigned long)trigger_result->speech_like_hits,
             (unsigned long)trigger_result->total_hits,
             (unsigned long)trigger_result->evidence_ms,
             (unsigned long)model_result->inference_count,
             frame_stats->db,
             frame_stats->raw_peak,
             frame_stats->zcr,
             frame_stats->clip_pct,
             MODEL_INPUT_GAIN);
}

static void log_audio_health(const audio_frame_stats_t *frame_stats)
{
    shared_audio_pool_status_t pool_status;

    if ((audio_time_ms - last_audio_health_log_ms) < AUDIO_HEALTH_LOG_INTERVAL_MS)
    {
        return;
    }

    last_audio_health_log_ms = audio_time_ms;
    memset(&pool_status, 0, sizeof(pool_status));
    (void)shared_audio_get_pool_status(&pool_status);

    LOG_INFO("CM55", "AUDIO", "AUDIO_HEALTH", audio_time_ms,
             "state=%lu frames=%lu pdm_errors=%lu free=%lu recording=%lu ready=%lu uploading=%lu unknown=%lu dropped=%lu next_event_id=%lu last_model_ms=%lu snore=%.3f unlabeled=%.3f db=%.1f peak=%.3f pre_roll_samples=%lu",
             (unsigned long)capture_state,
             (unsigned long)pdm_frame_ready_count,
             (unsigned long)pdm_error_count,
             (unsigned long)pool_status.free_count,
             (unsigned long)pool_status.recording_count,
             (unsigned long)pool_status.ready_count,
             (unsigned long)pool_status.uploading_count,
             (unsigned long)pool_status.unknown_count,
             (unsigned long)pool_status.dropped_events,
             (unsigned long)next_event_id,
             (unsigned long)(last_model_result_ms & 0xFFFFFFFFUL),
             latest_snoring_score,
             latest_unlabeled_score,
             (frame_stats != NULL) ? frame_stats->db : 0.0f,
             (frame_stats != NULL) ? frame_stats->raw_peak : 0.0f,
             (unsigned long)pre_roll_valid_samples);
}

static void pre_roll_store_frame(const int16_t *buffer)
{
    if (buffer == NULL)
    {
        return;
    }

    uint32_t first_chunk = PRE_ROLL_BUFFER_SAMPLE_COUNT - pre_roll_write_index;
    if (first_chunk > FRAME_SIZE)
    {
        first_chunk = FRAME_SIZE;
    }

    memcpy(&pre_roll_buffer[pre_roll_write_index],
           buffer,
           first_chunk * sizeof(int16_t));

    if (first_chunk < FRAME_SIZE)
    {
        memcpy(pre_roll_buffer,
               &buffer[first_chunk],
               (FRAME_SIZE - first_chunk) * sizeof(int16_t));
    }

    pre_roll_write_index = (pre_roll_write_index + FRAME_SIZE) %
                           PRE_ROLL_BUFFER_SAMPLE_COUNT;

    if ((pre_roll_valid_samples + FRAME_SIZE) < PRE_ROLL_SAMPLE_COUNT)
    {
        pre_roll_valid_samples += FRAME_SIZE;
    }
    else
    {
        pre_roll_valid_samples = PRE_ROLL_SAMPLE_COUNT;
    }
}

static bool write_pre_roll_to_slot(uint32_t slot_id, uint32_t *written_samples)
{
    uint32_t samples_to_write = pre_roll_valid_samples;
    uint32_t total_written = 0;

    if (samples_to_write > PRE_ROLL_SAMPLE_COUNT)
    {
        samples_to_write = PRE_ROLL_SAMPLE_COUNT;
    }

    if (written_samples != NULL)
    {
        *written_samples = 0;
    }

    if (samples_to_write == 0U)
    {
        return true;
    }

    uint32_t read_index = (pre_roll_write_index + PRE_ROLL_BUFFER_SAMPLE_COUNT -
                           samples_to_write) % PRE_ROLL_BUFFER_SAMPLE_COUNT;
    uint32_t remaining = samples_to_write;

    while (remaining > 0U)
    {
        uint32_t accepted_samples = 0;
        uint32_t chunk = PRE_ROLL_BUFFER_SAMPLE_COUNT - read_index;

        if (chunk > remaining)
        {
            chunk = remaining;
        }

        if (!shared_audio_write_samples(slot_id,
                                        &pre_roll_buffer[read_index],
                                        chunk,
                                        &accepted_samples) ||
            (accepted_samples != chunk))
        {
            return false;
        }

        total_written += accepted_samples;
        remaining -= chunk;
        read_index = (read_index + chunk) % PRE_ROLL_BUFFER_SAMPLE_COUNT;
    }

    if (written_samples != NULL)
    {
        *written_samples = total_written;
    }

    return true;
}

static bool start_recording_event(float confidence,
                                  float current_db,
                                  uint64_t trigger_timestamp_ms)
{
    uint32_t slot_id = 0;
    uint32_t pre_roll_samples_written = 0;
    uint32_t pre_roll_ms = (uint32_t)(((uint64_t)pre_roll_valid_samples * 1000ULL) /
                                      (uint64_t)SAMPLE_RATE);
    uint64_t record_start_ms = (audio_time_ms > pre_roll_ms) ?
                               (audio_time_ms - pre_roll_ms) :
                               0U;

    /*
     * 申请一个 FREE slot。
     * 如果没有空闲 slot，说明 CM33_NS 上传速度跟不上，只能丢弃本次触发，
     * 不能覆盖 READY/UPLOADING 的旧数据。
     */
    if (!shared_audio_acquire_recording_slot(&slot_id,
                                             next_event_id,
                                             confidence,
                                             current_db,
                                             trigger_timestamp_ms,
                                             record_start_ms))
    {
        LOG_WARN("CM55", "AUDIO", "EVENT_POOL_FULL", audio_time_ms,
                 "event_id=%lu dropped=1 reason=no_free_slot sample_rate=%lu channels=%lu target_duration_ms=%lu",
                 (unsigned long)next_event_id,
                 (unsigned long)SHARED_AUDIO_SAMPLE_RATE_HZ,
                 (unsigned long)SHARED_AUDIO_CHANNELS,
                 (unsigned long)(SHARED_AUDIO_DURATION_SECONDS * 1000UL));
        next_event_id++;
        /*
         * slot 全满时不要在同一段鼾声上每个推理窗口都重复触发，
         * 否则串口日志和触发状态会被 EVENT_POOL_FULL 淹没。
         */
        snore_trigger_enter_cooldown(audio_time_ms);
        return false;
    }

    if (!write_pre_roll_to_slot(slot_id, &pre_roll_samples_written))
    {
        LOG_ERROR("CM55", "AUDIO", "PRE_ROLL_WRITE_FAIL", audio_time_ms,
                  "event_id=%lu slot=%lu pre_roll_samples=%lu",
                  (unsigned long)next_event_id,
                  (unsigned long)slot_id,
                  (unsigned long)pre_roll_valid_samples);
        shared_audio_release_recording_slot(slot_id);
        next_event_id++;
        return false;
    }

    active_slot_id = slot_id;
    recording_max_db = current_db;
    recording_start_ms = record_start_ms;
    last_recording_log_ms = audio_time_ms;
    capture_state = AUDIO_RECORDING_10S;

    /* LED1 亮表示当前正在录制 10 秒事件。 */
    set_led1(true);

    LOG_INFO("CM55", "AUDIO", "SNORE_TRIGGER", audio_time_ms,
             "event_id=%lu slot=%lu confidence=%.3f trigger_t_ms=%lu record_start_t_ms=%lu pre_roll_samples=%lu db=%.1f",
             (unsigned long)next_event_id,
             (unsigned long)slot_id,
             confidence,
             (unsigned long)(trigger_timestamp_ms & 0xFFFFFFFFUL),
             (unsigned long)(record_start_ms & 0xFFFFFFFFUL),
             (unsigned long)pre_roll_samples_written,
             current_db);

    LOG_INFO("CM55", "AUDIO", "RECORD_START", audio_time_ms,
             "event_id=%lu slot=%lu format=pcm_s16le sample_rate=%lu channels=%lu duration_ms=%lu pre_roll_ms=%lu",
             (unsigned long)next_event_id,
             (unsigned long)slot_id,
             (unsigned long)SHARED_AUDIO_SAMPLE_RATE_HZ,
             (unsigned long)SHARED_AUDIO_CHANNELS,
             (unsigned long)(SHARED_AUDIO_DURATION_SECONDS * 1000UL),
             (unsigned long)pre_roll_ms);
    next_event_id++;
    return true;
}

static void process_recording_frame(float current_db)
{
    uint32_t accepted_samples = 0;
    shared_audio_event_slot_t *slot = shared_audio_get_slot(active_slot_id);

    /* 录制期间持续更新最大 dB，但不会影响 PCM 数据本身。 */
    if (current_db > recording_max_db)
    {
        recording_max_db = current_db;
    }

    if (slot != NULL)
    {
        slot->meta.max_db = recording_max_db;
    }

    /*
     * 每次写入一帧 FRAME_SIZE 样本。
     * shared_audio_write_samples() 会在最后一帧自动截断到 160000 样本。
     */
    if (!shared_audio_write_samples(active_slot_id,
                                    full_rx_buffer,
                                    FRAME_SIZE,
                                    &accepted_samples))
    {
        LOG_ERROR("CM55", "AUDIO", "RECORD_WRITE_FAIL", audio_time_ms,
                  "slot=%lu accepted_samples=%lu state=%lu",
                  (unsigned long)active_slot_id,
                  (unsigned long)accepted_samples,
                  (unsigned long)((slot != NULL) ? slot->state : 0xFFFFFFFFUL));
        capture_state = AUDIO_DETECTING;
        snore_trigger_enter_cooldown(audio_time_ms);
        set_led1(false);
        return;
    }

    if ((slot != NULL) &&
        ((audio_time_ms - last_recording_log_ms) >= RECORD_PROGRESS_LOG_INTERVAL_MS) &&
        (slot->meta.samples_written < SHARED_AUDIO_SAMPLE_COUNT))
    {
        LOG_INFO("CM55", "AUDIO", "RECORD_PROGRESS", audio_time_ms,
                 "event_id=%lu slot=%lu elapsed_ms=%lu samples=%lu/%lu max_db=%.1f",
                 (unsigned long)slot->meta.event_id,
                 (unsigned long)active_slot_id,
                 (unsigned long)(audio_time_ms - recording_start_ms),
                 (unsigned long)slot->meta.samples_written,
                 (unsigned long)SHARED_AUDIO_SAMPLE_COUNT,
                 recording_max_db);
        last_recording_log_ms = audio_time_ms;
    }

    if ((slot != NULL) && (slot->meta.samples_written >= SHARED_AUDIO_SAMPLE_COUNT))
    {
        /* 写满 10 秒后置 READY，CM33_NS 的 service 任务会轮询并上传。 */
        if (shared_audio_finish_recording(active_slot_id))
        {
            LOG_INFO("CM55", "AUDIO", "EVENT_READY", audio_time_ms,
                     "event_id=%lu slot=%lu duration_ms=%lu samples=%lu bytes=%lu max_db=%.1f state=READY",
                     (unsigned long)slot->meta.event_id,
                     (unsigned long)active_slot_id,
                     (unsigned long)(audio_time_ms - recording_start_ms),
                     (unsigned long)slot->meta.samples_written,
                     (unsigned long)slot->meta.audio_size_bytes,
                     slot->meta.max_db);
        }
        else
        {
            LOG_ERROR("CM55", "AUDIO", "EVENT_FINISH_FAIL", audio_time_ms,
                      "event_id=%lu slot=%lu samples=%lu expected_samples=%lu",
                      (unsigned long)slot->meta.event_id,
                      (unsigned long)active_slot_id,
                      (unsigned long)slot->meta.samples_written,
                      (unsigned long)SHARED_AUDIO_SAMPLE_COUNT);
        }

        capture_state = AUDIO_DETECTING;

        /*
         * 事件完成后先进入短冷却，避免同一段连续鼾声立刻生成多个 10 秒事件，
         * 导致 3 个共享 slot 很快被填满。
         */
        snore_trigger_enter_cooldown(audio_time_ms);

        /* 事件完成，重新进入检测状态。 */
        set_led1(false);
    }
}

/* [] END OF FILE */
