#ifndef APP_CONFIG_H
#define APP_CONFIG_H

/* 1: embedded inference, output D6T;prediction;TB-200S load setpoint (A);
 *    DS18B20 temperature;ambient reference (26 min EWMA of the DS18B20).
 * 0: Serial Emulator, output the model inputs (55, 50, or 20 features). */
#ifndef APP_NEAI_MODEL_ENABLED
#define APP_NEAI_MODEL_ENABLED  1U
#endif

#if ((APP_NEAI_MODEL_ENABLED != 0U) && (APP_NEAI_MODEL_ENABLED != 1U))
#error "APP_NEAI_MODEL_ENABLED must be 0 or 1"
#endif

/* Target of the NanoEdge AI library in AI_Model:
 * - APP_NEAI_TARGET_ABSOLUTE: absolute D6T temperature from the 55 features
 *   (pretraitement/preprocess_logs_ewma.py);
 * - APP_NEAI_TARGET_DELTA: rise D6T - ds18b20_temp_c from the 50 electrical
 *   features (pretraitement/preprocess_logs_delta.py); output ds18b20_temp_c +
 *   predicted rise;
 * - APP_NEAI_TARGET_THERMAL: rise D6T - EWMA(ds18b20_temp_c, span 31800) from
 *   the 20 loss-related EWMAs (pretraitement/preprocess_logs_thermal.py);
 *   output EWMA(ds18b20_temp_c) + predicted rise.
 * It must match the library in AI_Model: the build stops otherwise. The
 * current library is the 20-feature thermal Ridge model. */
#define APP_NEAI_TARGET_ABSOLUTE  0U
#define APP_NEAI_TARGET_DELTA     1U
#define APP_NEAI_TARGET_THERMAL   2U

#ifndef APP_NEAI_TARGET
#define APP_NEAI_TARGET  2U
#endif

#if ((APP_NEAI_TARGET != APP_NEAI_TARGET_ABSOLUTE) && \
     (APP_NEAI_TARGET != APP_NEAI_TARGET_DELTA) && \
     (APP_NEAI_TARGET != APP_NEAI_TARGET_THERMAL))
#error "APP_NEAI_TARGET must be APP_NEAI_TARGET_ABSOLUTE, _DELTA, or _THERMAL"
#endif

#endif /* APP_CONFIG_H */
