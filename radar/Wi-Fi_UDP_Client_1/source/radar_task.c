/*****************************************************************************
 * File name: radar_task.c
 *
 * Description: This file uses RadarSensing library APIs to demonstrate
 * reading data from radar with specific configuration.
 *
 * Related Document: See README.md
 *
 * ===========================================================================
 * Copyright (C) 2022 Infineon Technologies AG. All rights reserved.
 * ===========================================================================
 *
 * ===========================================================================
 * Infineon Technologies AG (INFINEON) is supplying this file for use
 * exclusively with Infineon's sensor products. This file can be freely
 * distributed within development tools and software supporting such
 * products.
 *
 * THIS SOFTWARE IS PROVIDED "AS IS".  NO WARRANTIES, WHETHER EXPRESS, IMPLIED
 * OR STATUTORY, INCLUDING, BUT NOT LIMITED TO, IMPLIED WARRANTIES OF
 * MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE APPLY TO THIS SOFTWARE.
 * INFINEON SHALL NOT, IN ANY CIRCUMSTANCES, BE LIABLE FOR DIRECT, INDIRECT,
 * INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES, FOR ANY REASON
 * WHATSOEVER.
 * ===========================================================================
 */

/* Header file from system */
#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

/* Header file includes */
#include "cybsp.h"
#include "cycfg_pins.h"
#include "cyhal.h"

#include "rtos_artifacts.h"

/* Header file for local task */
#include "radar_config_task.h"

#include "multimodal_protocol.h"
#include "radar_task.h"
#include "udp_server.h"
#include "xensiv_bgt60trxx_mtb.h"

#define XENSIV_BGT60TRXX_CONF_IMPL
#include "radar_settings.h"
/*******************************************************************************
 * Macros
 ******************************************************************************/
#define PIN_XENSIV_BGT60TRXX_SPI_SCLK       CYBSP_RSPI_CLK
#define PIN_XENSIV_BGT60TRXX_SPI_MOSI       CYBSP_RSPI_MOSI
#define PIN_XENSIV_BGT60TRXX_SPI_MISO       CYBSP_RSPI_MISO
#define PIN_XENSIV_BGT60TRXX_SPI_CSN        CYBSP_RSPI_CS
#define PIN_XENSIV_BGT60TRXX_IRQ            CYBSP_RSPI_IRQ


#define XENSIV_BGT60TRXX_SPI_FREQUENCY      (25000000UL)

#define NUM_SAMPLES_PER_FRAME               (XENSIV_BGT60TRXX_CONF_NUM_SAMPLES_PER_CHIRP *\
                                             XENSIV_BGT60TRXX_CONF_NUM_CHIRPS_PER_FRAME *\
                                             XENSIV_BGT60TRXX_CONF_NUM_RX_ANTENNAS)

#define GPIO_INTERRUPT_PRIORITY             (6)

#define RADAR_PACKET_HEADER_LEN             DATA_FRAME_HEADER_LEN
#define RADAR_PACKET_PAYLOAD_LEN            (NUM_SAMPLES_PER_FRAME * sizeof(uint16_t))
#define RADAR_PACKET_TOTAL_LEN              (RADAR_PACKET_HEADER_LEN + RADAR_PACKET_PAYLOAD_LEN)
#define RADAR_PACKET_CRC_OFFSET             DATA_FRAME_CRC_OFFSET
#define CRC32_POLYNOMIAL                    (0xEDB88320UL)
#define FREERTOS_TICKS_TO_US(ticks)         ((uint64_t)(ticks) * (uint64_t)portTICK_PERIOD_MS * 1000ULL)
#define RADAR_FRAME_WAIT_TIMEOUT_MS         (5000u)
#define RADAR_FIFO_ERROR_LOG_INTERVAL       (10u)
#define RADAR_ACQUIRE_LOG_INTERVAL_FRAMES   (30u)

/*******************************************************************************
 * Global Variables
 ******************************************************************************/
TaskHandle_t radar_task_handle = NULL;

