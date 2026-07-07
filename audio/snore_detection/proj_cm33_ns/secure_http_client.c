/*******************************************************************************
* File Name: secure_http_client.c
*
* Description: This file contains the necessary functions to start the HTTPS
* client and send GET, POST, and PUT request to the HTTPS client.
*
* Related Document: See README.md
********************************************************************************
* (c) 2024-2025, Infineon Technologies AG, or an affiliate of Infineon Technologies AG. All rights reserved.
*******************************************************************************/

#include "cy_result.h"
#include "cy_syslib.h"
#include "cybsp.h"
#include "cy_secure_sockets.h"
#include "cy_tls.h"
#include "cy_wcm.h"
#include "cy_wcm_error.h"
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "secure_http_client.h"
#include "cy_http_client_api.h"
#include "secure_keys.h"
#include "lwip/ip_addr.h"
#include <FreeRTOS.h>
#include <task.h>
#include "board_config.h"
#include "retarget_io_init.h"
#include "shared_memory.h"
#include "service.h"
#include "log_utils.h"
#include "app_version.h"

/*******************************************************************************
* Macros
*******************************************************************************/
#define LAST_INDEX                                   (1U)
#define MEMSET_VAL                                   (0U)
#define UART_RESULT_SUCCESS                          (1U)
#define APP_SDIO_INTERRUPT_PRIORITY                  (7U)
#define APP_HOST_WAKE_INTERRUPT_PRIORITY             (2U)
#define APP_SDIO_FREQUENCY_HZ                        (25000000U)
#define SDHC_SDIO_64BYTES_BLOCK                      (64U)
#define INITIAL_VALUE                                (0U)

/*******************************************************************************
* Global Variables
********************************************************************************/
static cy_awsport_ssl_credentials_t security_config;
static cy_awsport_server_info_t server_info;
static uint8_t http_get_buffer[HTTP_GET_BUFFER_LENGTH];
static cy_wcm_ip_address_t ip_addr;
static cy_http_client_t https_client;
static mtb_hal_sdio_t sdio_instance;
static cy_stc_sd_host_context_t sdhc_host_context;
static cy_wcm_config_t wcm_config;
volatile static bool server_is_connected = false;
static bool http_client_is_initialized = false;

#if (CY_CFG_PWR_SYS_IDLE_MODE == CY_CFG_PWR_MODE_DEEPSLEEP)
static cy_stc_syspm_callback_params_t sdcardDSParams =
{
        .context   = &sdhc_host_context,
        .base      = CYBSP_WIFI_SDIO_HW
};

static cy_stc_syspm_callback_t sdhcDeepSleepCallbackHandler =
{
    .callback           = Cy_SD_Host_DeepSleepCallback,
    .skipMode           = SYSPM_SKIP_MODE,
    .type               = CY_SYSPM_DEEPSLEEP,
    .callbackParams     = &sdcardDSParams,
    .prevItm            = NULL,
    .nextItm            = NULL,
    .order              = SYSPM_CALLBACK_ORDER
};
#endif

/*******************************************************************************
* Function Prototypes
*******************************************************************************/
void fetch_https_client_method(cy_http_client_method_t method, const char * path, 
											const char * req_body, cy_http_client_response_t * resp_body);
static void disconnect_callback_handler(cy_http_client_t handle,
                                 cy_http_client_disconn_type_t type, void *args);
static cy_rslt_t send_http_request(cy_http_client_t handle,
                            cy_http_client_method_t method, const char *pPath,
                            const uint8_t *request_body, uint32_t request_body_len,
                            const char *content_type, cy_http_client_response_t *response);
static cy_rslt_t configure_https_client(void);
static cy_rslt_t create_https_client_handle(void);
static cy_rslt_t wifi_connect(void);
static cy_rslt_t connect_to_server();
static uint64_t cm33_log_time_ms(void);

static uint64_t cm33_log_time_ms(void)
{
    return (uint64_t)xTaskGetTickCount() * (uint64_t)portTICK_PERIOD_MS;
}

/*******************************************************************************
* Function Definitions
*******************************************************************************/

static void sdio_interrupt_handler(void)
{
    mtb_hal_sdio_process_interrupt(&sdio_instance);
}

static void host_wake_interrupt_handler(void)
{
    mtb_hal_gpio_process_interrupt(&wcm_config.wifi_host_wake_pin);
}

