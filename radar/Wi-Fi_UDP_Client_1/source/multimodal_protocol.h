/******************************************************************************
 * File Name: multimodal_protocol.h
 *
 * Description: Shared wire protocol constants for multimodal data frames.
 ******************************************************************************/

#ifndef MULTIMODAL_PROTOCOL_H_
#define MULTIMODAL_PROTOCOL_H_

#include <stdint.h>

/* 'SLPD'，所有多模态二进制数据帧使用同一个 magic。 */
#define DATA_FRAME_MAGIC                       (0x534C5044UL)
#define DATA_FRAME_VERSION                     (1u)
#define DATA_FRAME_HEADER_LEN                  (36u)
#define DATA_FRAME_CRC_OFFSET                  (32u)

#define DATA_FRAME_SENSOR_ID_AUDIO             (1u)
#define DATA_FRAME_SENSOR_ID_PPG               (2u)
#define DATA_FRAME_SENSOR_ID_ENV               (3u)
#define DATA_FRAME_SENSOR_ID_RADAR_EXTERNAL    (4u)
#define DATA_FRAME_SENSOR_ID_SNORE_EVENT       (100u)

#define DATA_FRAME_FLAGS_NONE                  (0u)

typedef struct
{
    uint32_t magic;
    uint16_t header_len;
    uint16_t version;
    uint16_t sensor_id;
    uint16_t flags;
    uint64_t timestamp_us;
    uint32_t sequence_id;
    uint32_t sample_rate_hz;
    uint32_t payload_len;
    uint32_t crc32;
} data_frame_header_t;

#endif /* MULTIMODAL_PROTOCOL_H_ */