static cyhal_spi_t spi_obj;
static xensiv_bgt60trxx_mtb_t bgt60_obj;
static uint16_t bgt60_buffer[NUM_SAMPLES_PER_FRAME] __attribute__((aligned(2)));
static uint8_t radar_packet_buffer[RADAR_PACKET_TOTAL_LEN] __attribute__((aligned(4)));

static uint32_t frame_num = 0;
static volatile bool radar_stream_enabled = false;
static volatile uint32_t radar_irq_count = 0u;
static publisher_data_t udp_data = {
    .data = radar_packet_buffer,
    .cmd =  RADAR_DATA_COMMAND,
    .length = RADAR_PACKET_TOTAL_LEN
};
static publisher_data_t * publisher_msg = &udp_data;
static bool test_mode = false;

static void write_u16_le(uint8_t *dst, uint16_t value);
static void write_u32_le(uint8_t *dst, uint32_t value);
static void write_u64_le(uint8_t *dst, uint64_t value);
static uint32_t crc32_update(uint32_t crc, const uint8_t *data, uint32_t length);
static void radar_build_udp_packet(uint32_t current_frame_num,
                                   uint64_t timestamp_us,
                                   const uint16_t *samples);
static uint32_t radar_fstat_register(void);
static void log_radar_timeout_diagnostics(void);

/*******************************************************************************
* Function Name: xensiv_bgt60trxx_interrupt_handler
********************************************************************************
* Summary:
* This is the interrupt handler to react on sensor indicating the availability
* of new data
*    1. Notifies radar task that there is an interrupt from the sensor
*
* Parameters:
*  args : pointer to pass parameters to callback
*  event: gpio event
* Return:
*  none
*
*******************************************************************************/
#if defined(CYHAL_API_VERSION) && (CYHAL_API_VERSION >= 2)
static void xensiv_bgt60trxx_interrupt_handler(void *args, cyhal_gpio_event_t event)
#else
static void xensiv_bgt60trxx_interrupt_handler(void *args, cyhal_gpio_irq_event_t event)
#endif
{
    CY_UNUSED_PARAMETER(args);
    CY_UNUSED_PARAMETER(event);

    BaseType_t xHigherPriorityTaskWoken = pdFALSE;

    radar_irq_count++;
    vTaskNotifyGiveFromISR(radar_task_handle, &xHigherPriorityTaskWoken);

    /* Context switch needed? */
    portYIELD_FROM_ISR(xHigherPriorityTaskWoken);
}

