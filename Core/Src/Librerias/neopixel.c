/* Driver WS2812 usando el SPI2 como generador de la senal (sin timers ni DMA).
 *
 * Con APB1 = 16 MHz (HSI sin PLL, como esta en tu .ioc) y preescaler /4 el SPI corre a 4 MHz
 * (250 ns por bit). Cada bit del WS2812 se codifica con 5 bits de SPI:
 *      '0' -> 10000  (0.25 us alto / 1.00 us bajo)
 *      '1' -> 11100  (0.75 us alto / 0.50 us bajo)
 * Asi los tiempos los hace el hardware y no dependen de la optimizacion del compilador.
 * Si cambias el reloj del sistema, hay que cambiar el preescaler (SPI_CR1_BR_*).
 *
 * Conexion: PB15 (SPI2_MOSI) -> DIN del NeoPixel. GND comun.
 */
#include "neopixel.h"

#define NP_PORT  GPIOB
#define NP_PIN   GPIO_PIN_15

void NeoPixel_Init(void)
{
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_SPI2_CLK_ENABLE();

    GPIO_InitTypeDef g = {0};
    g.Pin       = NP_PIN;
    g.Mode      = GPIO_MODE_AF_PP;
    g.Pull      = GPIO_NOPULL;
    g.Speed     = GPIO_SPEED_FREQ_VERY_HIGH;
    g.Alternate = GPIO_AF5_SPI2;
    HAL_GPIO_Init(NP_PORT, &g);

    SPI2->CR1 = 0;
    SPI2->CR2 = 0;
    /* maestro, NSS por software, 8 bits, MSB primero, CPOL=0 CPHA=0, fPCLK/4 */
    SPI2->CR1 = SPI_CR1_MSTR | SPI_CR1_SSM | SPI_CR1_SSI | SPI_CR1_BR_0;
    SPI2->CR1 |= SPI_CR1_SPE;

    NeoPixel_Set(0, 0, 0);
}

void NeoPixel_Set(uint8_t r, uint8_t g, uint8_t b)
{
    uint8_t out[16] = {0};
    const uint8_t grb[3] = { g, r, b };          /* el WS2812 espera G, R, B */
    uint16_t pos = 0;                            /* posicion del bit dentro de out[] */

    for (uint8_t i = 0; i < 3; i++) {
        for (int8_t bit = 7; bit >= 0; bit--) {
            uint16_t pat = ((grb[i] >> bit) & 1) ? 0x1C : 0x10;     /* 11100 / 10000 */
            uint16_t idx = pos >> 3;
            uint8_t  sh  = pos & 7;
            uint16_t w   = ((uint16_t)out[idx] << 8) | out[idx + 1];
            w |= (uint16_t)(pat << (11 - sh));
            out[idx]     = (uint8_t)(w >> 8);
            out[idx + 1] = (uint8_t)(w & 0xFF);
            pos += 5;
        }
    }

    uint32_t primask = __get_PRIMASK();
    __disable_irq();                             /* ~30 us, sin huecos entre bytes */
    for (uint8_t i = 0; i < 15; i++) {
        while (!(SPI2->SR & SPI_SR_TXE)) { }
        *(__IO uint8_t *)&SPI2->DR = out[i];
    }
    while (!(SPI2->SR & SPI_SR_TXE)) { }
    while (SPI2->SR & SPI_SR_BSY) { }
    __set_PRIMASK(primask);
    /* la linea queda en bajo: los >50 us de "reset" ocurren hasta la siguiente llamada */
}

