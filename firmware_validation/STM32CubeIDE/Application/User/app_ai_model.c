#include "app_ai_model.h"
#include "app_config.h"

#include <math.h>
#include <string.h>

#if APP_NEAI_MODEL_ENABLED
#include "NanoEdgeAI.h"

_Static_assert(NEAI_INPUT_SIGNAL_LENGTH == 1,
               "The NEAI model must use one sample per axis");
_Static_assert(NEAI_INPUT_AXIS_NUMBER == APP_AI_MODEL_INPUT_COUNT,
               "The NEAI model must accept 55 features (APP_NEAI_TARGET_ABSOLUTE), "
               "50 features (APP_NEAI_TARGET_DELTA), or 20 features "
               "(APP_NEAI_TARGET_THERMAL): check APP_NEAI_TARGET in app_config.h");
#endif

#if APP_NEAI_TARGET == APP_NEAI_TARGET_THERMAL
/* Same order as MODEL_SIGNALS in pretraitement/preprocess_logs_thermal.py;
 * each signal gives its 4 EWMAs, shortest span first. */
static const PreprocessEwmaSignal_t
  app_ai_model_thermal_signals[APP_AI_MODEL_THERMAL_SIGNAL_COUNT] =
{
  PREPROCESS_EWMA_SIGNAL_MOTOR_UQ_V,
  PREPROCESS_EWMA_SIGNAL_MOTOR_SPEED_MECH_RPM,
  PREPROCESS_EWMA_SIGNAL_I_S,
  PREPROCESS_EWMA_SIGNAL_S_EL,
  PREPROCESS_EWMA_SIGNAL_I_S2
};
#endif

static bool app_ai_model_ready = false;

#if APP_NEAI_MODEL_ENABLED
static float app_ai_model_input[APP_AI_MODEL_INPUT_COUNT];

static bool AppAiModel_IsFinite(float value)
{
  uint32_t bits;

  memcpy(&bits, &value, sizeof(bits));
  return (bits & 0x7F800000UL) != 0x7F800000UL;
}
#endif

void AppAiModel_SelectInputs(
  const float features[PREPROCESS_EWMA_OUTPUT_COUNT],
  float inputs[APP_AI_MODEL_INPUT_COUNT])
{
  if ((features == NULL) || (inputs == NULL))
  {
    return;
  }

#if APP_NEAI_TARGET == APP_NEAI_TARGET_THERMAL
  size_t input_index = 0U;

  for (size_t signal = 0U; signal < APP_AI_MODEL_THERMAL_SIGNAL_COUNT; signal++)
  {
    for (size_t span = 0U; span < PREPROCESS_EWMA_SPAN_COUNT; span++)
    {
      inputs[input_index++] =
        features[PREPROCESS_EWMA_INDEX(app_ai_model_thermal_signals[signal], span)];
    }
  }
#elif APP_NEAI_TARGET == APP_NEAI_TARGET_DELTA
  memcpy(inputs,
         &features[PREPROCESS_EWMA_AMBIENT_FEATURE_COUNT],
         APP_AI_MODEL_INPUT_COUNT * sizeof(float));
#else
  memcpy(inputs, features, APP_AI_MODEL_INPUT_COUNT * sizeof(float));
#endif
}

void AppAiModel_Init(void)
{
#if APP_NEAI_MODEL_ENABLED
  char *runtime_id = neai_get_id();
  bool dimensions_match =
    (neai_get_input_signal_size() == NEAI_INPUT_SIGNAL_LENGTH) &&
    (neai_get_axis_number() == NEAI_INPUT_AXIS_NUMBER);
  bool identity_matches =
    (runtime_id != NULL) && (strcmp(runtime_id, NEAI_ID) == 0);

  app_ai_model_ready = dimensions_match && identity_matches &&
                       (neai_extrapolation_init() == NEAI_OK);
#else
  app_ai_model_ready = false;
#endif
}

bool AppAiModel_Predict(
  const float features[PREPROCESS_EWMA_OUTPUT_COUNT],
  float ds18b20_temp_c,
  float *predicted_temperature_c)
{
  if ((features == NULL) || (predicted_temperature_c == NULL))
  {
    return false;
  }

  *predicted_temperature_c = NAN;

  if (!app_ai_model_ready)
  {
    return false;
  }

#if APP_NEAI_MODEL_ENABLED
#if APP_NEAI_TARGET == APP_NEAI_TARGET_THERMAL
  /* A finite ds18b20_temp_c also means that its EWMA has been initialized. */
  float ambient_reference_c = features[APP_AI_MODEL_AMBIENT_REF_INDEX];
#elif APP_NEAI_TARGET == APP_NEAI_TARGET_DELTA
  float ambient_reference_c = ds18b20_temp_c;
#endif

#if APP_NEAI_TARGET != APP_NEAI_TARGET_ABSOLUTE
  /* The rise is useless without the ambient temperature it is added to. */
  if (!AppAiModel_IsFinite(ds18b20_temp_c) ||
      !AppAiModel_IsFinite(ambient_reference_c))
  {
    return false;
  }
#endif

  AppAiModel_SelectInputs(features, app_ai_model_input);

  if ((neai_extrapolation(app_ai_model_input, predicted_temperature_c) != NEAI_OK) ||
      !AppAiModel_IsFinite(*predicted_temperature_c))
  {
    *predicted_temperature_c = NAN;
    return false;
  }

#if APP_NEAI_TARGET != APP_NEAI_TARGET_ABSOLUTE
  *predicted_temperature_c += ambient_reference_c;
#else
  (void)ds18b20_temp_c;
#endif

  return true;
#else
  (void)features;
  (void)ds18b20_temp_c;
  return false;
#endif
}
