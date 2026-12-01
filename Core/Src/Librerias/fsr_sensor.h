#ifndef FSR_SENSOR_H
#define FSR_SENSOR_H

#include "main.h" // Incluye HAL y definiciones de tu tarjeta

void     FSR_Init(void);
float    FSR_LeerFuerzaN(uint16_t valor_adc_actual);   // fuerza en Newtons
uint16_t FSR_ObtenerPromedioADC(void);   // ADC promedio (util para calibrar)
void     FSR_Tara(void);                 // pone en cero con la lectura actual

#endif