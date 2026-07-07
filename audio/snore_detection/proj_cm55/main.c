/*******************************************************************************
* File Name: main.c
*
* Description: This is the main application file for snore detection on CM55.
*
* Related Document: See README.md
*
********************************************************************************
* (c) 2025, Infineon Technologies AG, or an affiliate of Infineon
* Technologies AG. All rights reserved.
*******************************************************************************/

/*******************************************************************************
* Header File
*******************************************************************************/

#include "LED.h"
#include "cybsp.h"
#include <stdbool.h>
#include <stdio.h>

#include "stdlib.h"
#include "retarget_io_init.h"
#include "audio.h"
#include "log_utils.h"
#include "app_version.h"
#include "shared_memory.h"

/*******************************************************************************
* Function Prototypes
*******************************************************************************/
static cy_rslt_t system_init(void);
static void cm55_ml_deepcraft_task(void);

/*******************************************************************************
* Function Name: main
********************************************************************************
* Summary:
*  This is the main function. It initializes the system on the CM55 CPU
*  and starts the snore detection task.
*******************************************************************************/
int main(void)
{
    cy_rslt_t result;

    result = cybsp_init();

    if (CY_RSLT_SUCCESS != result)
    {
        CY_ASSERT(0);
    }

    __enable_irq();

    cm55_ml_deepcraft_task();
}

static cy_rslt_t system_init(void)
{
    cy_rslt_t result;

    IMAI_init();

    result = pdm_init();

    return result;
}

static void cm55_ml_deepcraft_task(void)
{
    cy_rslt_t result;

    init_retarget_io();

    LOG_INFO("CM55", "SYSTEM", "APP_VERSION", 0U,
             "app_name=%s version=%s build_tag=%s compiled_date=\"%s\" compiled_time=\"%s\"",
             APP_NAME,
             APP_VERSION,
             APP_BUILD_TAG,
             APP_COMPILER_DATE,
             APP_COMPILER_TIME);

    shared_mem_attach();

    result = system_init();

    if(CY_RSLT_SUCCESS != result)
    {
        LOG_ERROR("CM55", "SYSTEM", "INIT_FAIL", 0U,
                  "reason=pdm_or_model_init_failed result=%lu",
                  (unsigned long)result);
        while(1);
    }

    LOG_INFO("CM55", "SYSTEM", "INIT_OK", 0U,
             "audio_sample_rate=%lu channels=%lu event_duration_ms=%lu event_bytes=%lu model_core=CM55",
             (unsigned long)SHARED_AUDIO_SAMPLE_RATE_HZ,
             (unsigned long)SHARED_AUDIO_CHANNELS,
             (unsigned long)(SHARED_AUDIO_DURATION_SECONDS * 1000UL),
             (unsigned long)SHARED_AUDIO_BYTES);

    for (;;)
    {
        pdm_data_process();
    }
}

/* [] END OF FILE */
