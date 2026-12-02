/* Real D6T driver against an emulated D6T-44L-06 on the bit-banged I2C bus.
 *
 * The HAL GPIO mocks below model the open-drain PB6 (SCL) / PB9 (SDA) lines
 * and a slave that answers the 0x4C read command with a 35-byte frame and
 * its PEC. Faults are injected per transaction: NACK, corrupted PEC, clock
 * stretching, or a slave stuck mid-byte holding SDA low. */
#include "test_platform.h"
#include "app_motor_control.h"
#include <stdio.h>
#include <string.h>
#include FIRMWARE_SOURCE

static uint32_t mock_tick;
uint32_t HAL_GetTick(void) { return mock_tick; }
#define CHECK(x) do { if (!(x)) return __LINE__; } while (0)

/* DelayUs() spins on DWT->CYCCNT: a zero clock makes every delay return. */
static TestCoreDebug core_debug;
static TestDwt dwt;
TestCoreDebug *CoreDebug = &core_debug;
TestDwt *DWT = &dwt;
uint32_t SystemCoreClock = 0U;

#define SCL_PIN GPIO_PIN_6
#define SDA_PIN GPIO_PIN_9
#define SLAVE_ADDR_W 0x14U
#define SLAVE_ADDR_R 0x15U
#define FRAME_SIZE 35U

typedef enum { PHASE_IDLE, PHASE_RX, PHASE_RX_ACK, PHASE_TX, PHASE_TX_ACK } Phase;

static int master_scl = 1, master_sda = 1, slave_sda = 1;
static Phase phase = PHASE_IDLE;
static unsigned bit_count;
static uint8_t rx_byte, tx_byte;
static unsigned rx_index, tx_index;
static bool reading, master_ack;
static uint8_t frame[FRAME_SIZE];
static int16_t pixel_tenth = 412;

/* Fault injection, consumed by the next transactions. */
static unsigned fail_nack;      /* NACK the address byte */
static unsigned fail_pec;       /* send a frame with a wrong PEC */
static unsigned fail_stuck;     /* stretch SCL mid-frame: the master aborts with SDA held low */
static unsigned stretch_reads;  /* SCL stays low for this many reads */
static bool dead;               /* no sensor on the bus */
static unsigned transactions, pec_frames;

static int line_sda(void) { return master_sda && slave_sda; }

static uint8_t pec_update(uint8_t crc, uint8_t value)
{
  crc ^= value;
  for (int i = 0; i < 8; i++)
  {
    crc = (uint8_t)((crc & 0x80U) ? (((unsigned)crc << 1) ^ 0x07U) : ((unsigned)crc << 1));
  }
  return crc;
}

static void build_frame(void)
{
  uint8_t crc = 0U;
  frame[0] = 250U; frame[1] = 0U;  /* PTAT 25.0 C */
  for (unsigned i = 0U; i < 16U; i++)
  {
    int16_t value = (int16_t)(pixel_tenth + (int16_t)i);
    frame[2U + i * 2U] = (uint8_t)value;
    frame[3U + i * 2U] = (uint8_t)((uint16_t)value >> 8);
  }
  crc = pec_update(crc, SLAVE_ADDR_W);
  crc = pec_update(crc, 0x4CU);
  crc = pec_update(crc, SLAVE_ADDR_R);
  for (unsigned i = 0U; i < FRAME_SIZE - 1U; i++)
  {
    crc = pec_update(crc, frame[i]);
  }
  frame[FRAME_SIZE - 1U] = crc;
  if (fail_pec > 0U)
  {
    fail_pec--;
    frame[FRAME_SIZE - 1U] ^= 0x5AU;
  }
  pec_frames++;
}

static void load_tx_byte(void)
{
  tx_byte = (tx_index < FRAME_SIZE) ? frame[tx_index] : 0xFFU;
  tx_index++;
  bit_count = 0U;
  slave_sda = (tx_byte & 0x80U) ? 1 : 0;
}

static void on_start(void)
{
  phase = dead ? PHASE_IDLE : PHASE_RX;
  bit_count = 0U;
  rx_byte = 0U;
  rx_index = 0U;
  slave_sda = 1;
}

static void on_scl_rise(void)
{
  if ((phase == PHASE_RX) && (bit_count < 8U))
  {
    rx_byte = (uint8_t)((rx_byte << 1) | (uint8_t)line_sda());
    bit_count++;
  }
  else if (phase == PHASE_TX)
  {
    bit_count++;
  }
  else if (phase == PHASE_TX_ACK)
  {
    master_ack = (line_sda() == 0);
  }
}

