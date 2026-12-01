#include "bluetooth.h"
#include <string.h>

#define BT_TX_TAM 256

static UART_HandleTypeDef *bt_uart = NULL;
static uint8_t  tx_cola[BT_TX_TAM];
static uint16_t tx_ini = 0, tx_fin = 0;

/* Reconfigura la UART al baudrate del HC-05 y la deja lista */
void BT_Init(UART_HandleTypeDef *huart)
{
    bt_uart = huart;
    bt_uart->Init.BaudRate = BT_BAUDRATE;
    HAL_UART_DeInit(bt_uart);
    if (HAL_UART_Init(bt_uart) != HAL_OK) {
        Error_Handler();
    }
    tx_ini = tx_fin = 0;
}

/* Antes el envio bloqueaba ~85 ms por trama a 9600 baud y el main no podia atender el
 * vibrador ni el NeoPixel durante ese tiempo. Ahora solo se encola; BT_Servicio() va
 * pasando los bytes a la UART cada vez que esta libre. */
void BT_EnviarTexto(const char *txt)
{
    if (bt_uart == NULL) return;
    while (*txt) {
        uint16_t sig = (uint16_t)((tx_fin + 1) % BT_TX_TAM);
        if (sig == tx_ini) break;                 /* cola llena: se descarta el resto */
        tx_cola[tx_fin] = (uint8_t)*txt++;
        tx_fin = sig;
    }
}

void BT_Servicio(void)
{
    if (bt_uart == NULL || tx_ini == tx_fin) return;
    if (bt_uart->Instance->SR & USART_SR_TXE) {
        bt_uart->Instance->DR = tx_cola[tx_ini];
        tx_ini = (uint16_t)((tx_ini + 1) % BT_TX_TAM);
    }
}

void BT_Vaciar(void)
{
    while (tx_ini != tx_fin) BT_Servicio();
    if (bt_uart) while (!(bt_uart->Instance->SR & USART_SR_TC)) { }
}

/* Lectura no bloqueante. Devuelve 0 si no hay datos. */
char BT_LeerComando(void)
{
    if (bt_uart == NULL) return 0;
    uint32_t sr = bt_uart->Instance->SR;
    if (sr & (USART_SR_RXNE | USART_SR_ORE)) {
        uint8_t c = (uint8_t)bt_uart->Instance->DR;   /* leer DR tambien limpia ORE */
        if (sr & USART_SR_RXNE) return (char)c;
    }
    return 0;
}
