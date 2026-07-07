/******************************************************************************
 * File Name: radar_node_config.h
 *
 * Description: Radar node configuration for the multimodal sleep collection
 *              system.
 ******************************************************************************/

#ifndef RADAR_NODE_CONFIG_H_
#define RADAR_NODE_CONFIG_H_

#include <stdint.h>

#define RADAR_NODE_MAKE_IPV4_ADDRESS(a, b, c, d) ((((uint32_t)(d)) << 24) | \
                                                  (((uint32_t)(c)) << 16) | \
                                                  (((uint32_t)(b)) << 8)  | \
                                                  ((uint32_t)(a)))

/* 雷达节点的稳定身份，云端用它区分不同采集节点。 */
#ifndef RADAR_NODE_ID
#define RADAR_NODE_ID                         "node_radar_001"
#endif

#ifndef RADAR_SENSOR_ID_TEXT
#define RADAR_SENSOR_ID_TEXT                  "radar_external"
#endif

/* UDP 目标地址是云端/电脑接收服务地址，可在编译宏中覆盖。 */
#ifndef RADAR_UDP_TARGET_IP_ADDRESS
#define RADAR_UDP_TARGET_IP_ADDRESS           RADAR_NODE_MAKE_IPV4_ADDRESS(192, 168, 1, 100)
#endif

#ifndef RADAR_DEFAULT_TARGET_HOST
#define RADAR_DEFAULT_TARGET_HOST             "192.168.1.100"
#endif

#ifndef RADAR_UDP_PORT
#define RADAR_UDP_PORT                        (9988u)
#endif

/* 心跳用于云端估计设备时间和接收时间之间的偏移。 */
#ifndef RADAR_HEARTBEAT_INTERVAL_MS
#define RADAR_HEARTBEAT_INTERVAL_MS           (5000u)
#endif

#define RADAR_HEARTBEAT_BUFFER_SIZE           (320u)

/* 连续雷达流发送频率较高，日志按帧数间隔打印，避免串口阻塞。 */
#define RADAR_SEND_LOG_INTERVAL_FRAMES        (30u)

/* 云端第一版只缓存最近 30 秒雷达帧，事件触发后再截取落盘。 */
#define RADAR_CLOUD_RING_BUFFER_SECONDS       (30u)

#endif /* RADAR_NODE_CONFIG_H_ */