/*******************************************************************************
* Function Name: init_sensor
********************************************************************************
* Summary:
* This function configures the SPI interface, initializes radar and interrupt
* service routine to indicate the availability of radar data.
*
* Parameters:
*  void
*
* Return:
*  Success or error
*
*******************************************************************************/
static int32_t init_sensor(void)
{
    if (cyhal_spi_init(&spi_obj,
                       PIN_XENSIV_BGT60TRXX_SPI_MOSI,
                       PIN_XENSIV_BGT60TRXX_SPI_MISO,
                       PIN_XENSIV_BGT60TRXX_SPI_SCLK,
                       NC,
                       NULL,
                       8,
                       CYHAL_SPI_MODE_00_MSB,
                       false) != CY_RSLT_SUCCESS)
    {
        printf("ERROR: cyhal_spi_init failed\n");
        return RESULT_ERROR;
    }

    /* Reduce drive strength to improve EMI */
    Cy_GPIO_SetSlewRate(CYHAL_GET_PORTADDR(PIN_XENSIV_BGT60TRXX_SPI_MOSI), CYHAL_GET_PIN(PIN_XENSIV_BGT60TRXX_SPI_MOSI), CY_GPIO_SLEW_FAST);
    Cy_GPIO_SetDriveSel(CYHAL_GET_PORTADDR(PIN_XENSIV_BGT60TRXX_SPI_MOSI), CYHAL_GET_PIN(PIN_XENSIV_BGT60TRXX_SPI_MOSI), CY_GPIO_DRIVE_1_8);
    Cy_GPIO_SetSlewRate(CYHAL_GET_PORTADDR(PIN_XENSIV_BGT60TRXX_SPI_SCLK), CYHAL_GET_PIN(PIN_XENSIV_BGT60TRXX_SPI_SCLK), CY_GPIO_SLEW_FAST);
    Cy_GPIO_SetDriveSel(CYHAL_GET_PORTADDR(PIN_XENSIV_BGT60TRXX_SPI_SCLK), CYHAL_GET_PIN(PIN_XENSIV_BGT60TRXX_SPI_SCLK), CY_GPIO_DRIVE_1_8);

    /* Set the data rate to 25 Mbps */
    if (cyhal_spi_set_frequency(&spi_obj, XENSIV_BGT60TRXX_SPI_FREQUENCY) != CY_RSLT_SUCCESS)
    {
        printf("ERROR: cyhal_spi_set_frequency failed\n");
        return RESULT_ERROR;
    }



    /* Wait LDO stable */
    (void)cyhal_system_delay_ms(5);

    if (xensiv_bgt60trxx_mtb_init(&bgt60_obj,
                                  &spi_obj,
                                  PIN_XENSIV_BGT60TRXX_SPI_CSN,
                                  CYBSP_RXRES_L,
                                  register_list,
                                  XENSIV_BGT60TRXX_CONF_NUM_REGS) != CY_RSLT_SUCCESS)
    {
        printf("ERROR: xensiv_bgt60trxx_mtb_init failed\n");
        return RESULT_ERROR;
    }

    if (xensiv_bgt60trxx_mtb_interrupt_init(&bgt60_obj,
                                            NUM_SAMPLES_PER_FRAME,
                                            PIN_XENSIV_BGT60TRXX_IRQ,
                                            GPIO_INTERRUPT_PRIORITY,
                                            xensiv_bgt60trxx_interrupt_handler,
                                            NULL) != CY_RSLT_SUCCESS)
    {
        printf("ERROR: xensiv_bgt60trxx_mtb_interrupt_init failed\n");
        return RESULT_ERROR;
    }

    return RESULT_SUCCESS;
}

static uint32_t radar_fstat_register(void)
{
    switch (xensiv_bgt60trxx_get_device(&bgt60_obj.dev))
    {
        case XENSIV_DEVICE_BGT60UTR11:
            return XENSIV_BGT60TRXX_REG_FSTAT_UTR11;
        case XENSIV_DEVICE_BGT60TR13C:
        case XENSIV_DEVICE_BGT60UTR13D:
        default:
            return XENSIV_BGT60TRXX_REG_FSTAT_TR13C;
    }
}

static void log_radar_timeout_diagnostics(void)
{
    uint32_t main_reg = 0u;
    uint32_t stat1_reg = 0u;
    uint32_t fstat_reg = 0u;
    int32_t main_result = xensiv_bgt60trxx_get_reg(&bgt60_obj.dev,
                                                   XENSIV_BGT60TRXX_REG_MAIN,
                                                   &main_reg);
    int32_t stat1_result = xensiv_bgt60trxx_get_reg(&bgt60_obj.dev,
                                                    XENSIV_BGT60TRXX_REG_STAT1,
                                                    &stat1_reg);
    int32_t fstat_result = xensiv_bgt60trxx_get_reg(&bgt60_obj.dev,
                                                    radar_fstat_register(),
                                                    &fstat_reg);
    uint32_t sensor_frame_count =
        (stat1_reg & XENSIV_BGT60TRXX_REG_STAT1_FRAME_CNT_MSK) >>
        XENSIV_BGT60TRXX_REG_STAT1_FRAME_CNT_POS;

    /* 同时观察雷达内部帧计数和外部 IRQ，可快速区分传感器与中断链路故障。 */
    printf("Radar timeout: frame_num=%" PRIu32
           " irq_count=%" PRIu32
           " irq_level=%u sensor_frame_count=%" PRIu32
           " main=0x%06" PRIx32 " stat1=0x%06" PRIx32
           " fstat=0x%06" PRIx32 " read_result=%" PRId32 "/%" PRId32 "/%" PRId32 "\n",
           frame_num,
           radar_irq_count,
           cyhal_gpio_read(PIN_XENSIV_BGT60TRXX_IRQ) ? 1u : 0u,
           sensor_frame_count,
           main_reg,
           stat1_reg,
           fstat_reg,
           main_result,
           stat1_result,
           fstat_result);
}

