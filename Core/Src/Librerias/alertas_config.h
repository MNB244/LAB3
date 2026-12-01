#ifndef ALERTAS_CONFIG_H_
#define ALERTAS_CONFIG_H_

/* ===========================================================================
 *  REGLAS DE RIESGO  -  deben ser IGUALES a las de interfaz_sensores.py
 *  (LIMITE_ANGULO, LIMITE_FUERZA_N, GRACIA_*, VIBRACION_NARANJA_EXTRA_S, AMARILLA_*)
 *
 *   Verde    : |angulo| <= LIM_ANGULO  y  fuerza <= LIM_FUERZA   -> seguro
 *   Amarilla : |angulo| >  LIM_ANGULO  y  fuerza <= LIM_FUERZA   -> avisa a los 30 s
 *                                                                   seguidos o 120 s acumulados
 *   Naranja  : |angulo| <= LIM_ANGULO  y  fuerza >  LIM_FUERZA   -> aviso a los 3 s,
 *                                                                   vibra a los 3 + 3 s
 *   Roja     : |angulo| >  LIM_ANGULO  y  fuerza >  LIM_FUERZA   -> aviso + vibra a los 4 s
 * ========================================================================= */
#define LIM_ANGULO_DEG        20.0f    /* grados (pitch respecto al cero)  */
#define LIM_FUERZA_N           3.0f    /* Newtons                          */

#define GRACIA_NARANJA_MS      3000UL
#define VIB_NARANJA_EXTRA_MS   3000UL
#define GRACIA_ROJA_MS         4000UL
#define AMARILLA_CONTINUO_MS  30000UL
#define AMARILLA_ACUMULADO_MS 120000UL

/* ===========================================================================
 *  NEOPIXEL (WS2812) - colores por zona (R, G, B). Brillo bajo a proposito.
 * ========================================================================= */
#define NEOPIXEL_VERDE_ENCENDIDO  1     /* 1 = verde tenue en zona segura, 0 = apagado */
#define NEOPIXEL_PARPADEO_MS    250UL   /* semiperiodo del parpadeo cuando hay ALARMA   */

#define COLOR_VERDE_R     0
#define COLOR_VERDE_G    40
#define COLOR_VERDE_B     0
#define COLOR_AMARILLA_R 70
#define COLOR_AMARILLA_G 55
#define COLOR_AMARILLA_B  0
#define COLOR_NARANJA_R  90
#define COLOR_NARANJA_G  25
#define COLOR_NARANJA_B   0
#define COLOR_ROJA_R    100
#define COLOR_ROJA_G      0
#define COLOR_ROJA_B      0
#define COLOR_SINSENSOR_R  0
#define COLOR_SINSENSOR_G  0
#define COLOR_SINSENSOR_B 40            /* azul: el BNO055 no responde */

/* ===========================================================================
 *  MOTOR VIBRADOR - patron mientras la alarma haptica esta activa
 *  (ON/OFF en ms; el motor va por un transistor, NUNCA directo al pin)
 * ========================================================================= */
#define VIB_NARANJA_ON_MS    250UL
#define VIB_NARANJA_PERIODO  1000UL
#define VIB_ROJA_ON_MS       200UL
#define VIB_ROJA_PERIODO     400UL

/* ===========================================================================
 *  PINES  (si en CubeMX le pones el label VIB al pin, main.h define VIB_Pin y
 *  VIB_GPIO_Port y estas lineas se ignoran)
 *    Vibrador : PB0  -> resistencia 1 k -> base NPN (2N2222/BC337); motor entre
 *               +5V/3V3 y colector, diodo 1N4148 en antiparalelo con el motor.
 *    NeoPixel : PB15 (SPI2_MOSI) -> DIN. Ver neopixel.c
 * ========================================================================= */
#ifndef VIB_Pin
#define VIB_GPIO_Port   GPIOB
#define VIB_Pin         GPIO_PIN_0
#endif

/* 1 = al arrancar prueba NeoPixel (rojo/amarillo/verde) y vibrador 0.2 s */
#define AUTOTEST_ARRANQUE  1

#endif /* ALERTAS_CONFIG_H_ */