static void app_sdio_init(void)
{
    cy_rslt_t result;
    mtb_hal_sdio_cfg_t sdio_hal_cfg;
    cy_stc_sysint_t sdio_intr_cfg =
    {
        .intrSrc = CYBSP_WIFI_SDIO_IRQ,
        .intrPriority = APP_SDIO_INTERRUPT_PRIORITY
    };

    cy_stc_sysint_t host_wake_intr_cfg =
    {
        .intrSrc = CYBSP_WIFI_HOST_WAKE_IRQ,
        .intrPriority = APP_HOST_WAKE_INTERRUPT_PRIORITY
    };

    cy_en_sysint_status_t interrupt_init_status = Cy_SysInt_Init(&sdio_intr_cfg,
            sdio_interrupt_handler);

    if(CY_SYSINT_SUCCESS != interrupt_init_status)
    {
        handle_app_error();
    }

    NVIC_EnableIRQ(CYBSP_WIFI_SDIO_IRQ);

    result = mtb_hal_sdio_setup(&sdio_instance, &CYBSP_WIFI_SDIO_sdio_hal_config,
            NULL, &sdhc_host_context);

    if(CY_RSLT_SUCCESS != result)
    {
        handle_app_error();
    }

    Cy_SD_Host_Enable(CYBSP_WIFI_SDIO_HW);
    Cy_SD_Host_Init(CYBSP_WIFI_SDIO_HW, CYBSP_WIFI_SDIO_sdio_hal_config.host_config,
            &sdhc_host_context);
    Cy_SD_Host_SetHostBusWidth(CYBSP_WIFI_SDIO_HW, CY_SD_HOST_BUS_WIDTH_4_BIT);
    sdio_hal_cfg.frequencyhal_hz = APP_SDIO_FREQUENCY_HZ;
    sdio_hal_cfg.block_size = SDHC_SDIO_64BYTES_BLOCK;

    mtb_hal_sdio_configure(&sdio_instance, &sdio_hal_cfg);

    mtb_hal_gpio_setup(&wcm_config.wifi_wl_pin, CYBSP_WIFI_WL_REG_ON_PORT_NUM,
            CYBSP_WIFI_WL_REG_ON_PIN);

    mtb_hal_gpio_setup(&wcm_config.wifi_host_wake_pin,
            CYBSP_WIFI_HOST_WAKE_PORT_NUM, CYBSP_WIFI_HOST_WAKE_PIN);

    cy_en_sysint_status_t interrupt_init_status_host_wake =
            Cy_SysInt_Init(&host_wake_intr_cfg, host_wake_interrupt_handler);

    if(CY_SYSINT_SUCCESS != interrupt_init_status_host_wake)
    {
        handle_app_error();
    }

    NVIC_EnableIRQ(CYBSP_WIFI_HOST_WAKE_IRQ);
}

static cy_rslt_t wifi_connect(void)
{
	LOG_INFO("CM33_NS", "WIFI", "WCM_INIT_START", cm33_log_time_ms(),
             "ssid=%s security=WPA2_AES", board_config_wifi_ssid());
    cy_rslt_t result = CY_RSLT_SUCCESS;
    uint32_t retry_count = INITIAL_VALUE;
    cy_wcm_connect_params_t connect_param = (cy_wcm_connect_params_t)
    {
        .ap_credentials =  {{INITIAL_VALUE}},
        .BSSID =  {INITIAL_VALUE},
        .static_ip_settings = NULL,
        .band =  (cy_wcm_wifi_band_t)INITIAL_VALUE,
        .itwt_profile = CY_WCM_ITWT_PROFILE_NONE
    };

#if (CY_CFG_PWR_SYS_IDLE_MODE == CY_CFG_PWR_MODE_DEEPSLEEP)
    Cy_SysPm_RegisterCallback(&sdhcDeepSleepCallbackHandler);
#endif

    app_sdio_init();

    wcm_config.interface = CY_WCM_INTERFACE_TYPE_STA;
    wcm_config.wifi_interface_instance = &sdio_instance;

    result = cy_wcm_init(&wcm_config);

    if (CY_RSLT_SUCCESS == result)
    {
        LOG_INFO("CM33_NS", "WIFI", "WCM_INIT_OK", cm33_log_time_ms(),
                 "interface=STA");
        strncpy((char *)connect_param.ap_credentials.SSID,
                board_config_wifi_ssid(),
                sizeof(connect_param.ap_credentials.SSID) - 1U);
        strncpy((char *)connect_param.ap_credentials.password,
                board_config_wifi_password(),
                sizeof(connect_param.ap_credentials.password) - 1U);
        connect_param.ap_credentials.security = WIFI_SECURITY_TYPE;
        LOG_INFO("CM33_NS", "WIFI", "JOIN_START", cm33_log_time_ms(),
                 "ssid=%s max_retries=%lu", connect_param.ap_credentials.SSID,
                 (unsigned long)MAX_WIFI_RETRY_COUNT);

        for (retry_count = INITIAL_VALUE; retry_count < MAX_WIFI_RETRY_COUNT;
                retry_count++)
        {
            result = cy_wcm_connect_ap(&connect_param, &ip_addr);

            if (CY_RSLT_SUCCESS == result)
            {
                LOG_INFO("CM33_NS", "WIFI", "JOIN_OK", cm33_log_time_ms(),
                         "ssid=%s", connect_param.ap_credentials.SSID);

                if (CY_WCM_IP_VER_V4 == ip_addr.version)
                {
                    LOG_INFO("CM33_NS", "WIFI", "IP_ASSIGNED", cm33_log_time_ms(),
                             "ip=%s version=IPv4",
                             ip4addr_ntoa((const ip4_addr_t *)&ip_addr.ip.v4));
                }
                else if (CY_WCM_IP_VER_V6 == ip_addr.version)
                {
                    LOG_INFO("CM33_NS", "WIFI", "IP_ASSIGNED", cm33_log_time_ms(),
                             "ip=%s version=IPv6",
                             ip6addr_ntoa((const ip6_addr_t *)&ip_addr.ip.v6));
                }

                break;
            }

            LOG_WARN("CM33_NS", "WIFI", "JOIN_RETRY", cm33_log_time_ms(),
                     "retry=%lu ssid=%s", (unsigned long)(retry_count + 1U),
                     connect_param.ap_credentials.SSID);
        }
    }
    else
    {
        LOG_ERROR("CM33_NS", "WIFI", "WCM_INIT_FAIL", cm33_log_time_ms(),
                  "result=%lu", (unsigned long)result);
        handle_app_error();
    }

    return result;
}