static void write_u16_le(uint8_t *dst, uint16_t value)
{
    dst[0] = (uint8_t)(value & 0xffu);
    dst[1] = (uint8_t)((value >> 8) & 0xffu);
}

static void write_u32_le(uint8_t *dst, uint32_t value)
{
    dst[0] = (uint8_t)(value & 0xffu);
    dst[1] = (uint8_t)((value >> 8) & 0xffu);
    dst[2] = (uint8_t)((value >> 16) & 0xffu);
    dst[3] = (uint8_t)((value >> 24) & 0xffu);
}

static void write_u64_le(uint8_t *dst, uint64_t value)
{
    for (uint32_t idx = 0; idx < 8u; idx++)
    {
        dst[idx] = (uint8_t)((value >> (idx * 8u)) & 0xffu);
    }
}

static uint32_t crc32_update(uint32_t crc, const uint8_t *data, uint32_t length)
{
    for (uint32_t byte_idx = 0; byte_idx < length; byte_idx++)
    {
        crc ^= data[byte_idx];
        for (uint32_t bit_idx = 0; bit_idx < 8u; bit_idx++)
        {
            if ((crc & 1u) != 0u)
            {
                crc = (crc >> 1u) ^ CRC32_POLYNOMIAL;
            }
            else
            {
                crc >>= 1u;
            }
        }
    }

    return crc;
}

static void radar_build_udp_packet(uint32_t current_frame_num,
                                   uint64_t timestamp_us,
                                   const uint16_t *samples)
{
    uint8_t *payload = &radar_packet_buffer[RADAR_PACKET_HEADER_LEN];

    write_u32_le(&radar_packet_buffer[0], DATA_FRAME_MAGIC);
    write_u16_le(&radar_packet_buffer[4], (uint16_t)RADAR_PACKET_HEADER_LEN);
    write_u16_le(&radar_packet_buffer[6], DATA_FRAME_VERSION);
    write_u16_le(&radar_packet_buffer[8], DATA_FRAME_SENSOR_ID_RADAR_EXTERNAL);
    write_u16_le(&radar_packet_buffer[10], DATA_FRAME_FLAGS_NONE);
    write_u64_le(&radar_packet_buffer[12], timestamp_us);
    write_u32_le(&radar_packet_buffer[20], current_frame_num);
    write_u32_le(&radar_packet_buffer[24], XENSIV_BGT60TRXX_CONF_SAMPLE_RATE);
    write_u32_le(&radar_packet_buffer[28], RADAR_PACKET_PAYLOAD_LEN);
    write_u32_le(&radar_packet_buffer[RADAR_PACKET_CRC_OFFSET], 0u);

    /* UDP payload 固定为 uint16 小端原始雷达采样，云端按帧头描述解析。 */
    for (uint32_t sample_idx = 0; sample_idx < NUM_SAMPLES_PER_FRAME; sample_idx++)
    {
        write_u16_le(&payload[sample_idx * sizeof(uint16_t)], samples[sample_idx]);
    }

    /* CRC 覆盖 header 中 crc 字段之前的内容和 payload，云端按相同规则校验。 */
    uint32_t crc = 0xffffffffu;
    crc = crc32_update(crc, radar_packet_buffer, RADAR_PACKET_CRC_OFFSET);
    crc = crc32_update(crc, payload, RADAR_PACKET_PAYLOAD_LEN);
    crc ^= 0xffffffffu;
    write_u32_le(&radar_packet_buffer[RADAR_PACKET_CRC_OFFSET], crc);
}
/*******************************************************************************
 * Function Name: test_radar_spi_data_1rx
 *******************************************************************************
 * Summary:
 *  This function takes radar input data and verifies it for 1 rx antenna with
 *  generated test data.
 *
 * Parameters:
 *   samples : pointer to hold frame buffer containing samples
 *
 * Return:
 *   error
 *
 ******************************************************************************/
