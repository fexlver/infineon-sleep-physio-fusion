################################################################################
# \file Makefile
# \version 1.0
#
# \brief
# Makefile for configuring the Cortex-M33 core project
#
################################################################################
# \copyright
# (c) 2025, Infineon Technologies AG, or an affiliate of Infineon
# Technologies AG.  SPDX-License-Identifier: Apache-2.0
# 
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
# 
#     http://www.apache.org/licenses/LICENSE-2.0
# 
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
################################################################################

include ../common.mk

################################################################################
# Basic Configuration
################################################################################

APPNAME=proj_cm33_ns

VERBOSE=

NN_TYPE=int8x8

NN_INFERENCE_ENGINE=tflm

################################################################################
# Advanced Configuration
################################################################################

COMPONENTS+=

EXCLUDE_DIRS+=mtb_shared/cJSON/tests
EXCLUDE_DIRS+=mtb_shared/cJSON/v1.7.15/tests
EXCLUDE_DIRS+=mtb_shared/ml-tflite-micro/tensorflow/lite/tools
EXCLUDE_DIRS+=mtb_shared/ml-tflite-micro/tensorflow/lite/experimental/microfrontend/lib/fft/tests

CORE=CM33
CORE_NAME=CM33_0

SOURCES+= ../shared/shared_memory.c
SOURCES+= ../shared/log_utils.c

DEFINES=CY_RETARGET_IO_CONVERT_LF_TO_CRLF
DEFINES+=TF_LITE_STRIP_ERROR_STRINGS
# Disable WHD internal UART prints to keep the serial console focused on app events.
DEFINES+=WHD_PRINT_DISABLE

MBEDTLSFLAGS = MBEDTLS_USER_CONFIG_FILE='"configs/mbedtls_user_config.h"'
DEFINES+=$(MBEDTLSFLAGS)

DEFINES+=CYBSP_WIFI_CAPABLE CY_RTOS_AWARE
DEFINES+=MBEDTLS_CONFIG_FILE='"mbedtls/mbedtls_config.h"'
DEFINES+=MBEDTLS_PSA_CRYPTO_CONFIG_FILE='"configs/ifx_psa_crypto_config.h"'
DEFINES+=HTTP_DO_NOT_USE_CUSTOM_CONFIG
DEFINES += MQTT_DO_NOT_USE_CUSTOM_CONFIG

# --- 核心组件 ---
COMPONENTS+=FREERTOS
COMPONENTS+=FREERTOS_NTZ
COMPONENTS+=LWIP
COMPONENTS+=MBEDTLS

# --- 网络与连接组件 ---
COMPONENTS+=WIFI_MW_CORE
COMPONENTS+=WIFI_HOST_DRIVER
COMPONENTS+=CY_NETWORK
COMPONENTS+=wifi-connection-manager

# --- 应用层组件 ---
COMPONENTS+=HTTP_CLIENT
COMPONENTS+=SECURE_SOCKETS
COMPONENTS+=cJSON
COMPONENTS+=ABSTRACTION_RTOS

INCLUDES+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/abstraction-rtos/release-v1.12.0/include
INCLUDES+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/freertos/latest-v10.X/Source/portable/COMPONENT_CM33/TOOLCHAIN_GCC_ARM/COMPONENT_FREERTOS_NTZ
INCLUDES+= ../shared

ifeq (cm33, $(ML_DEEPCRAFT_CPU))
COMPONENTS+=NNLITE2
INCLUDES+=$(SEARCH_cmsis)/COMPONENT_CMSIS_NN/Include

ifeq (tflm, $(NN_INFERENCE_ENGINE))
COMPONENTS+=ML_TFLM
DEFINES+=TF_LITE_STATIC_MEMORY
endif

DEFINES+=ML_DEEPCRAFT_CM33
DEFINES+=CY_ML_MODEL_MEM=.cy_sram_code
COMPONENTS+=CMSIS_DSP
else
# CM55 负责音频采集和模型推理，CM33_NS 只负责联网和上传。
# 排除旧的 CM33 音频和模型文件，避免误依赖不存在的 model.h。
CY_IGNORE+=./audio.c
CY_IGNORE+=./model
endif

CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/CMSIS-DSP/v1.10.1/Testing
CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/CMSIS-DSP/v1.10.1/Examples
CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/CMSIS-DSP/v1.10.1/Source/ControlFunctions
CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/CMSIS-DSP/v1.10.1/PythonWrapper
CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/CMSIS-DSP/v1.10.1/ComputeLibrary
CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/CMSIS-DSP/v1.10.1/Scripts
CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/CMSIS-DSP/v1.10.1/SDFTools
CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/CMSIS-DSP/v1.10.1/cmsisdsp
CY_IGNORE+=$(SEARCH_cmsis)/COMPONENT_CMSIS_DSP/Source
# 排除 CMSIS-DSP 聚合源文件，避免与同目录下的单个算法源文件重复定义。
CY_IGNORE+=$(wildcard $(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/CMSIS-DSP/v1.10.1/Source/*/*Functions*.c)
CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/CMSIS-DSP/v1.10.1/Source/CommonTables/CommonTables.c
CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/cJSON/v1.7.15/tests
CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/cJSON/v1.7.15/fuzzing
CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/cJSON/v1.7.15/test.c
CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/aws-iot-device-sdk-embedded-C/202103.00/libraries/aws/ota-for-aws-iot-embedded-sdk
CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/aws-iot-device-sdk-port/release-v2.7.0/source/ota

ifeq (cm33, $(ML_DEEPCRAFT_CPU))
ifeq (float, $(NN_TYPE))
COMPONENTS+=ML_FLOAT32
endif
ifeq (int8x8, $(NN_TYPE))
COMPONENTS+=ML_INT8x8
endif
endif

VFP_SELECT+=hardfp

CFLAGS+=

CXXFLAGS+=

ASFLAGS+=

LDFLAGS+=

LDLIBS+=

LINKER_SCRIPT=

PREBUILD=

POSTBUILD=

################################################################################
# Paths
################################################################################

CY_APP_PATH=

CY_GETLIBS_SHARED_PATH=../..

CY_GETLIBS_SHARED_NAME=mtb_shared

include $(CY_TOOLS_DIR)/make/start.mk
