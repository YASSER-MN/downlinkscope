/*
 * config.h - switches of the Semtech files in third_party/semtech.
 *
 * The Makefile of sx1302_hal writes this file. Here all the debug texts of the
 * hardware layer are off: the bench uses no function that talks to a radio.
 */
#ifndef DLS_BENCH_GATEWAY_CONFIG_H
#define DLS_BENCH_GATEWAY_CONFIG_H

#define LIBLORAGW_VERSION "2.1.0"

#define DEBUG_AUX 0
#define DEBUG_COM 0
#define DEBUG_MCU 0
#define DEBUG_I2C 0
#define DEBUG_REG 0
#define DEBUG_HAL 0
#define DEBUG_GPS 0
#define DEBUG_RAD 0
#define DEBUG_CAL 0
#define DEBUG_LBT 0
#define DEBUG_SX1302 0
#define DEBUG_FTIME 0

#endif
