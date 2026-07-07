/*******************************************************************************
* File Name: secure_http_client.h
*
* Description: This file contains configuration parameters for the secure HTTP
* client along with the HTML page that the client will host.
*
* Related Document: See README.md
********************************************************************************
* (c) 2024-2025, Infineon Technologies AG, or an affiliate of Infineon Technologies AG. All rights reserved.
*******************************************************************************/

#ifndef SECURE_HTTP_CLIENT_H_
#define SECURE_HTTP_CLIENT_H_

#include "FreeRTOS.h"
#include <task.h>
#include <stdint.h>
#include "cy_http_client_api.h"
#include "cy_wcm.h"
#include "cybsp.h"
#include "cy_network_mw_core.h"

#define TEST_INFO( x )                           (printf x)

#define WIFI_SSID                                "YOUR_WIFI_SSID"
#define WIFI_PASSWORD                            "YOUR_WIFI_PASSWORD"

#define WIFI_SECURITY_TYPE                       CY_WCM_SECURITY_WPA2_AES_PSK
#define MAX_WIFI_RETRY_COUNT                     (3U)
#define APP_INFO(x)                do { printf("Info: "); printf x; } while(0);
#define ERR_INFO(x)                do { printf("Error: "); printf x; } while(0);
#define PRINT_AND_ASSERT(result, msg, args...)   \
                                     do                                 \
                                     {                                  \
                                         if (CY_RSLT_SUCCESS != result) \
                                         {                              \
                                             ERR_INFO((msg, ## args));  \
                                             CY_ASSERT(0);              \
                                         }                              \
                                     } while(0);
#define HTTP_PORT                                (8080U)
#define HTTP_SERVER_HOST                        "192.168.1.100"
#define TRANSPORT_SEND_RECV_TIMEOUT_MS           (5000U)
#define HTTP_GET_BUFFER_LENGTH                   (2048U)

#define WIFI_CONN_RETRY_INTERVAL_MSEC            (1000U)
#define HTTP_RECONNECT_INTERVAL_MSEC             (10000U)
#define HTTP_REQUEST_RANGE_END                   (-1)
#define HTTP_REQUEST_RANGE_START                 (0U)
#define NUM_HTTP_HEADERS                         (2U)
#define HTTP_REQUEST_HEADER_LEN                  (512U)

/*******************************************************************************
* Function Prototypes
*******************************************************************************/
void https_client_task(void *arg);
void fetch_https_client_method(cy_http_client_method_t method, const char * path, 
									const char * req_body, cy_http_client_response_t * resp_body);
cy_rslt_t fetch_https_client_binary_method(cy_http_client_method_t method,
                                           const char *path,
                                           const uint8_t *payload,
                                           uint32_t payload_len,
                                           const char *content_type,
                                           cy_http_client_response_t *resp_body);

#endif /* SECURE_HTTP_CLIENT_H_ */

/* [] END OF FILE */