static void test_radar_spi_data_1rx(const uint16_t *samples)
{
    static uint32_t frame_idx = 0;
    static uint16_t test_word = XENSIV_BGT60TRXX_INITIAL_TEST_WORD;

    /* Check received data */
    for (int32_t sample_idx = 0; sample_idx < NUM_SAMPLES_PER_FRAME; ++sample_idx)
    {
        if ((sample_idx % XENSIV_BGT60TRXX_CONF_NUM_RX_ANTENNAS) == 0)
        {
            if (test_word != samples[sample_idx])
            {
                printf("Frame %" PRIu32 " error detected. "
                       "Expected: %" PRIu16 ". "
                       "Received: %" PRIu16 "\n",
                       frame_idx, test_word, samples[sample_idx]);
                CY_ASSERT(false);
            }
        }

        // Generate next test_word
        test_word = xensiv_bgt60trxx_get_next_test_word(test_word);
    }

    sprintf((char *)publisher_msg->data, "Frame %" PRIu32 " received correctly", frame_idx);
    publisher_msg->length = strlen((const char *) publisher_msg->data);

    /* Send message back to publish queue. */
    xQueueSendToBack(radar_data_queue, &publisher_msg, 0 );

    frame_idx++;
}

/*******************************************************************************
 * Function Name: radar_task
 *******************************************************************************
 * Summary:
 *
 *   Initializes radar sensor, create configuration task and continuously
 *   process data acquired from radar.
 *
 * Parameters:
 *   pvParameters: thread
 *
 * Return:
 *   none
 ******************************************************************************/
