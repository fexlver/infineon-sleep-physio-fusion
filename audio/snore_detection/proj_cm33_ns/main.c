/*******************************************************************************
* File Name: main.c
*
* Description: This is the main application file which initializes the BSP,
* LPTimer, RTC and creates an HTTPS Client task and starts the RTOS scheduler.
*
* Related Document: See README.md
*
********************************************************************************
* (c) 2024-2025, Infineon Technologies AG, or an affiliate of Infineon Technologies AG. All rights reserved.
*******************************************************************************/

/*******************************************************************************
* Header Files
*******************************************************************************/
#include "cy_result.h"
#include "secure_http_client.h"
#include "FreeRTOS.h"
#include "cyabs_rtos.h"
#include "cyabs_rtos_impl.h"
#include <task.h>
#include "retarget_io_init.h"
#include "cy_time.h"
#include "log_utils.h"
#include "app_version.h"
#include "shared_memory.h"
#include "board_config.h"

/*******************************************************************************
* Macros
*******************************************************************************/

#define HTTPS_CLIENT_TASK_STACK_SIZE        (10U * 1024U)
#define HTTPS_CLIENT_TASK_PRIORITY          (3U)
#define IPC_PIPE_INIT_TASK_STACK_SIZE       (10U * 1024U)
#define IPC_PIPE_INIT_TASK_PRIORITY          (2U)

#define CM55_BOOT_WAIT_TIME_US              (10U)
#define LPTIMER_0_WAIT_TIME_USEC            (62U)
#define APP_LPTIMER_INTERRUPT_PRIORITY      (2U)

#define CM55_APP_BOOT_ADDR                (CYMEM_CM33_0_m55_nvm_START + \
                                           CYBSP_MCUBOOT_HEADER_SIZE)

/*******************************************************************************
* Global Variables
********************************************************************************/
static mtb_hal_lptimer_t lptimer_obj;
TaskHandle_t https_client_task_handle;
cy_rslt_t boot_http_task();
static mtb_hal_rtc_t rtc_obj;

/*******************************************************************************
* Function Definitions
*******************************************************************************/
static void lptimer_interrupt_handler(void)
{
    mtb_hal_lptimer_process_interrupt(&lptimer_obj);
}

static void setup_tickless_idle_timer(void)
{
    cy_stc_sysint_t lptimer_intr_cfg =
    {
        .intrSrc = CYBSP_CM33_LPTIMER_0_IRQ,
        .intrPriority = APP_LPTIMER_INTERRUPT_PRIORITY
    };

    cy_en_sysint_status_t interrupt_init_status =
                                    Cy_SysInt_Init(&lptimer_intr_cfg,
                                                    lptimer_interrupt_handler);

    if(CY_SYSINT_SUCCESS != interrupt_init_status)
    {
        handle_app_error();
    }

    NVIC_EnableIRQ(lptimer_intr_cfg.intrSrc);

    cy_en_mcwdt_status_t mcwdt_init_status =
                                    Cy_MCWDT_Init(CYBSP_CM33_LPTIMER_0_HW,
                                                &CYBSP_CM33_LPTIMER_0_config);

    if(CY_MCWDT_SUCCESS != mcwdt_init_status)
    {
        handle_app_error();
    }

    Cy_MCWDT_Enable(CYBSP_CM33_LPTIMER_0_HW,
                    CY_MCWDT_CTR_Msk, LPTIMER_0_WAIT_TIME_USEC);

    cy_rslt_t result = mtb_hal_lptimer_setup(&lptimer_obj,
                                            &CYBSP_CM33_LPTIMER_0_hal_config);

    if(CY_RSLT_SUCCESS != result)
    {
        handle_app_error();
    }

    cyabs_rtos_set_lptimer(&lptimer_obj);
}

static void setup_clib_support(void)
{
    Cy_RTC_Init(&CYBSP_RTC_config);
    Cy_RTC_SetDateAndTime(&CYBSP_RTC_config);
    mtb_clib_support_init(&rtc_obj);
}

int main(void)
{
    cy_rslt_t result;

    result = cybsp_init();

    if (CY_RSLT_SUCCESS != result)
    {
        handle_app_error();
    }

    setup_clib_support();
    setup_tickless_idle_timer();
	
    init_retarget_io();
    board_config_init();

	LOG_INFO("CM33_NS", "SYSTEM", "BOOT_START", 0U,
             "message=cm33_ready");
    LOG_INFO("CM33_NS", "SYSTEM", "APP_VERSION", 0U,
             "app_name=%s version=%s build_tag=%s compiled_date=\"%s\" compiled_time=\"%s\"",
             APP_NAME,
             APP_VERSION,
             APP_BUILD_TAG,
             APP_COMPILER_DATE,
             APP_COMPILER_TIME);
    LOG_INFO("CM33_NS", "SYSTEM", "APP_CONFIG", 0U,
             "wifi_ssid=%s http_server=%s http_port=%lu",
             board_config_wifi_ssid(),
             board_config_backend_host(),
             (unsigned long)board_config_backend_port());
	shared_mem_owner_init();

    __enable_irq();

    LOG_INFO("CM33_NS", "SYSTEM", "CM55_BOOT", 0U,
             "boot_addr=0x%08lx wait_us=%lu",
             (unsigned long)CM55_APP_BOOT_ADDR,
             (unsigned long)CM55_BOOT_WAIT_TIME_US);
    Cy_SysEnableCM55(MXCM55, CM55_APP_BOOT_ADDR, CM55_BOOT_WAIT_TIME_US);

	result = boot_http_task();

    if( pdPASS == result )
    {
        vTaskStartScheduler();
    }

    handle_app_error();
}

cy_rslt_t boot_http_task() {
    cy_rslt_t result = xTaskCreate(https_client_task, "HTTPS Client",
                HTTPS_CLIENT_TASK_STACK_SIZE, NULL,
                HTTPS_CLIENT_TASK_PRIORITY, &https_client_task_handle);
    LOG_INFO("CM33_NS", "SYSTEM", "HTTPS_TASK_CREATE", 0U,
             "result=%lu stack_bytes=%lu priority=%lu",
             (unsigned long)result,
             (unsigned long)HTTPS_CLIENT_TASK_STACK_SIZE,
             (unsigned long)HTTPS_CLIENT_TASK_PRIORITY);
	return result;
}
/* [] END OF FILE */
