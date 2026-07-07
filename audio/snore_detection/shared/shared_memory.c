/*
 * shared_memory.c
 *
 * 这个文件只负责“共享事件池”的内存管理和跨核可见性维护。
 *
 * 调用关系：
 * - CM33_NS 启动时调用 shared_mem_owner_init()，负责清空并初始化事件池。
 * - CM55 启动时调用 shared_mem_attach()，只挂接事件池，不主动清空。
 * - CM55 写入 PCM 后把 slot 标记为 READY。
 * - CM33_NS 取走 READY slot 后标记为 UPLOADING，上传完成再释放。
 */
#include "shared_memory.h"

#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include "cybsp.h"
#include "log_utils.h"

#if (CYMEM_gfx_mem_SIZE < SHARED_AUDIO_POOL_MIN_BYTES)
#error "gfx_mem is too small for the shared 10-second audio event pool"
#endif

/*
 * 默认 m33_m55_shared 只有 256KB，放不下单个 10 秒 PCM 事件：
 * 16000 samples/s * 10 s * 2 bytes = 320000 bytes。
 *
 * 当前工程没有使用图形显示，因此借用 gfx_mem 末尾作为大共享池。
 * gfx_mem 同样位于 SOCMEM，CM55 和 CM33_NS 都能访问。
 *
 * 后续如果项目真的使用图形内存，需要重新规划 BSP 的 SOCMEM 分区，
 * 不能继续把音频池放在 gfx_mem 末尾。
 */
#define SHARED_MEM_DATA_ADDR \
    (CYMEM_gfx_mem_START + CYMEM_gfx_mem_SIZE - sizeof(shared_audio_pool_t))

/* 指向固定物理地址的共享事件池，两个核心编译出的地址必须一致。 */
static shared_audio_pool_t *shared_pool_p = (shared_audio_pool_t *)SHARED_MEM_DATA_ADDR;

#define SHARED_CACHE_LINE_BYTES (32UL)

static void shared_memory_barrier(void)
{
    /*
     * DMB/DSB 确保状态字段和 PCM 数据的写入顺序不会被 CPU 重排。
     * 跨核共享内存中，必须先写完数据，再暴露 READY 状态。
     */
    __DMB();
    __DSB();
}

static void shared_cache_clean_range(const void *addr, size_t len)
{
#if defined(__DCACHE_PRESENT) && (__DCACHE_PRESENT == 1U)
    if ((addr == NULL) || (len == 0U))
    {
        return;
    }

    /*
     * clean：把本核 DCache 中的脏数据写回内存。
     * CM55 写完 PCM/metadata 后必须 clean，CM33_NS 才能从内存读到新数据。
     */
    uintptr_t start = ((uintptr_t)addr) & ~(SHARED_CACHE_LINE_BYTES - 1UL);
    uintptr_t end = ((uintptr_t)addr + len + SHARED_CACHE_LINE_BYTES - 1UL) &
                    ~(SHARED_CACHE_LINE_BYTES - 1UL);
    SCB_CleanDCache_by_Addr((uint32_t *)start, (int32_t)(end - start));
#else
    (void)addr;
    (void)len;
#endif
}

static void shared_cache_invalidate_range(const void *addr, size_t len)
{
#if defined(__DCACHE_PRESENT) && (__DCACHE_PRESENT == 1U)
    if ((addr == NULL) || (len == 0U))
    {
        return;
    }

    /*
     * invalidate：丢弃本核 DCache 中旧副本，下次读取强制从内存取。
     * CM33_NS 扫描 READY slot 前必须 invalidate，避免读到旧状态。
     */
    uintptr_t start = ((uintptr_t)addr) & ~(SHARED_CACHE_LINE_BYTES - 1UL);
    uintptr_t end = ((uintptr_t)addr + len + SHARED_CACHE_LINE_BYTES - 1UL) &
                    ~(SHARED_CACHE_LINE_BYTES - 1UL);
    SCB_InvalidateDCache_by_Addr((uint32_t *)start, (int32_t)(end - start));
#else
    (void)addr;
    (void)len;
#endif
}

static size_t shared_slot_header_size(void)
{
    /*
     * header 指 state + meta，不包含 320KB PCM。
     * 轮询 slot 状态时只同步 header，避免每 50ms 刷新整个 PCM 区域。
     */
    return offsetof(shared_audio_event_slot_t, pcm);
}

static void shared_audio_clear_slot(shared_audio_event_slot_t *slot)
{
    /* 清空整个 slot，防止下次上传时带出旧事件残留数据。 */
    memset((void *)slot, 0, sizeof(shared_audio_event_slot_t));
    slot->state = SHARED_AUDIO_SLOT_FREE;
}

