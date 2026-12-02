#ifndef APP_AI_MODEL_H
#define APP_AI_MODEL_H

#include "app_config.h"
#include "preprocess_ewma.h"

#include <stdbool.h>

/* Model inputs taken from the preprocessing vector:
 * - absolute model: the 55-feature contract;
 * - rise model: the same without its DS18B20 block (50 features);
 * - thermal model: the 4 EWMAs of motor_uq_v, motor_speed_mech_rpm, i_s, S_el,
 *   and i_s2 (20 features, AI_Model/feature_order_thermal.txt). */
#if APP_NEAI_TARGET == APP_NEAI_TARGET_THERMAL
#define APP_AI_MODEL_THERMAL_SIGNAL_COUNT  5U
#define APP_AI_MODEL_INPUT_COUNT \
  (APP_AI_MODEL_THERMAL_SIGNAL_COUNT * PREPROCESS_EWMA_SPAN_COUNT)
#elif APP_NEAI_TARGET == APP_NEAI_TARGET_DELTA
#define APP_AI_MODEL_INPUT_COUNT \
  (PREPROCESS_EWMA_BASE_OUTPUT_COUNT - PREPROCESS_EWMA_AMBIENT_FEATURE_COUNT)
#else
#define APP_AI_MODEL_INPUT_COUNT  PREPROCESS_EWMA_BASE_OUTPUT_COUNT
#endif

/* Ambient reference of the thermal model: EWMA of ds18b20_temp_c with the
 * third span (31800 at 10 Hz, time constant about 26 min). Must equal
 * AMBIENT_REF_SPAN_INDEX in pretraitement/preprocess_logs_thermal.py, the
 * value the library was trained with. */
#define APP_AI_MODEL_AMBIENT_REF_SPAN_INDEX  2U
#define APP_AI_MODEL_AMBIENT_REF_INDEX \
  PREPROCESS_EWMA_INDEX(PREPROCESS_EWMA_SIGNAL_DS18B20_TEMP_C, \
                        APP_AI_MODEL_AMBIENT_REF_SPAN_INDEX)

void AppAiModel_Init(void);

/* Copy the APP_AI_MODEL_INPUT_COUNT model inputs out of the preprocessing
 * vector, in the order of the training files. Also used by the Serial Emulator. */
void AppAiModel_SelectInputs(
  const float features[PREPROCESS_EWMA_OUTPUT_COUNT],
  float inputs[APP_AI_MODEL_INPUT_COUNT]);

/* The rise and thermal models predict a rise added to an ambient temperature:
 * ds18b20_temp_c for the rise model, its EWMA (features) for the thermal model.
 * Both fail if the current ds18b20_temp_c is not finite, as the training rows
 * without a DS18B20 reading were dropped. The absolute model ignores it. */
bool AppAiModel_Predict(
  const float features[PREPROCESS_EWMA_OUTPUT_COUNT],
  float ds18b20_temp_c,
  float *predicted_temperature_c);

#endif /* APP_AI_MODEL_H */
