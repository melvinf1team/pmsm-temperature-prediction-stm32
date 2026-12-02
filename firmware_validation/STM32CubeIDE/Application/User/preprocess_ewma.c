#include "preprocess_ewma.h"

#include <math.h>
#include <string.h>

static const uint32_t preprocess_ewma_spans[PREPROCESS_EWMA_SPAN_COUNT] =
{
  6600U,
  16800U,
  31800U,
  47400U
};

static bool PreprocessEwma_IsFinite(float value)
{
  uint32_t bits;

  memcpy(&bits, &value, sizeof(bits));
  return (bits & 0x7F800000UL) != 0x7F800000UL;
}

static void PreprocessEwma_BuildSignals(
  const PreprocessEwmaInput_t *input,
  float signals[PREPROCESS_EWMA_SIGNAL_COUNT])
{
  float u_s;
  float i_s;
  float apparent_power;

  signals[PREPROCESS_EWMA_SIGNAL_DS18B20_TEMP_C] = input->ds18b20_temp_c;
  signals[PREPROCESS_EWMA_SIGNAL_MOTOR_UD_V] = input->motor_ud_v;
  signals[PREPROCESS_EWMA_SIGNAL_MOTOR_UQ_V] = input->motor_uq_v;
  signals[PREPROCESS_EWMA_SIGNAL_MOTOR_SPEED_MECH_RPM] = input->motor_speed_mech_rpm;
  signals[PREPROCESS_EWMA_SIGNAL_MOTOR_ID_A] = input->motor_id_a;
  signals[PREPROCESS_EWMA_SIGNAL_MOTOR_IQ_A] = input->motor_iq_a;

  u_s = sqrtf((input->motor_ud_v * input->motor_ud_v) +
              (input->motor_uq_v * input->motor_uq_v));
  i_s = sqrtf((input->motor_id_a * input->motor_id_a) +
              (input->motor_iq_a * input->motor_iq_a));
  apparent_power = 1.5f * u_s * i_s;

  signals[PREPROCESS_EWMA_SIGNAL_U_S] = u_s;
  signals[PREPROCESS_EWMA_SIGNAL_I_S] = i_s;
  signals[PREPROCESS_EWMA_SIGNAL_S_EL] = apparent_power;
  signals[PREPROCESS_EWMA_SIGNAL_SPEED_CURRENT] = input->motor_speed_mech_rpm * i_s;
  signals[PREPROCESS_EWMA_SIGNAL_SPEED_POWER] = input->motor_speed_mech_rpm * apparent_power;
  /* Copper-loss proxy of the thermal model (pretraitement/preprocess_logs_thermal.py). */
  signals[PREPROCESS_EWMA_SIGNAL_I_S2] = i_s * i_s;
}

void PreprocessEwma_Reset(PreprocessEwmaContext_t *context)
{
  if (context != NULL)
  {
    memset(context, 0, sizeof(*context));
  }
}

bool PreprocessEwma_Process(
  PreprocessEwmaContext_t *context,
  const PreprocessEwmaInput_t *input,
  float output[PREPROCESS_EWMA_OUTPUT_COUNT])
{
  float signals[PREPROCESS_EWMA_SIGNAL_COUNT];
  size_t output_index = 0U;

  if ((context == NULL) || (input == NULL) || (output == NULL))
  {
    return false;
  }

  PreprocessEwma_BuildSignals(input, signals);

  for (size_t signal_index = 0U;
       signal_index < PREPROCESS_EWMA_SIGNAL_COUNT;
       signal_index++)
  {
    float value = signals[signal_index];
    bool value_is_valid = PreprocessEwma_IsFinite(value);

    output[output_index++] = value_is_valid ? value : 0.0f;

    for (size_t span_index = 0U;
         span_index < PREPROCESS_EWMA_SPAN_COUNT;
         span_index++)
    {
      double alpha = 2.0 / ((double)preprocess_ewma_spans[span_index] + 1.0);
      double old_weight_factor = 1.0 - alpha;

      if (context->initialized[signal_index][span_index])
      {
        context->old_weight[signal_index][span_index] *= old_weight_factor;

        if (value_is_valid)
        {
          double mean = context->mean[signal_index][span_index];
          double old_weight = context->old_weight[signal_index][span_index];

          if (mean != (double)value)
          {
            context->mean[signal_index][span_index] =
              ((old_weight * mean) + (alpha * (double)value)) /
              (old_weight + alpha);
          }

          context->old_weight[signal_index][span_index] = 1.0;
        }
      }
      else if (value_is_valid)
      {
        context->mean[signal_index][span_index] = (double)value;
        context->old_weight[signal_index][span_index] = 1.0;
        context->initialized[signal_index][span_index] = true;
      }

      output[output_index++] =
        context->initialized[signal_index][span_index]
          ? (float)context->mean[signal_index][span_index]
          : 0.0f;
    }
  }

  return output_index == PREPROCESS_EWMA_OUTPUT_COUNT;
}