static void on_scl_fall(void)
{
  switch (phase)
  {
    case PHASE_RX:
      if (bit_count < 8U) break;
      if (rx_index == 0U)
      {
        bool ours = ((rx_byte >> 1) == 0x0AU);
        if (ours && ((rx_byte & 1U) == 0U)) transactions++;
        if (!ours || (fail_nack > 0U))
        {
          if (ours) fail_nack--;
          phase = PHASE_IDLE;
          break;
        }
        reading = (rx_byte & 1U) != 0U;
      }
      slave_sda = 0;  /* ACK */
      phase = PHASE_RX_ACK;
      break;

    case PHASE_RX_ACK:
      slave_sda = 1;
      rx_index++;
      if (reading && (rx_index == 1U))
      {
        build_frame();
        tx_index = 0U;
        phase = PHASE_TX;
        load_tx_byte();
      }
      else
      {
        phase = PHASE_RX;
        bit_count = 0U;
        rx_byte = 0U;
      }
      break;

    case PHASE_TX:
      if ((tx_index == 4U) && (bit_count == 3U) && (fail_stuck > 0U))
      {
        /* Stretch beyond the 2 ms limit while driving a 0: the master gives
         * up mid-byte and the slave keeps SDA low until it is clocked out. */
        fail_stuck--;
        slave_sda = 0;
        stretch_reads = 4500U;
        break;
      }
      if (bit_count >= 8U)
      {
        slave_sda = 1;
        phase = PHASE_TX_ACK;
      }
      else
      {
        slave_sda = (tx_byte & (0x80U >> bit_count)) ? 1 : 0;
      }
      break;

    case PHASE_TX_ACK:
      if (master_ack)
      {
        phase = PHASE_TX;
        load_tx_byte();
      }
      else
      {
        phase = PHASE_IDLE;
        slave_sda = 1;
      }
      break;

    case PHASE_IDLE:
    default:
      break;
  }
}

void HAL_GPIO_Init(int port, GPIO_InitTypeDef *init) { (void)port; (void)init; }

void HAL_GPIO_WritePin(int port, uint32_t pin, int state)
{
  (void)port;
  if (pin == SCL_PIN)
  {
    int old = master_scl;
    master_scl = (state == GPIO_PIN_SET);
    if (!old && master_scl) on_scl_rise();
    if (old && !master_scl) on_scl_fall();
  }
  else if (pin == SDA_PIN)
  {
    int old = line_sda();
    master_sda = (state == GPIO_PIN_SET);
    if (master_scl && old && !line_sda()) on_start();
    if (master_scl && !old && line_sda())
    {
      phase = PHASE_IDLE;  /* STOP */
      slave_sda = 1;
    }
  }
}

int HAL_GPIO_ReadPin(int port, uint32_t pin)
{
  (void)port;
  if (pin == SCL_PIN)
  {
    if (master_scl && (stretch_reads > 0U))
    {
      stretch_reads--;
      return GPIO_PIN_RESET;
    }
    return master_scl ? GPIO_PIN_SET : GPIO_PIN_RESET;
  }
  return line_sda() ? GPIO_PIN_SET : GPIO_PIN_RESET;
}

/* Run the main loop for `ms`, calling the D6T task every millisecond, and
 * return the longest interval without a fresh reading. */
static uint32_t run(uint32_t ms, uint32_t max_age_ms, bool *always_fresh)
{
  uint32_t worst = 0U;
  float temperature;

  *always_fresh = true;
  for (uint32_t i = 0U; i < ms; i++)
  {
    mock_tick++;
    D6TIR_Task(mock_tick);
    if (!D6TIR_GetFreshTemperatureC(&temperature, max_age_ms))
    {
      *always_fresh = false;
    }
    if (d6tir_has_value && ((mock_tick - d6tir_last_valid_ms) > worst))
    {
      worst = mock_tick - d6tir_last_valid_ms;
    }
  }
  return worst;
}

static int test_cache_and_tick_wrap(void)
{
  float temperature = 0.0f;
  d6tir_has_value = false;
  CHECK(!D6TIR_GetFreshTemperatureC(&temperature, 1000U));
  d6tir_has_value = true;
  d6tir_last_raw_tenth = 701;
  d6tir_last_valid_ms = 100U;
  mock_tick = 100U;
  CHECK(D6TIR_GetFreshTemperatureC(&temperature, 1000U));
  CHECK(temperature > 70.0f && temperature < 70.2f);
  CHECK(!D6TIR_GetFreshTemperatureC(NULL, 1000U));
  mock_tick = 1100U;
  CHECK(D6TIR_GetFreshTemperatureC(&temperature, 1000U));
  mock_tick = 1101U;
  CHECK(!D6TIR_GetFreshTemperatureC(&temperature, 1000U));
  d6tir_last_valid_ms = UINT32_MAX - 500U;
  mock_tick = 499U;
  CHECK(D6TIR_GetFreshTemperatureC(&temperature, 1000U));
  mock_tick = 500U;
  CHECK(!D6TIR_GetFreshTemperatureC(&temperature, 1000U));
  return 0;
}