static void disconnect_callback_handler(cy_http_client_t handle,
        cy_http_client_disconn_type_t type, void *args)
{
    LOG_WARN("CM33_NS", "HTTP", "DISCONNECTED", cm33_log_time_ms(),
             "handle=%p type=%d", handle, type);

    /*
     * 断开事件只清理网络连接，不删除 HTTP client 对象。
     * client 对象在任务生命周期内复用，后续有音频事件时再重新 connect。
     */
    if (handle != NULL)
    {
        cy_http_client_disconnect(handle);
    }
	server_is_connected = false;
}

static cy_rslt_t send_http_request(cy_http_client_t handle,
        cy_http_client_method_t method, const char *pPath,
        const uint8_t *request_body, uint32_t request_body_len,
        const char *content_type, cy_http_client_response_t *response)
{
    cy_http_client_request_header_t request;
    cy_http_client_header_t headers[NUM_HTTP_HEADERS];
    cy_rslt_t http_status = CY_RSLT_SUCCESS;
    const uint8_t empty_json[] = "{}";

    if (content_type == NULL)
    {
        content_type = "application/json";
    }

    request.buffer = http_get_buffer;
    request.buffer_len = HTTP_GET_BUFFER_LENGTH;
    request.headers_len = HTTP_REQUEST_HEADER_LEN;
    request.method = method;
    request.range_end = HTTP_REQUEST_RANGE_END;
    request.range_start = HTTP_REQUEST_RANGE_START;
    request.resource_path = pPath;
    headers[0].field = "Content-Type";
    headers[0].field_len = sizeof("Content-Type")-LAST_INDEX;
    headers[0].value = (char *)content_type;
    headers[0].value_len = strlen(content_type);

    headers[1].field = "Connection";
    headers[1].field_len = sizeof("Connection")-LAST_INDEX;
    headers[1].value = (char *)"keep-alive";
    headers[1].value_len = sizeof("keep-alive")-LAST_INDEX;

    http_status = cy_http_client_write_header(handle, &request, headers,
            NUM_HTTP_HEADERS);

    if(CY_RSLT_SUCCESS != http_status)
    {
        LOG_ERROR("CM33_NS", "HTTP", "WRITE_HEADER_FAIL", cm33_log_time_ms(),
                  "method=%d path=%s result=%lu", request.method, pPath,
                  (unsigned long)http_status);
    }
    else
    {
		if (request_body == NULL)
        {
            request_body = empty_json;
            request_body_len = strlen((const char *)empty_json);
        }

        http_status = cy_http_client_send(handle, &request,
                (uint8_t *)request_body, request_body_len, response);

        if(CY_RSLT_SUCCESS != http_status)
        {
            LOG_ERROR("CM33_NS", "HTTP", "SEND_FAIL", cm33_log_time_ms(),
                      "method=%d path=%s payload_bytes=%lu result=%lu",
                      request.method, pPath, (unsigned long)request_body_len,
                      (unsigned long)http_status);
        }
        else
        {
            if ( CY_HTTP_CLIENT_METHOD_HEAD != method )
            {
            }
        }
    }

    return http_status;
}

