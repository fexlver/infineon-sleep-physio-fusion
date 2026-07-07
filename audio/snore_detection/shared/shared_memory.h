/*
 * shared_memory.h
 *
 * 这个文件定义 CM55 与 CM33_NS 之间共享的音频事件池。
 *
 * 设计目标：
 * 1. CM55 负责实时采集麦克风数据、运行 Deepcraft 模型。
 * 2. CM55 检测到 snore 后，把后续 10 秒原始 PCM 写入共享 slot。
 * 3. CM33_NS 负责轮询 READY slot，并通过 Wi-Fi/HTTP 上传原始 PCM。
 *
 * 注意：
 * 这里传输的是原始 int16 PCM，不是 WAV 文件，也不是模型特征。
 * 云端收到后按 16 kHz、单声道、pcm_s16le 解释即可。
 */
#ifndef SHARED_MEMORY_H
#define SHARED_MEMORY_H

#include <stdbool.h>
#include <stdint.h>

/* 用于判断共享内存是否已经被 CM33_NS 正确初始化。 */
#define SHARED_AUDIO_MAGIC              (0x534E5245UL) /* SNRE */
#define SHARED_AUDIO_VERSION            (2UL)

/* 音频采集参数必须和模型输入、云端解析保持一致。 */
#define SHARED_AUDIO_SAMPLE_RATE_HZ     (16000UL)
#define SHARED_AUDIO_CHANNELS           (1UL)
#define SHARED_AUDIO_DURATION_SECONDS   (10UL)
#define SHARED_AUDIO_BYTES_PER_SAMPLE   (2UL)
#define SHARED_AUDIO_SAMPLE_COUNT       (SHARED_AUDIO_SAMPLE_RATE_HZ * SHARED_AUDIO_DURATION_SECONDS)
#define SHARED_AUDIO_BYTES              (SHARED_AUDIO_SAMPLE_COUNT * SHARED_AUDIO_BYTES_PER_SAMPLE)

/*
 * 使用 3 个 slot：
 * - 一个正在录制
 * - 一个等待/正在上传
 * - 一个作为缓冲
 */
#define SHARED_AUDIO_SLOT_COUNT         (3UL)
#define SHARED_AUDIO_POOL_MIN_BYTES     ((SHARED_AUDIO_SLOT_COUNT * SHARED_AUDIO_BYTES) + 4096UL)

typedef enum
{
    /* 空闲，可被 CM55 申请用于新事件。 */
    SHARED_AUDIO_SLOT_FREE = 0,

    /* CM55 正在向该 slot 写入 10 秒 PCM。 */
    SHARED_AUDIO_SLOT_RECORDING,

    /* CM55 已写满 10 秒，等待 CM33_NS 上传。 */
    SHARED_AUDIO_SLOT_READY,

    /* CM33_NS 正在上传，CM55 不应覆盖。 */
    SHARED_AUDIO_SLOT_UPLOADING
} shared_audio_slot_state_t;

typedef struct
{
    /* CM55 本地递增的事件编号，用于串口日志和云端排查。 */
    uint32_t event_id;

    /* 触发 snore 的板端时间戳，当前单位为 ms。 */
    uint64_t trigger_timestamp_ms;

    /* 10 秒音频文件的实际起止时间，包含触发前预录缓存。 */
    uint64_t record_start_timestamp_ms;
    uint64_t record_end_timestamp_ms;

    /* 触发时 Deepcraft 输出的 snore 置信度。 */
    float trigger_confidence;

    /* 录制过程中观察到的最大音量估计值。 */
    float max_db;

    /* 以下字段用于云端正确解析 pcm。 */
    uint32_t sample_rate_hz;
    uint32_t channels;
    uint32_t duration_ms;
    uint32_t audio_size_bytes;

    /* CM55 已写入的 int16 样本数，写满后应等于 160000。 */
    uint32_t samples_written;

    /* CM33_NS 上传尝试次数，便于判断网络失败重试情况。 */
    uint32_t upload_attempts;
} shared_audio_event_meta_t;

typedef struct
{
    /* 跨核共享状态，必须通过 shared_memory.c 中的函数修改。 */
    volatile uint32_t state;

    /* 事件元信息，和 pcm 数据一起上传。 */
    shared_audio_event_meta_t meta;

    /* 10 秒原始音频：16000 Hz * 10 s * int16。 */
    int16_t pcm[SHARED_AUDIO_SAMPLE_COUNT];
} shared_audio_event_slot_t;

typedef struct
{
    /* 共享池头部，用于判断共享区是否有效、版本是否匹配。 */
    uint32_t magic;
    uint32_t version;
    uint32_t slot_count;
    uint32_t audio_bytes;

    /* 没有空闲 slot 时丢弃的事件数。 */
    volatile uint32_t dropped_events;

    /* 固定大小事件池，不使用 malloc，避免长期运行碎片化。 */
    shared_audio_event_slot_t slots[SHARED_AUDIO_SLOT_COUNT];
} shared_audio_pool_t;

typedef struct
{
    uint32_t free_count;
    uint32_t recording_count;
    uint32_t ready_count;
    uint32_t uploading_count;
    uint32_t unknown_count;
    uint32_t dropped_events;
} shared_audio_pool_status_t;

/* CM33_NS 启动时调用：拥有初始化权，会清空事件池。 */
void shared_mem_owner_init(void);

/* CM55 启动时调用：只挂接共享区，不清空 CM33_NS 已初始化的内容。 */
void shared_mem_attach(void);

/* 兼容旧调用；新代码优先使用 owner_init/attach。 */
void shared_mem_init(void);

shared_audio_pool_t *shared_audio_pool_get(void);

bool shared_audio_acquire_recording_slot(uint32_t *slot_id,
                                         uint32_t event_id,
                                         float trigger_confidence,
                                         float max_db,
                                         uint64_t trigger_timestamp_ms,
                                         uint64_t record_start_timestamp_ms);
shared_audio_event_slot_t *shared_audio_get_slot(uint32_t slot_id);
bool shared_audio_write_samples(uint32_t slot_id,
                                const int16_t *samples,
                                uint32_t sample_count,
                                uint32_t *accepted_samples);
bool shared_audio_finish_recording(uint32_t slot_id);
bool shared_audio_acquire_ready_slot(uint32_t *slot_id,
                                     shared_audio_event_slot_t **slot);
void shared_audio_mark_uploaded(uint32_t slot_id);
void shared_audio_mark_upload_failed(uint32_t slot_id);
void shared_audio_discard_slot(uint32_t slot_id);
void shared_audio_release_recording_slot(uint32_t slot_id);
void shared_audio_drop_event(void);
bool shared_audio_get_pool_status(shared_audio_pool_status_t *status);

#endif /* SHARED_MEMORY_H */
