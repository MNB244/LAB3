#include "fsr_sensor.h"
#include <stdint.h>

#define NUM_MUESTRAS 5
#define ZONA_MUERTA_ADC 40

/* ---------------------------------------------------------------------------
 * TABLA DE CALIBRACION  (ADC promedio -> Newtons)
 * El FSR no es lineal, por eso se usa interpolacion entre puntos medidos.
 *
 * !!! VALORES PROVISIONALES !!!  Equivalen a la formula anterior
 * (V * 1.5 kg, pasada a Newtons), que NO esta calibrada contra pesos reales.
 *
 * Como calibrar: pon pesos conocidos sobre el FSR (fuerza N = masa kg x 9.81:
 * 100 g = 0.98 N, 250 g = 2.45 N, 500 g = 4.91 N, 1 kg = 9.81 N), lee el ADC
 * promedio (campo ADC: de la telemetria) y reemplaza los pares {adc, newtons}. Deben ir ordenados de menor a mayor ADC.
 * ------------------------------------------------------------------------- */
typedef struct {
    uint16_t adc;
    float    newtons;
} fsr_punto_t;

static const fsr_punto_t tabla_cal[] = {
    {   40,   0.0f },
    { 4095,  48.5f },
};
#define NUM_PUNTOS (sizeof(tabla_cal) / sizeof(tabla_cal[0]))

static uint16_t historial_fsr[NUM_MUESTRAS] = {0};
static uint8_t  indice_fsr = 0;
static uint16_t promedio_actual = 0;
static float    offset_n = 0.0f;   // tara

void FSR_Init(void) {
    // El ADC ya lo inicializa CubeMX (MX_ADC1_Init)
}

uint16_t FSR_ObtenerPromedioADC(void) {
    return promedio_actual;
}

static float adc_a_newtons(uint16_t adc) {
    if (adc <= tabla_cal[0].adc) return tabla_cal[0].newtons;
    if (adc >= tabla_cal[NUM_PUNTOS - 1].adc) return tabla_cal[NUM_PUNTOS - 1].newtons;

    for (uint8_t i = 1; i < NUM_PUNTOS; i++) {
        if (adc <= tabla_cal[i].adc) {
            float x0 = tabla_cal[i - 1].adc,    y0 = tabla_cal[i - 1].newtons;
            float x1 = tabla_cal[i].adc,        y1 = tabla_cal[i].newtons;
            return y0 + (adc - x0) * (y1 - y0) / (x1 - x0);
        }
    }
    return tabla_cal[NUM_PUNTOS - 1].newtons;
}

float FSR_LeerFuerzaN(uint16_t valor_adc_actual) {
    // 1. Promedio movil para estabilidad
    historial_fsr[indice_fsr] = valor_adc_actual;
    indice_fsr = (indice_fsr + 1) % NUM_MUESTRAS;

    uint32_t suma_fsr = 0;
    for (int i = 0; i < NUM_MUESTRAS; i++) {
        suma_fsr += historial_fsr[i];
    }
    promedio_actual = (uint16_t)(suma_fsr / NUM_MUESTRAS);

    // 2. Zona muerta para evitar ruido en reposo
    if (promedio_actual < ZONA_MUERTA_ADC) {
        return 0.0f;
    }

    // 3. ADC -> Newtons (interpolacion) y resta de tara
    float f = adc_a_newtons(promedio_actual) - offset_n;
    return (f < 0.0f) ? 0.0f : f;
}

void FSR_Tara(void) {
    offset_n = adc_a_newtons(promedio_actual);
}