void shared_mem_owner_init(void)
{
    /*
     * owner init 只能由 CM33_NS 调用。
     * 它会清空所有 slot，因此 CM55 不能在正常启动路径调用这个函数。
     */
    memset(shared_pool_p, 0, sizeof(shared_audio_pool_t));

    shared_pool_p->magic = SHARED_AUDIO_MAGIC;
    shared_pool_p->version = SHARED_AUDIO_VERSION;
    shared_pool_p->slot_count = SHARED_AUDIO_SLOT_COUNT;
    shared_pool_p->audio_bytes = SHARED_AUDIO_BYTES;
    shared_pool_p->dropped_events = 0;

    for (uint32_t i = 0; i < SHARED_AUDIO_SLOT_COUNT; i++)
    {
        shared_audio_clear_slot(&shared_pool_p->slots[i]);
    }

    shared_memory_barrier();
    shared_cache_clean_range(shared_pool_p, sizeof(shared_audio_pool_t));
    LOG_INFO("SHARED", "MEMORY", "POOL_OWNER_INIT", 0U,
             "pool_addr=%p slots=%lu audio_bytes_per_slot=%lu total_pool_bytes=%lu",
             (void *)shared_pool_p,
             (unsigned long)SHARED_AUDIO_SLOT_COUNT,
             (unsigned long)SHARED_AUDIO_BYTES,
             (unsigned long)sizeof(shared_audio_pool_t));
}

void shared_mem_attach(void)
{
    /*
     * attach 不清空共享区，只检查 magic/version。
     * 正常情况下 CM33_NS 先 init，然后启动 CM55，CM55 在这里挂接。
     */
    if ((shared_pool_p->magic != SHARED_AUDIO_MAGIC) ||
        (shared_pool_p->version != SHARED_AUDIO_VERSION) ||
        (shared_pool_p->slot_count != SHARED_AUDIO_SLOT_COUNT) ||
        (shared_pool_p->audio_bytes != SHARED_AUDIO_BYTES))
    {
        /*
         * 兜底路径：
         * 如果单独调试 CM55，CM33_NS 没有先初始化共享区，这里临时初始化。
         * 联合运行时不应进入这个分支。
         */
        shared_mem_owner_init();
        return;
    }

    shared_memory_barrier();
    LOG_INFO("SHARED", "MEMORY", "POOL_ATTACH", 0U,
             "pool_addr=%p slots=%lu audio_bytes_per_slot=%lu total_pool_bytes=%lu",
             (void *)shared_pool_p,
             (unsigned long)shared_pool_p->slot_count,
             (unsigned long)shared_pool_p->audio_bytes,
             (unsigned long)sizeof(shared_audio_pool_t));
}

void shared_mem_init(void)
{
    /*
     * 兼容旧代码保留的入口。
     * 新代码中 CM33_NS 应调用 owner_init，CM55 应调用 attach。
     */
    shared_mem_attach();
}

shared_audio_pool_t *shared_audio_pool_get(void)
{
    return shared_pool_p;
}

bool shared_audio_acquire_recording_slot(uint32_t *slot_id,
                                         uint32_t event_id,
                                         float trigger_confidence,
                                         float max_db,
                                         uint64_t trigger_timestamp_ms,
                                         uint64_t record_start_timestamp_ms)
{
    /*
     * CM55 检测到 snore 后调用。
     * 成功后 slot 状态从 FREE 变成 RECORDING，后续 PCM 只能写入这个 slot。
     */
    if (slot_id == NULL)
    {
        return false;
    }

    for (uint32_t i = 0; i < SHARED_AUDIO_SLOT_COUNT; i++)
    {
        shared_audio_event_slot_t *slot = &shared_pool_p->slots[i];

        /* 先刷新 header，确保看到 CM33_NS 最新释放的 FREE 状态。 */
        shared_cache_invalidate_range(slot, shared_slot_header_size());
        if (slot->state == SHARED_AUDIO_SLOT_FREE)
        {
            memset((void *)slot, 0, sizeof(shared_audio_event_slot_t));
            slot->state = SHARED_AUDIO_SLOT_RECORDING;
            slot->meta.event_id = event_id;
            slot->meta.trigger_timestamp_ms = trigger_timestamp_ms;
            slot->meta.record_start_timestamp_ms = record_start_timestamp_ms;
            slot->meta.record_end_timestamp_ms = 0U;
            slot->meta.trigger_confidence = trigger_confidence;
            slot->meta.max_db = max_db;
            slot->meta.sample_rate_hz = SHARED_AUDIO_SAMPLE_RATE_HZ;
            slot->meta.channels = SHARED_AUDIO_CHANNELS;
            slot->meta.duration_ms = SHARED_AUDIO_DURATION_SECONDS * 1000UL;
            slot->meta.audio_size_bytes = SHARED_AUDIO_BYTES;
            slot->meta.samples_written = 0;
            slot->meta.upload_attempts = 0;

            shared_memory_barrier();
            /* 把 RECORDING 状态和 metadata 写回内存，让另一个核心可见。 */
            shared_cache_clean_range(slot, shared_slot_header_size());
            *slot_id = i;
            return true;
        }
    }

    /* 没有空闲 slot 时丢弃本次触发，避免覆盖未上传数据。 */
    shared_audio_drop_event();
    return false;
}

