################################################################################
# \file Makefile
# \version 1.0
#
# \brief
# Makefile for configuring the Cortex-M55 core project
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

APPNAME=proj_cm55

VERBOSE=

NN_TYPE=int8x8

NN_INFERENCE_ENGINE=tflm

################################################################################
# Advanced Configuration
################################################################################

COMPONENTS+=

DISABLE_COMPONENTS=

CORE=CM55
CORE_NAME=CM55_0
NPU=U55

SOURCES+= ../shared/shared_memory.c
SOURCES+= ../shared/log_utils.c

INCLUDES+= ../shared

DEFINES+=CY_RETARGET_IO_CONVERT_LF_TO_CRLF 

DEFINES+=ARM_MATH_DSP
DEFINES+=ARM_MATH_CM33

COMPONENTS+=U55 ML_FLOAT32
COMPONENTS+=CMSIS_DSP

ifeq (tflm, $(NN_INFERENCE_ENGINE))
COMPONENTS+=ML_TFLM
DEFINES+=TF_LITE_STATIC_MEMORY
endif

ifeq (cm55, $(ML_DEEPCRAFT_CPU))
DEFINES+=ML_DEEPCRAFT_CM55
DEFINES+=CY_ML_MODEL_MEM=.cy_socmem_data
DEFINES+=CY_ML_ARENA_MEM=.cy_socmem_data
COMPONENTS+=CMSIS_DSP
endif

ifeq (float, $(NN_TYPE))
COMPONENTS+=ML_FLOAT32
endif
ifeq (int8x8, $(NN_TYPE))
COMPONENTS+=ML_INT8x8
endif

VFP_SELECT+=hardfp

DEFINES+=COMPONENT_ML_FLOAT32

CFLAGS+= -flax-vector-conversions

CXXFLAGS+=

ASFLAGS+=

LDFLAGS+=

LDLIBS+=

LINKER_SCRIPT=

PREBUILD=

POSTBUILD=

CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/CMSIS-DSP/v1.10.1/Testing
CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/CMSIS-DSP/v1.10.1/Examples
CY_IGNORE+=$(CY_GETLIBS_SHARED_PATH)/$(CY_GETLIBS_SHARED_NAME)/CMSIS-DSP/v1.10.1/Source/ControlFunctions

ifeq ($(ML_DEEPCRAFT_CPU),cm33)
CY_IGNORE+=./model/model.c
CY_IGNORE+=./audio.c
endif

################################################################################
# Paths
################################################################################

CY_APP_PATH=

CY_GETLIBS_SHARED_PATH=../..

CY_GETLIBS_SHARED_NAME=mtb_shared

include $(CY_TOOLS_DIR)/make/start.mk