static cy_rslt_t configure_https_client(void)
{
    cy_rslt_t result = CY_RSLT_SUCCESS;

    if (http_client_is_initialized)
    {
        return CY_RSLT_SUCCESS;
    }

    result = cy_http_client_init();

    if(CY_RSLT_SUCCESS != result)
    {
        LOG_ERROR("CM33_NS", "HTTP", "CLIENT_INIT_FAIL", cm33_log_time_ms(),
                  "result=%lu", (unsigned long)result);
        return result;
    }

    http_client_is_initialized = true;
    return result;
}

static cy_rslt_t create_https_client_handle(void)
{
    cy_rslt_t result = CY_RSLT_SUCCESS;
    cy_http_disconnect_callback_t http_cb;
    ( void ) memset( &security_config, MEMSET_VAL, sizeof( security_config ) );
    ( void ) memset( &server_info, MEMSET_VAL, sizeof( server_info ) );

    server_info.host_name = board_config_backend_host();
    server_info.port = board_config_backend_port();

    http_cb = disconnect_callback_handler;

    result = cy_http_client_create(NULL, &server_info, http_cb,
            NULL, &https_client);
    
    if(CY_RSLT_SUCCESS != result)
    {
        LOG_ERROR("CM33_NS", "HTTP", "CLIENT_CREATE_FAIL", cm33_log_time_ms(),
                  "host=%s port=%lu result=%lu", board_config_backend_host(),
                  (unsigned long)board_config_backend_port(), (unsigned long)result);
    }

    return result;
}

cy_rslt_t connect_to_server() {
	cy_rslt_t result = CY_RSLT_TYPE_ERROR;

    result = configure_https_client();
    if (CY_RSLT_SUCCESS != result)
    {
        return result;
    }

    if (https_client == NULL)
    {
        result = create_https_client_handle();
        if (CY_RSLT_SUCCESS != result)
        {
            return result;
        }
    }

	for(int i = 0; i < 5; i++) {
	    result = cy_http_client_connect(https_client, TRANSPORT_SEND_RECV_TIMEOUT_MS,
	                                     TRANSPORT_SEND_RECV_TIMEOUT_MS);
	    if(CY_RSLT_SUCCESS != result) {
            LOG_WARN("CM33_NS", "HTTP", "CONNECT_RETRY", cm33_log_time_ms(),
                     "host=%s port=%lu retry=%d max_retries=5 result=%lu",
                     board_config_backend_host(), (unsigned long)board_config_backend_port(), i + 1,
                     (unsigned long)result);
	    } else {
			server_is_connected = true;
            LOG_INFO("CM33_NS", "HTTP", "CONNECT_OK", cm33_log_time_ms(),
                     "host=%s port=%lu keep_alive=1",
                     board_config_backend_host(), (unsigned long)board_config_backend_port());
			return CY_RSLT_SUCCESS;
		}

		vTaskDelay(WIFI_CONN_RETRY_INTERVAL_MSEC);
	}

    LOG_ERROR("CM33_NS", "HTTP", "CONNECT_FAIL", cm33_log_time_ms(),
              "host=%s port=%lu retries=5", board_config_backend_host(),
              (unsigned long)board_config_backend_port());

    if (https_client != NULL)
    {
        cy_http_client_disconnect(https_client);
        cy_http_client_delete(https_client);
        https_client = NULL;
    }

    server_is_connected = false;
	return CY_RSLT_TYPE_ERROR;
}

