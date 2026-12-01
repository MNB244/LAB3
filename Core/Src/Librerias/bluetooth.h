#ifndef BLUETOOTH_H_
#define BLUETOOTH_H_

#include "main.h"

/* Baudrate del HC-05 en modo datos. De fabrica es 9600.
 * Si lo cambias con AT+UART=115200,0,0 actualiza este valor. */
#define BT_BAUDRATE 9600

/* Comandos que puede mandar el celular / la interfaz (1 caracter) */
#define BT_CMD_TARA       'Z'   /* pone en cero el FSR (tara) */
#define BT_CMD_SILENCIAR  'M'   /* activa/desactiva la vibracion */
#define BT_CMD_CERO       'C'   /* fija la posicion actual de la muneca como 0 grados */

void BT_Init(UART_HandleTypeDef *huart);
void BT_EnviarTexto(const char *txt);   /* NO bloquea: encola (descarta si la cola esta llena) */
void BT_Servicio(void);                 /* llamar en cada vuelta del while: saca bytes de la cola */
void BT_Vaciar(void);                   /* bloquea hasta enviar todo (solo para el arranque) */
char BT_LeerComando(void);              /* NO bloquea; devuelve 0 si no llego nada */

#endif /* BLUETOOTH_H_ */