void radar_task(void *pvParameters)
{

    (void)pvParameters;
    uint32_t fifo_error_count = 0u;
    uint32_t fifo_read_attempt_count = 0u;


    if (init_sensor() != RESULT_SUCCESS)
    {
        CY_ASSERT(0);
    }

    printf("Radar sensor initialized: device=%d fifo_words=%u samples_per_frame=%u irq_level=%u\n",
           (int)xensiv_bgt60trxx_get_device(&bgt60_obj.dev),
           (unsigned int)xensiv_bgt60trxx_get_fifo_size(&bgt60_obj.dev),
           (unsigned int)NUM_SAMPLES_PER_FRAME,
           cyhal_gpio_read(PIN_XENSIV_BGT60TRXX_IRQ) ? 1u : 0u);

    /**
     * Create task for radar configuration. Configuration parameters come from
     * udp client task.
     */
    if (pdPASS != xTaskCreate(radar_config_task,
                              RADAR_CONFIG_TASK_NAME,
                              RADAR_CONFIG_TASK_STACK_SIZE,
                              NULL,
                              RADAR_CONFIG_TASK_PRIORITY,
                              &radar_config_task_handle))
    {
        printf("Failed to create Radar config task!\n");
        CY_ASSERT(0);
    }

    printf("Radar device initialized successfully. Waiting for start from UDP client...\n\n");

    for (;;)
    {
        uint32_t notification_count = ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(RADAR_FRAME_WAIT_TIMEOUT_MS));
        if (notification_count == 0u)
        {
            if (radar_stream_enabled)
            {
                log_radar_timeout_diagnostics();
            }
            continue;
        }

        fifo_read_attempt_count++;
        if (fifo_read_attempt_count <= 3u)
        {
            printf("Radar FIFO read begin. attempt=%" PRIu32
                   " notifications=%" PRIu32 " irq_count=%" PRIu32 "\n",
                   fifo_read_attempt_count,
                   notification_count,
                   radar_irq_count);
        }

        int32_t fifo_result = xensiv_bgt60trxx_get_fifo_data(&bgt60_obj.dev,
                                                             bgt60_buffer,
                                                             NUM_SAMPLES_PER_FRAME);
        if (fifo_read_attempt_count <= 3u)
        {
            printf("Radar FIFO read end. attempt=%" PRIu32
                   " result=%" PRId32 "\n",
                   fifo_read_attempt_count,
                   fifo_result);
        }
        if (fifo_result == XENSIV_BGT60TRXX_STATUS_OK)
        {
            fifo_error_count = 0u;
            if(!test_mode)
            {
                frame_num++;
                uint64_t timestamp_us = FREERTOS_TICKS_TO_US(xTaskGetTickCount());

                if ((frame_num == 1u) ||
                    ((frame_num % RADAR_ACQUIRE_LOG_INTERVAL_FRAMES) == 0u))
                {
                    printf("Radar frame acquired. sequence_id=%" PRIu32
                           " irq_count=%" PRIu32 "\n",
                           frame_num,
                           radar_irq_count);
                }

                radar_build_udp_packet(frame_num, timestamp_us, bgt60_buffer);
                if (frame_num == 1u)
                {
                    printf("Radar first packet built. length=%u\n",
                           (unsigned int)RADAR_PACKET_TOTAL_LEN);
                }
                publisher_msg->length = RADAR_PACKET_TOTAL_LEN;
                publisher_msg->cmd = RADAR_DATA_COMMAND;

                /* Send message back to publish queue. */
                BaseType_t queue_result = xQueueSendToBack(radar_data_queue,
                                                            &publisher_msg,
                                                            0);
                if ((frame_num == 1u) || (queue_result != pdPASS))
                {
                    printf("Radar frame queue result=%ld sequence_id=%" PRIu32 "\n",
                           (long)queue_result,
                           frame_num);
                }
            }
            else
            {
                test_radar_spi_data_1rx(bgt60_buffer);
            }

        }
        else
        {
            fifo_error_count++;
            if ((fifo_error_count == 1u) ||
                ((fifo_error_count % RADAR_FIFO_ERROR_LOG_INTERVAL) == 0u))
            {
                printf("Failed to read radar FIFO. error=%" PRId32 " count=%" PRIu32 "\n",
                       fifo_result,
                       fifo_error_count);
            }
        }
    }
}
/*******************************************************************************
 * Function Name: radar_start
 *******************************************************************************
 * Summary:
 *   to start/stop radar device.
 *
 * Parameters:
 *   start : start/stop value for radar device
 *
 * Return:
 *   error
 ******************************************************************************/
int32_t radar_start(bool start)
{
    int32_t result = xensiv_bgt60trxx_start_frame(&bgt60_obj.dev, start);
    if (result != XENSIV_BGT60TRXX_STATUS_OK)
    {
        printf("Failed to %s radar frame acquisition. error=%" PRId32 "\n",
               start ? "start" : "stop",
               result);
        return RESULT_ERROR;
    }

    radar_stream_enabled = start;
    printf("Radar frame acquisition %s.\n", start ? "started" : "stopped");

    return RESULT_SUCCESS;
}
/*******************************************************************************
 * Function Name: radar_enable_test_mode
 *******************************************************************************
 * Summary:
 *   Starting/stopping radar test mode.
 *
 * Parameters:
 *   start : start/stop value for radar device in test mode
 *
 * Return:
 *   error
 ******************************************************************************/
int32_t radar_enable_test_mode(bool start)
{
    /* Enable sensor data test mode. The data received on antenna RX1 will be overwritten by
       a deterministic sequence of data generated by the test pattern generator */
    if (xensiv_bgt60trxx_enable_data_test_mode(&bgt60_obj.dev, start) != XENSIV_BGT60TRXX_STATUS_OK)
    {
        return RESULT_ERROR;
    }

    test_mode = start;
    return RESULT_SUCCESS;
}

uint32_t radar_get_frame_num(void)
{
    return frame_num;
}

/* [] END OF FILE */
