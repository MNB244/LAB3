#include "actuadores.h"
#include "alertas_config.h"

/* ===========================================================================
 *  NEOPIXEL: TIM2 canal 3 (PB10) + DMA. Cada bit WS2812 = un periodo de PWM de 1,25 us:
 *     bit 0 -> pulso alto ~0,40 us      bit 1 -> pulso alto ~0,80 us
 *  Los anchos se calculan con el reloj real del timer, asi funciona a 16 MHz (HSI) o a 84 MHz.
 * ========================================================================= */
#ifdef USAR_NEOPIXEL
extern TIM_HandleTypeDef htim2;
#define NEO_TIM      htim2
#define NEO_CANAL    TIM_CHANNEL_3

#define NEO_BITS     (24 * NEO_NUM_LEDS)   /* 24 bits por LED (la tira trae 8) */
#define NEO_RESET    64                    /* 64 periodos en bajo = ~80 us (> 50 us de reset) */
static uint32_t neo_buf[NEO_BITS + NEO_RESET];
static volatile uint8_t neo_ocupado = 0;
static uint32_t neo_rgb = 0x000000, neo_enviado = 0xFFFFFFFF;   /* 0xRRGGBB; enviado inicial invalido -> fuerza 1er envio */
static uint32_t neo_t_ultimo = 0;
static uint32_t neo_t0, neo_t1;

/* Reloj del contador del TIM2 (APB1): x2 si el prescaler de APB1 es distinto de 1 */
static uint32_t reloj_timer_apb1(void)
{
    uint32_t pclk = HAL_RCC_GetPCLK1Freq();
    return (RCC->CFGR & RCC_CFGR_PPRE1) == RCC_CFGR_PPRE1_DIV1 ? pclk : pclk * 2U;
}
#endif

void NeoPixel_Init(void)
{
#ifdef USAR_NEOPIXEL
    uint32_t clk = reloj_timer_apb1() / (NEO_TIM.Init.Prescaler + 1U);
    uint32_t ticks = clk / 800000U;                 /* periodos de contador por bit (16 MHz -> 20) */
    if (ticks < 10U) ticks = 10U;
    __HAL_TIM_SET_AUTORELOAD(&NEO_TIM, ticks - 1U);
    neo_t0 = (ticks * 32U + 50U) / 100U;            /* 32 % del periodo = 0,40 us */
    neo_t1 = (ticks * 64U + 50U) / 100U;            /* 64 % del periodo = 0,80 us */
    NEO_TIM.Init.Period = ticks - 1U;
    neo_ocupado = 0;
    neo_enviado = 0xFFFFFFFF;
#endif
}

void NeoPixel_Set(uint8_t r, uint8_t g, uint8_t b)
{
#ifdef USAR_NEOPIXEL
    neo_rgb = ((uint32_t)r << 16) | ((uint32_t)g << 8) | b;
#else
    (void)r; (void)g; (void)b;
#endif
}

#ifdef USAR_NEOPIXEL
static void neo_enviar(uint32_t rgb)
{
    uint32_t grb = ((rgb >> 8) & 0xFF) << 16 | ((rgb >> 16) & 0xFF) << 8 | (rgb & 0xFF);   /* WS2812: orden G,R,B */
    for (int led = 0; led < NEO_NUM_LEDS; led++)                 /* todos los LEDs del mismo color */
        for (int i = 0; i < 24; i++)
            neo_buf[led * 24 + i] = (grb & (1UL << (23 - i))) ? neo_t1 : neo_t0;   /* MSB primero */
    for (int i = NEO_BITS; i < NEO_BITS + NEO_RESET; i++) neo_buf[i] = 0;
    neo_ocupado = 1;
    if (HAL_TIM_PWM_Start_DMA(&NEO_TIM, NEO_CANAL, neo_buf, NEO_BITS + NEO_RESET) != HAL_OK) {
        neo_ocupado = 0;
    }
}

/* Fin de la transferencia DMA: se detiene el PWM (la linea queda en bajo) */
void HAL_TIM_PWM_PulseFinishedCallback(TIM_HandleTypeDef *htim)
{
    if (htim->Instance == NEO_TIM.Instance) {
        HAL_TIM_PWM_Stop_DMA(htim, NEO_CANAL);
        neo_ocupado = 0;
    }
}
#endif

void Actuadores_Servicio(void)
{
#ifdef USAR_NEOPIXEL
    if (neo_ocupado) return;
    uint32_t ahora = HAL_GetTick();
    /* Se reenvia si cambio el color, y cada 1 s por si un ruido electrico altero el LED */
    if (neo_rgb != neo_enviado || (ahora - neo_t_ultimo) >= 1000U) {
        neo_enviado = neo_rgb;
        neo_t_ultimo = ahora;
        neo_enviar(neo_rgb);
    }
#endif
}

/* ===========================================================================
 *  VIBRADOR en PC13 (etiqueta "VIB" en CubeMX). PC13 no tiene salida de timer, asi que la
 *  intensidad se hace con PWM por software: TIM3 interrumpe a 5 kHz y cuenta 50 pasos
 *  -> PWM de 100 Hz con pasos de 2 %. El motor (ERM) filtra solo ese ritmo.
 * ========================================================================= */
#ifdef USAR_VIBRADOR
extern TIM_HandleTypeDef htim3;
#define VIB_PASOS  50
static volatile uint8_t vib_pasos_on = 0;      /* 0..50: pasos en alto de cada ciclo */
static uint8_t vib_cnt = 0;

/* Se llama desde la interrupcion de TIM3 (cada 200 us) */
void Vibrador_ISR(void)
{
    if (++vib_cnt >= VIB_PASOS) vib_cnt = 0;
    if (vib_cnt < vib_pasos_on) VIB_GPIO_Port->BSRR = VIB_Pin;                 /* motor ON  */
    else                        VIB_GPIO_Port->BSRR = (uint32_t)VIB_Pin << 16;  /* motor OFF */
}

void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim)
{
    if (htim->Instance == htim3.Instance) Vibrador_ISR();
}
#endif

void Vibrador_Init(void)
{
#ifdef USAR_VIBRADOR
    vib_pasos_on = 0;
    HAL_GPIO_WritePin(VIB_GPIO_Port, VIB_Pin, GPIO_PIN_RESET);
    HAL_TIM_Base_Start_IT(&htim3);
#endif
}

void Vibrador_Set(uint8_t duty_pct)
{
#ifdef USAR_VIBRADOR
    if (duty_pct > 100) duty_pct = 100;
    vib_pasos_on = (uint8_t)((duty_pct * VIB_PASOS + 50) / 100);
#else
    (void)duty_pct;
#endif
}