shared_audio_event_slot_t *shared_audio_get_slot(uint32_t slot_id)
{
    if (slot_id >= SHARED_AUDIO_SLOT_COUNT)
    {
        return NULL;
    }

    return &shared_pool_p->slots[slot_id];
}

bool shared_audio_write_samples(uint32_t slot_id,
                                const int16_t *samples,
                                uint32_t sample_count,
                                uint32_t *accepted_samples)
{
    /*
     * CM55 在 RECORDING_10S 状态下逐帧写入 PCM。
     * 这里会自动截断最后一帧，保证不会写出 10 秒边界。
     */
    if (accepted_samples != NULL)
    {
        *accepted_samples = 0;
    }

    if ((samples == NULL) || (slot_id >= SHARED_AUDIO_SLOT_COUNT))
    {
        return false;
    }

    shared_audio_event_slot_t *slot = &shared_pool_p->slots[slot_id];
    if (slot->state != SHARED_AUDIO_SLOT_RECORDING)
    {
        return false;
    }

    uint32_t written = slot->meta.samples_written;
    if (written >= SHARED_AUDIO_SAMPLE_COUNT)
    {
        return false;
    }

    uint32_t remaining = SHARED_AUDIO_SAMPLE_COUNT - written;
    uint32_t to_copy = (sample_count < remaining) ? sample_count : remaining;

    /* PCM 是原始 int16，小端格式由 Cortex-M 架构自然决定。 */
    memcpy(&slot->pcm[written], samples, to_copy * sizeof(int16_t));
    slot->meta.samples_written = written + to_copy;

    if (accepted_samples != NULL)
    {
        *accepted_samples = to_copy;
    }

    shared_memory_barrier();
    /* 先 clean 新写入的 PCM，再 clean samples_written 等 header 字段。 */
    shared_cache_clean_range(&slot->pcm[written], to_copy * sizeof(int16_t));
    shared_cache_clean_range(slot, shared_slot_header_size());
    return true;
}

bool shared_audio_finish_recording(uint32_t slot_id)
{
    /*
     * CM55 写满 160000 个样本后调用。
     * 只有写满完整 10 秒，才允许进入 READY，避免上传半包。
     */
    if (slot_id >= SHARED_AUDIO_SLOT_COUNT)
    {
        return false;
    }

    shared_audio_event_slot_t *slot = &shared_pool_p->slots[slot_id];
    if (slot->state != SHARED_AUDIO_SLOT_RECORDING)
    {
        return false;
    }

    if (slot->meta.samples_written < SHARED_AUDIO_SAMPLE_COUNT)
    {
        return false;
    }

    slot->meta.audio_size_bytes = slot->meta.samples_written * sizeof(int16_t);
    slot->meta.record_end_timestamp_ms =
        slot->meta.record_start_timestamp_ms + slot->meta.duration_ms;

    /* READY 是 CM33_NS 可以上传的唯一标志。 */
    slot->state = SHARED_AUDIO_SLOT_READY;
    shared_memory_barrier();
    shared_cache_clean_range(slot, shared_slot_header_size());
    return true;
}