void https_client_task(void *arg)
{
	LOG_INFO("CM33_NS", "SYSTEM", "HTTPS_TASK_START", cm33_log_time_ms(),
             "server=%s port=%lu reconnect_interval_ms=%lu",
             board_config_backend_host(), (unsigned long)board_config_backend_port(),
             (unsigned long)HTTP_RECONNECT_INTERVAL_MSEC);
    LOG_INFO("CM33_NS", "SYSTEM", "APP_VERSION_VISIBLE", cm33_log_time_ms(),
             "app_name=%s version=%s build_tag=%s compiled_date=\"%s\" compiled_time=\"%s\"",
             APP_NAME,
             APP_VERSION,
             APP_BUILD_TAG,
             APP_COMPILER_DATE,
             APP_COMPILER_TIME);
    LOG_INFO("CM33_NS", "SYSTEM", "APP_CONFIG_VISIBLE", cm33_log_time_ms(),
             "wifi_ssid=%s http_server=%s http_port=%lu",
             board_config_wifi_ssid(),
             board_config_backend_host(),
             (unsigned long)board_config_backend_port());
    cy_rslt_t result = CY_RSLT_TYPE_ERROR;

    result = wifi_connect();
    PRINT_AND_ASSERT(result, "Wi-Fi connection failed.\n");

    result = configure_https_client();
    PRINT_AND_ASSERT(result, "Failed to configure the HTTPS client.\n");

	result = connect_to_server();
    if (CY_RSLT_SUCCESS == result)
    {
        LOG_INFO("CM33_NS", "HTTP", "PERSISTENT_CONNECTED", cm33_log_time_ms(),
                 "server=%s port=%lu", board_config_backend_host(),
                 (unsigned long)board_config_backend_port());
    }
    else
    {
        LOG_WARN("CM33_NS", "HTTP", "PERSISTENT_CONNECT_PENDING", cm33_log_time_ms(),
                 "server=%s port=%lu retry_in_ms=%lu",
                 board_config_backend_host(), (unsigned long)board_config_backend_port(),
                 (unsigned long)HTTP_RECONNECT_INTERVAL_MSEC);
    }

	sync_rtc();

    while(true)
    {
        if (!server_is_connected)
        {
            result = connect_to_server();
            if (CY_RSLT_SUCCESS == result)
            {
                LOG_INFO("CM33_NS", "HTTP", "PERSISTENT_RESTORED", cm33_log_time_ms(),
                         "server=%s port=%lu", board_config_backend_host(),
                         (unsigned long)board_config_backend_port());
            }
            else
            {
                vTaskDelay(HTTP_RECONNECT_INTERVAL_MSEC);
                continue;
            }
        }

		send_hachimitsu_log();

		vTaskDelay(50);
    }
}

void fetch_https_client_method(cy_http_client_method_t method, const char * path, 
									const char * req_body, cy_http_client_response_t * resp) {
    cy_rslt_t result = CY_RSLT_SUCCESS;
    const uint8_t *payload = (const uint8_t *)req_body;
    uint32_t payload_len = 0;

    if ((req_body != NULL) && (*req_body != '\0'))
    {
        payload_len = strlen(req_body);
    }

	result = send_http_request(https_client, method, path, payload, payload_len,
                               "application/json", resp);

    if(CY_RSLT_SUCCESS != result) {
        LOG_ERROR("CM33_NS", "HTTP", "JSON_REQUEST_FAIL", cm33_log_time_ms(),
                  "path=%s result=%lu", path, (unsigned long)result);
    }
    else {
        LOG_INFO("CM33_NS", "HTTP", "JSON_RESPONSE", cm33_log_time_ms(),
                 "path=%s body=%s", path, resp->body);
    }
}

cy_rslt_t fetch_https_client_binary_method(cy_http_client_method_t method,
                                           const char *path,
                                           const uint8_t *payload,
                                           uint32_t payload_len,
                                           const char *content_type,
                                           cy_http_client_response_t *resp)
{
    cy_rslt_t result = CY_RSLT_SUCCESS;

    if (!server_is_connected)
    {
        result = connect_to_server();
        if (CY_RSLT_SUCCESS != result)
        {
            LOG_ERROR("CM33_NS", "HTTP", "CONNECT_BEFORE_UPLOAD_FAIL", cm33_log_time_ms(),
                      "path=%s result=%lu", path, (unsigned long)result);
            return result;
        }

        LOG_INFO("CM33_NS", "HTTP", "CONNECT_BEFORE_UPLOAD_OK", cm33_log_time_ms(),
                 "path=%s", path);
    }

    result = send_http_request(https_client, method, path, payload,
                               payload_len, content_type, resp);

    if (CY_RSLT_SUCCESS != result)
    {
        LOG_ERROR("CM33_NS", "HTTP", "BINARY_REQUEST_FAIL", cm33_log_time_ms(),
                  "path=%s payload_bytes=%lu result=%lu close_connection=1",
                  path, (unsigned long)payload_len, (unsigned long)result);
        cy_http_client_disconnect(https_client);
        cy_http_client_delete(https_client);
        https_client = NULL;
        server_is_connected = false;
    }

    /*
     * 本项目是低频事件上传，上传结束后主动断开，避免空闲长连接被
     * Python 后端或 Wi-Fi 栈超时关闭后造成反复重连。
    */
    return result;
}

/* [] END OF FILE */
