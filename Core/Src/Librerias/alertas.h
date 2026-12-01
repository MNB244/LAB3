#ifndef ALERTAS_H_
#define ALERTAS_H_

#include "main.h"

/* Zona de riesgo (igual que en la interfaz) */
typedef enum {
    ALERTA_NORMAL = 0,      /* verde    */
    ALERTA_PRECAUCION,      /* amarilla */
    ALERTA_ALTA,            /* naranja  */
    ALERTA_CRITICA          /* roja     */
} nivel_alerta_t;

void           Alertas_Init(void);
void           Alertas_Autotest(void);
/* angulo_deg: pitch ya restado el cero y normalizado a (-180,180]; fuerza_n en Newtons */
nivel_alerta_t Alertas_Evaluar(float angulo_deg, float fuerza_n);
void           Alertas_SinSensor(void);           /* BNO055 perdido: sin evaluar riesgo */
void           Alertas_Reiniciar(void);           /* equivale a motor.reset() de la interfaz */
void           Alertas_Actualizar(void);          /* llamar en CADA vuelta del while      */
void           Alertas_AlternarSilencio(void);
nivel_alerta_t Alertas_NivelActual(void);
uint8_t        Alertas_AlarmaActual(void);        /* 0 ninguna, 1 visual, 2 visual+vibracion */

#endif /* ALERTAS_H_ */
