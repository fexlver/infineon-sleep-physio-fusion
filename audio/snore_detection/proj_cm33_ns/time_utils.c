/*
 * time_utils.c
 *
 * 时间工具函数实现
 * 提供 Unix timestamp 与 Cypress RTC 时间结构之间的转换功能
 */

#include "time_utils.h"
#include "cy_rtc.h"
#include <time.h>
#include <stdint.h>
#include <stdio.h>

static const uint32_t day_of_week_map[] = {
    CY_RTC_SUNDAY,
    CY_RTC_MONDAY,
    CY_RTC_TUESDAY,
    CY_RTC_WEDNESDAY,
    CY_RTC_THURSDAY,
    CY_RTC_FRIDAY,
    CY_RTC_SATURDAY
};

static const uint32_t month_map[] = {
    CY_RTC_JANUARY,
    CY_RTC_FEBRUARY,
    CY_RTC_MARCH,
    CY_RTC_APRIL,
    CY_RTC_MAY,
    CY_RTC_JUNE,
    CY_RTC_JULY,
    CY_RTC_AUGUST,
    CY_RTC_SEPTEMBER,
    CY_RTC_OCTOBER,
    CY_RTC_NOVEMBER,
    CY_RTC_DECEMBER
};

cy_rslt_t timestamp_to_rtc_config(int64_t timestamp, cy_stc_rtc_config_t *rtc_config) {
	if (rtc_config == NULL) {
		return CY_RSLT_TYPE_ERROR;
	}
	time_t unix_time = (time_t)(timestamp + TZ_OFFSET_HOUR * 3600);
	struct tm *time_info = gmtime(&unix_time);
	
	if (time_info == NULL) {
		return CY_RSLT_TYPE_ERROR;
	}
	
	rtc_config->sec = (uint32_t)time_info->tm_sec;
	rtc_config->min = (uint32_t)time_info->tm_min;
	rtc_config->hour = (uint32_t)time_info->tm_hour;
	rtc_config->amPm = (time_info->tm_hour < 12) ? CY_RTC_AM : CY_RTC_PM;
	rtc_config->hrFormat = CY_RTC_24_HOURS;
	
	if (time_info->tm_wday < 7) {
		rtc_config->dayOfWeek = day_of_week_map[time_info->tm_wday];
	} else {
		rtc_config->dayOfWeek = CY_RTC_SUNDAY;
	}
	
	rtc_config->date = (uint32_t)time_info->tm_mday;
	
	if (time_info->tm_mon < 12) {
		rtc_config->month = month_map[time_info->tm_mon];
	} else {
		rtc_config->month = CY_RTC_JANUARY;
	}
	
	rtc_config->year = (uint32_t)(time_info->tm_year - 100);
	
	return CY_RSLT_SUCCESS;
}

void rtc_config_to_timestamp(int64_t* timestamp, cy_stc_rtc_config_t *rtc_config) {
    if (!timestamp || !rtc_config) {
        return;
    }
    struct tm time_info;
    time_info.tm_sec  = rtc_config->sec;
    time_info.tm_min  = rtc_config->min;
    time_info.tm_hour = rtc_config->hour;
    time_info.tm_mday = rtc_config->date;
    time_info.tm_mon  = rtc_config->month - 1;
    time_info.tm_year = rtc_config->year + 100;
    time_info.tm_isdst = 0;
    *timestamp = (mktime(&time_info) - TZ_OFFSET_HOUR * 3600) * 1000;
}
