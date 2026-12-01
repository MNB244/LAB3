#ifndef ACTUADORES_H_
#define ACTUADORES_H_

#include "main.h"

/* ---- NeoPixel (WS2812) por PWM + DMA ---- */
void NeoPixel_Init(void);
void NeoPixel_Set(uint8_t r, uint8_t g, uint8_t b);   /* no bloquea: se envia en Actuadores_Servicio() */

/* ---- Motor vibrador por PWM ---- */
void Vibrador_Init(void);
void Vibrador_Set(uint8_t duty_pct);                   /* 0 = apagado, 100 = maximo */

/* Llamar en cada vuelta del while: envia el color pendiente al NeoPixel. */
void Actuadores_Servicio(void);

#endif /* ACTUADORES_H_ */