bool shared_audio_acquire_ready_slot(uint32_t *slot_id,
                                     shared_audio_event_slot_t **slot)
{
    /*
     * CM33_NS 轮询调用。
     * 找到 READY 后立即改成 UPLOADING，防止同一个事件被重复上传。
     */
    if ((slot_id == NULL) || (slot == NULL))
    {
        return false;
    }

    for (uint32_t i = 0; i < SHARED_AUDIO_SLOT_COUNT; i++)
    {
        shared_audio_event_slot_t *candidate = &shared_pool_p->slots[i];

        /* 先刷新 header，确保能看到 CM55 刚写出的 READY 状态。 */
        shared_cache_invalidate_range(candidate, shared_slot_header_size());
        if (candidate->state == SHARED_AUDIO_SLOT_READY)
        {
            candidate->state = SHARED_AUDIO_SLOT_UPLOADING;
            candidate->meta.upload_attempts++;
            shared_memory_barrier();
            shared_cache_clean_range(candidate, shared_slot_header_size());

            /*
             * 现在已经锁定该 slot，开始上传前刷新 PCM 区，
             * 确保读取的是 CM55 写入的完整 10 秒原始音频。
             */
            shared_cache_invalidate_range(candidate->pcm, candidate->meta.audio_size_bytes);
            *slot_id = i;
            *slot = candidate;
            return true;
        }
    }

    return false;
}

void shared_audio_mark_uploaded(uint32_t slot_id)
{
    /*
     * CM33_NS 上传成功后调用。
     * 清空 slot 并释放为 FREE，CM55 后续可以复用。
     */
    shared_audio_event_slot_t *slot = shared_audio_get_slot(slot_id);

    if (slot == NULL)
    {
        return;
    }

    shared_audio_clear_slot(slot);
    shared_memory_barrier();
    shared_cache_clean_range(slot, sizeof(shared_audio_event_slot_t));
}

void shared_audio_mark_upload_failed(uint32_t slot_id)
{
    /*
     * 上传失败后不能释放 slot，否则数据会丢。
     * 这里把 UPLOADING 回滚成 READY，等待下次轮询重试。
     */
    shared_audio_event_slot_t *slot = shared_audio_get_slot(slot_id);

    if (slot == NULL)
    {
        return;
    }

    if (slot->state == SHARED_AUDIO_SLOT_UPLOADING)
    {
        slot->state = SHARED_AUDIO_SLOT_READY;
        shared_memory_barrier();
        shared_cache_clean_range(slot, shared_slot_header_size());
    }
}

void shared_audio_discard_slot(uint32_t slot_id)
{
    /*
     * 主动丢弃一个非 FREE slot。
     * 仅用于长期运行保护：当上传反复失败时释放空间，避免事件池永久堵死。
     */
    shared_audio_event_slot_t *slot = shared_audio_get_slot(slot_id);

    if (slot == NULL)
    {
        return;
    }

    shared_audio_clear_slot(slot);
    shared_memory_barrier();
    shared_cache_clean_range(slot, sizeof(shared_audio_event_slot_t));
}

void shared_audio_release_recording_slot(uint32_t slot_id)
{
    /*
     * CM55 在本地录制失败时调用。
     * 这类数据还没有进入 READY/UPLOADING，不能记作上传成功，只释放 slot。
     */
    shared_audio_event_slot_t *slot = shared_audio_get_slot(slot_id);

    if (slot == NULL)
    {
        return;
    }

    if (slot->state == SHARED_AUDIO_SLOT_RECORDING)
    {
        shared_audio_clear_slot(slot);
        shared_memory_barrier();
        shared_cache_clean_range(slot, sizeof(shared_audio_event_slot_t));
    }
}

void shared_audio_drop_event(void)
{
    /* 统计由于 slot 全满而丢弃的触发次数，便于后续调大池子或优化上传。 */
    shared_pool_p->dropped_events++;
    shared_memory_barrier();
    shared_cache_clean_range((const void *)&shared_pool_p->dropped_events,
                             sizeof(shared_pool_p->dropped_events));
}

bool shared_audio_get_pool_status(shared_audio_pool_status_t *status)
{
    if (status == NULL)
    {
        return false;
    }

    memset(status, 0, sizeof(*status));

    shared_cache_invalidate_range(shared_pool_p, offsetof(shared_audio_pool_t, slots));
    status->dropped_events = shared_pool_p->dropped_events;

    for (uint32_t i = 0; i < SHARED_AUDIO_SLOT_COUNT; i++)
    {
        shared_audio_event_slot_t *slot = &shared_pool_p->slots[i];

        shared_cache_invalidate_range(slot, shared_slot_header_size());
        switch (slot->state)
        {
            case SHARED_AUDIO_SLOT_FREE:
                status->free_count++;
                break;
            case SHARED_AUDIO_SLOT_RECORDING:
                status->recording_count++;
                break;
            case SHARED_AUDIO_SLOT_READY:
                status->ready_count++;
                break;
            case SHARED_AUDIO_SLOT_UPLOADING:
                status->uploading_count++;
                break;
            default:
                status->unknown_count++;
                break;
        }
    }

    return true;
}