static int test_bus(void)
{
  float temperature = 0.0f;
  bool fresh;
  uint32_t worst;
  const int expected_tenth = pixel_tenth + (int)D6TIR_SELECTED_PIXEL_INDEX;
  const float expected = (float)expected_tenth / 10.0f;
  char expected_csv[16];
  (void)snprintf(expected_csv, sizeof(expected_csv), "%d.%d", expected_tenth / 10, expected_tenth % 10);
  (void)expected_csv;

  mock_tick = 1000U;
  D6TIR_Init();
  CHECK(D6TIR_GetFreshTemperatureC(&temperature, 250U));
  CHECK(temperature > expected - 0.05f && temperature < expected + 0.05f);
#ifdef D6TIR_PIXEL_COUNT
  CHECK(D6TIR_IsPresent() && strcmp(D6TIR_GetCsvValue(), expected_csv) == 0);
#endif

  /* Healthy sensor: one frame every 250 ms. */
  transactions = 0U;
  worst = run(5000U, 300U, &fresh);
  CHECK(fresh && worst <= 251U && transactions == 20U);

  /* Every kind of single-frame failure is retried 50 ms later: the
   * reading never gets older than ~300 ms, far below the motor limit. */
  for (int kind = 0; kind < 4; kind++)
  {
    run(100U, APP_MOTOR_D6T_MAX_AGE_MS, &fresh);
    if (kind == 0) fail_nack = 1U;
    if (kind == 1) fail_pec = 1U;
    if (kind == 2) fail_stuck = 1U;
    if (kind == 3) stretch_reads = 5000U;  /* > 2 ms: frame abandoned */
    worst = run(2000U, APP_MOTOR_D6T_MAX_AGE_MS, &fresh);
    CHECK(fresh && worst <= 320U);
#ifdef D6TIR_PIXEL_COUNT
    CHECK(D6TIR_IsPresent());
#endif
  }

  /* Normal clock stretching (< 2 ms) does not lose the frame. */
  run(240U, 300U, &fresh);
  stretch_reads = 1500U;
  pec_frames = 0U;
  worst = run(500U, 300U, &fresh);
  CHECK(fresh && worst <= 251U && pec_frames >= 1U);

  /* Ten consecutive bad frames (~0.7 s) still keep the motor running. */
  fail_pec = 10U;
  worst = run(3000U, APP_MOTOR_D6T_MAX_AGE_MS, &fresh);
  CHECK(fresh && worst < 1000U);

  /* Sensor gone: the last reading (at most 250 ms old) stays usable for
   * 3 s, then the sensor is lost, the CSV shows NaN and the motor stops. */
  dead = true;
  run(2700U, APP_MOTOR_D6T_MAX_AGE_MS, &fresh);
  CHECK(fresh);
#ifdef D6TIR_PIXEL_COUNT
  CHECK(D6TIR_IsPresent());
#endif
  run(600U, APP_MOTOR_D6T_MAX_AGE_MS, &fresh);
  CHECK(!D6TIR_GetFreshTemperatureC(&temperature, APP_MOTOR_D6T_MAX_AGE_MS));
#ifdef D6TIR_PIXEL_COUNT
  CHECK(!D6TIR_IsPresent() && strcmp(D6TIR_GetCsvValue(), "NaN") == 0);
#endif
  /* While lost, the bus is polled once per second, not every 50 ms. */
  transactions = 0U;
  dead = false;
  fail_nack = 1000U;
  run(5000U, 250U, &fresh);
  CHECK(transactions >= 4U && transactions <= 6U);

  /* Sensor back: readings resume within the slow retry period. */
  fail_nack = 0U;
  run(1100U, 250U, &fresh);
  CHECK(D6TIR_GetFreshTemperatureC(&temperature, 250U));
#ifdef D6TIR_PIXEL_COUNT
  CHECK(D6TIR_IsPresent() && strcmp(D6TIR_GetCsvValue(), expected_csv) == 0);
#endif
  return 0;
}

int main(void)
{
  int line = test_cache_and_tick_wrap();
  if (line != 0) return line;
  return test_bus();
}
