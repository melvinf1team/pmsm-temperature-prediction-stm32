#ifndef PREPROCESS_EWMA_H
#define PREPROCESS_EWMA_H

#include <stdbool.h>
#include <stdint.h>

#define PREPROCESS_EWMA_SAMPLE_PERIOD_MS   100U
#define PREPROCESS_EWMA_SPAN_COUNT         4U

/* Signals, in the order of the output vector. The first eleven are the
 * 55-feature contract of pretraitement/preprocess_logs_ewma.py
 * (AI_Model/feature_order.txt); i_s2 = i_s * i_s is appended for the thermal
 * model of pretraitement/preprocess_logs_thermal.py. */
typedef enum
{
  PREPROCESS_EWMA_SIGNAL_DS18B20_TEMP_C = 0,
  PREPROCESS_EWMA_SIGNAL_MOTOR_UD_V,
  PREPROCESS_EWMA_SIGNAL_MOTOR_UQ_V,
  PREPROCESS_EWMA_SIGNAL_MOTOR_SPEED_MECH_RPM,
  PREPROCESS_EWMA_SIGNAL_MOTOR_ID_A,
  PREPROCESS_EWMA_SIGNAL_MOTOR_IQ_A,
  PREPROCESS_EWMA_SIGNAL_U_S,
  PREPROCESS_EWMA_SIGNAL_I_S,
  PREPROCESS_EWMA_SIGNAL_S_EL,
  PREPROCESS_EWMA_SIGNAL_SPEED_CURRENT,
  PREPROCESS_EWMA_SIGNAL_SPEED_POWER,
  PREPROCESS_EWMA_SIGNAL_I_S2,
  PREPROCESS_EWMA_SIGNAL_COUNT
} PreprocessEwmaSignal_t;

/* Each signal gives its instantaneous value, then one EWMA per span. */
#define PREPROCESS_EWMA_FEATURES_PER_SIGNAL (1U + PREPROCESS_EWMA_SPAN_COUNT)
#define PREPROCESS_EWMA_OUTPUT_COUNT \
  ((uint32_t)PREPROCESS_EWMA_SIGNAL_COUNT * PREPROCESS_EWMA_FEATURES_PER_SIGNAL)
/* The 55-feature contract: the first eleven signals. */
#define PREPROCESS_EWMA_BASE_OUTPUT_COUNT \
  ((uint32_t)PREPROCESS_EWMA_SIGNAL_I_S2 * PREPROCESS_EWMA_FEATURES_PER_SIGNAL)
/* ds18b20_temp_c (ambient) and its 4 EWMAs: the first block of the output vector. */
#define PREPROCESS_EWMA_AMBIENT_FEATURE_COUNT PREPROCESS_EWMA_FEATURES_PER_SIGNAL

/* Output index of the instantaneous value of a signal, and of its EWMA number
 * span_index (0: span 6600, 1: 16800, 2: 31800, 3: 47400 at 10 Hz). */
#define PREPROCESS_EWMA_RAW_INDEX(signal) \
  ((uint32_t)(signal) * PREPROCESS_EWMA_FEATURES_PER_SIGNAL)
#define PREPROCESS_EWMA_INDEX(signal, span_index) \
  (PREPROCESS_EWMA_RAW_INDEX(signal) + 1U + (uint32_t)(span_index))

typedef struct
{
  float ds18b20_temp_c;
  float motor_ud_v;
  float motor_uq_v;
  float motor_speed_mech_rpm;
  float motor_id_a;
  float motor_iq_a;
} PreprocessEwmaInput_t;

/* Double-precision state: float32 loses alpha * (x - m) increments for long spans. */
typedef struct
{
  double mean[PREPROCESS_EWMA_SIGNAL_COUNT][PREPROCESS_EWMA_SPAN_COUNT];
  double old_weight[PREPROCESS_EWMA_SIGNAL_COUNT][PREPROCESS_EWMA_SPAN_COUNT];
  bool initialized[PREPROCESS_EWMA_SIGNAL_COUNT][PREPROCESS_EWMA_SPAN_COUNT];
} PreprocessEwmaContext_t;

void PreprocessEwma_Reset(PreprocessEwmaContext_t *context);

bool PreprocessEwma_Process(
  PreprocessEwmaContext_t *context,
  const PreprocessEwmaInput_t *input,
  float output[PREPROCESS_EWMA_OUTPUT_COUNT]);

#endif /* PREPROCESS_EWMA_H */
